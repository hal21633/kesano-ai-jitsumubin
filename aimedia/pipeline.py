"""日次・週次ワークフロー（Agent 01 事業責任者 / Agent 11 システム管理の司令塔）。"""
from __future__ import annotations

import json
import re
from datetime import datetime
from dataclasses import dataclass, replace
from pathlib import Path

from . import backup as bk
from .analytics import (fetch_search_console, import_fixed_costs_csv, import_members_csv,
                        import_revenue_csv)
from .budget import Budget, BudgetExceeded
from .collector import Collector
from .config import Config
from .db import DB, JST, now_iso, today
from .evergreen import GuidePlanner, is_guide_day
from .improve import weekly_improve
from .llm import LLM, LLMError, RunCallLimit
from .monetize import allowed_urls, apply_monetization, apply_paywall
from .notifier import flush_critical
from .planner import Planner
from .prompts import materials_block
from .publisher import PublishError, WordPress
from .quality import QualityChecker, final_gate, remove_unsupported_sentences
from .reporting import dashboard, review_list, weekly_report, write
from .safety import RunLock, emergency_stop, is_stopped
from .seo import add_internal_links, keyword_conflicts, make_slug, related_articles, trim_meta
from .textutil import md_to_html
from .writer import ParseError, Writer


def us_gov_only(item: dict) -> bool:
    """M365ロードマップの [分類] が GCC / GCC High / DoD だけで、一般企業向け（Worldwide）が無い項目。"""
    m = re.search(r"\[分類\]([^\n]*)", item.get("body_text") or "")
    if not m:
        return False
    cats = m.group(1)
    return bool(re.search(r"\bGCC\b|\bDoD\b", cats)) and "Worldwide" not in cats


RETRY_MIN_CALLS = 7   # 書き直し1本に必要なAPI呼び出しの目安（執筆1＋審査3＋修正2＋再審査1）


@dataclass
class RunResult:
    status: str       # ok / skipped / failed / stopped
    message: str
    article_id: int | None = None

    @property
    def exit_code(self) -> int:
        return 2 if self.status == "failed" else 0


class Pipeline:
    def __init__(self, cfg: Config, db: DB | None = None, llm: LLM | None = None,
                 collector: Collector | None = None, wp: WordPress | None = None):
        self.cfg = cfg
        self.db = db or DB(cfg.db_path)
        self.budget = Budget(cfg, self.db)
        self._llm = llm
        self._collector = collector
        self._wp = wp

    # ------------------------------------------------------------------
    def daily(self) -> RunResult:
        stopped, why = is_stopped(self.cfg)
        if stopped:
            self.db.event("info", "daily", f"停止中のためスキップ: {why}")
            self._reports()
            return RunResult("stopped", why)
        # 停止が解除されて再開した場合は、連続不合格・連続失敗の回数を数え直す
        limit = int(self.cfg.s("safety.reject_streak_limit", 5))
        fail_limit = int(self.cfg.s("safety.consecutive_failure_limit", 3))
        if int(self.db.kv_get("reject_streak", "0")) >= limit or int(self.db.kv_get("consecutive_failures", "0")) >= fail_limit:
            self.db.kv_set("reject_streak", "0")
            self.db.kv_set("consecutive_failures", "0")
            self.db.event("info", "daily", "停止の解除を確認したため、連続不合格・連続失敗の回数を数え直しました")
        try:
            with RunLock(self.cfg, "daily"):
                run_id = self.db.start_run("daily")
                res = self._daily_inner(run_id)
                self._backfill_eyecatch()
                self.db.finish_run(run_id, res.status, res.message)
                self._track_failures(res)
        except RuntimeError as e:  # ロック取得失敗など
            res = RunResult("skipped", str(e))
            self.db.event("warn", "daily", str(e))
        self._reports()
        flush_critical(self.cfg, self.db)
        return res

    def _daily_inner(self, run_id: int) -> RunResult:
        bk.backup(self.cfg.db_path, self.cfg.root / "backups")
        llm = self._llm or LLM(self.cfg, self.db, self.budget, run_id=run_id)
        llm.run_id = run_id

        # 1. 情報収集（有効な情報源が無ければ先に検証して有効化）
        collector = self._collector or Collector(self.cfg, self.db)
        self._collector = collector
        if collector.unverified_sources():  # 新しく追加した情報源（または前回取れなかったもの）だけ確認
            res = collector.check_sources(only_new=True)
            self.db.event("info", "sources", "情報源を検証: " + json.dumps(res, ensure_ascii=False))
        stats = collector.collect()
        self.db.event("info", "collect", json.dumps(stats, ensure_ascii=False))
        print(f"情報収集: 新規{stats['new']}件 / 取得済み{stats['dup']}件 / 取得失敗{stats['error']}件 / 要注意{stats['suspicious']}件"
              f"（有効な情報源 {len(collector.active_sources())}/{len(self.cfg.sources)}）")

        # 2. 予算確認（固定費CSVを先に取り込む）
        import_fixed_costs_csv(self.db, self.cfg.root / "data" / "fixed_costs.csv")
        lvl = self.budget.level()
        if lvl in ("restricted", "stopped"):
            self.db.event("critical" if lvl == "stopped" else "warn", "budget",
                          f"予算レベル {lvl}: 記事生成を見送り")
            return RunResult("skipped", f"予算レベル {lvl}")
        if lvl == "warning":
            self.db.event("warn", "budget", "予算の80%に到達しました")

        # 3. 1日の上限
        max_day = int(self.cfg.s("publish.max_per_day", 1))
        made = self.db.scalar("SELECT COUNT(*) FROM articles WHERE substr(created_at,1,10)=? "
                              "AND status NOT IN ('rejected','failed')", (today(),))
        if made >= max_day:
            return RunResult("skipped", "本日の記事は作成済み")

        try:
            return self._make_article(llm)
        except BudgetExceeded as e:
            self.db.execute("UPDATE articles SET status='failed' WHERE status='generating'")
            self.db.event("warn", "budget", str(e))
            return RunResult("skipped", str(e))
        except (LLMError, RunCallLimit, PublishError) as e:
            self.db.execute("UPDATE articles SET status='failed' WHERE status='generating'")
            self.db.event("error", "daily", self.cfg.redact(str(e)))
            return RunResult("failed", self.cfg.redact(str(e)))

    def _make_article(self, llm: LLM) -> RunResult:
        # 週1回（evergreen.weekday）は「導入を考えている人向け」ガイド記事を優先する（D31）
        guide_note = ""
        if is_guide_day(self.cfg):
            gp = GuidePlanner(self.cfg, self.db, self._collector or Collector(self.cfg, self.db))
            planned = gp.plan()
            if planned:
                topic, items = planned
                gid = topic["guide_id"]
                slug = f"guide-{gid}"
                if self.db.one("SELECT id FROM articles WHERE slug=?", (slug,)):
                    slug = make_slug(topic["topic_id"], topic["title"])
                return self._produce(llm, topic, items, f"guide-{gid}", slug, "writer_guide")
            guide_note = f"（ガイド記事は見送り: {gp.last_reason}）"
            self.db.event("info", "guide", gp.last_reason)
        res = self._make_news(llm)
        if guide_note:
            res.message = f"{res.message} {guide_note}"
        return res

    def _make_news(self, llm: LLM) -> RunResult:
        planner = Planner(self.cfg, self.db, llm)
        if not planner.plan():
            return RunResult("skipped", f"本日は記事を作成しません: {planner.last_reason}")
        # 点数の高い候補から順に、公式ページ本文で材料を厚くし、十分な材料がある最初の候補を採用する
        # 不合格になったら、同じ実行の中で次の候補でもう一度書く（D35。1日の予算上限の範囲内）
        min_chars = int(self.cfg.s("planning.min_material_chars", 800))
        attempts_left = 1 + int(self.cfg.s("quality.retry_next_topic", 1))
        thin, rejected = [], []
        for cand in planner.candidates[:4]:
            if attempts_left <= 0:
                break
            rows = [dict(r) for r in self.db.query(
                f"SELECT * FROM source_items WHERE id IN ({','.join('?' * len(cand['item_ids']))})", cand["item_ids"])]
            if rows and all(us_gov_only(r) for r in rows):
                # 米国政府機関向けクラウド（GCC 等）だけの項目は日本の読者に当てはまらない（D36）
                thin.append(f"{cand.get('title', '')[:30]}（米国政府向けのみ）")
                self.db.execute("UPDATE topics SET status='skipped' WHERE id=?", (cand["topic_id"],))
                continue
            rows = [self._collector.enrich(r) if self._collector else r for r in rows]
            size = sum(len(r["body_text"]) for r in rows)
            if size < min_chars:
                thin.append(f"{cand.get('title', '')[:30]}（資料{size}字）")
                self.db.execute("UPDATE topics SET status='skipped' WHERE id=?", (cand["topic_id"],))
                continue
            if rejected and llm.max_calls - llm.calls_this_run < RETRY_MIN_CALLS:
                self.db.event("info", "quality", "API呼び出しの残り回数が足りないため、次の候補での書き直しは見送り")
                break
            self.db.execute("UPDATE topics SET status='selected' WHERE id=?", (cand["topic_id"],))
            attempts_left -= 1
            try:
                res = self._produce(llm, cand, rows, f"topic-{cand['topic_id']}",
                                    make_slug(cand["topic_id"], cand["title"]), "writer")
            except (RunCallLimit, BudgetExceeded) as e:
                if not rejected:
                    raise
                # 書き直しの途中で上限に達した: 1本目の不合格理由を返す（失敗扱いにしない）
                self.db.event("info", "quality", f"書き直しを中断: {e}")
                break
            art = self.db.one("SELECT status FROM articles WHERE id=?", (res.article_id,)) if res.article_id else None
            if not (art and art["status"] == "rejected"):
                if rejected:
                    res.message = f"{res.message}（1本目は不合格のため差し替え: {rejected[0]}）"
                return res
            rejected.append(res.message[:160])
            if attempts_left > 0:
                self.db.event("info", "quality", "不合格のため、次の候補で書き直します")
        if rejected:
            return RunResult("skipped", " / ".join(rejected)[:600], None)
        msg = f"候補はいずれも資料が短すぎる・対象外のため見送り: {'; '.join(thin)}"
        self.db.event("info", "plan", msg)
        return RunResult("skipped", f"本日は記事を作成しません: {msg}")

    def _produce(self, llm: LLM, topic: dict, items: list[dict], key: str, slug: str,
                 prompt_name: str) -> RunResult:
        """企画と材料から、執筆→審査→収益化→配信までを行う（ニュース・ガイド共通）。"""
        materials = materials_block(items)
        old = self.db.one("SELECT id, status FROM articles WHERE idempotency_key=?", (key,))
        if old and old["status"] not in ("rejected", "failed"):
            return RunResult("skipped", "この企画は処理済み（重複実行防止）")
        if old:  # 不合格だったガイド企画の再挑戦: 古い行の鍵を外して作り直す
            self.db.execute("UPDATE articles SET idempotency_key=? WHERE id=?", (f"{key}-old{old['id']}", old["id"]))
        art_id = int(self.db.execute(
            "INSERT INTO articles(topic_id,idempotency_key,slug,title,body_md,category,tier,status,created_at)"
            " VALUES(?,?,?,?,?,?,?,'generating',?)",
            (topic["topic_id"], key, slug, topic["title"], "", topic.get("category"), topic["tier"], now_iso())).lastrowid)
        for it in items:
            self.db.execute("INSERT OR IGNORE INTO article_sources(article_id,item_id) VALUES(?,?)", (art_id, it["id"]))
        self.db.execute("UPDATE topics SET status='done' WHERE id=?", (topic["topic_id"],))

        writer = Writer(self.cfg, llm, max_tokens=(
            int(self.cfg.s("evergreen.max_output_tokens", 12000)) if prompt_name == "writer_guide" else None))
        checker = QualityChecker(self.cfg, llm, review_max_tokens=(
            int(self.cfg.s("evergreen.review_max_tokens", 5000)) if prompt_name == "writer_guide" else None))
        past = [r["body_md"] for r in self.db.query(
            "SELECT body_md FROM articles WHERE id!=? AND body_md!='' AND status NOT IN ('rejected','failed')"
            " ORDER BY id DESC LIMIT 100", (art_id,))]
        allow = allowed_urls(self.cfg)
        try:
            draft = writer.write(topic, materials, art_id, prompt_name=prompt_name)
            result = checker.check(draft, items, materials, past, allow, art_id)
            revisions = 0
            while not result.passed and revisions < int(self.cfg.s("quality.max_revisions", 2)):
                if any("指示文" in b or "個人情報" in b for b in result.blockers):
                    break
                revisions += 1
                draft = writer.revise(draft, result.blockers + result.issues, materials, art_id)
                result = checker.check(draft, items, materials, past, allow, art_id)
            # 点数は合格で、残った問題が「根拠のない一文」だけなら、その文を消してもう一度だけ審査する（D35）
            pass_score = float(self.cfg.s("quality.pass_score", 90))
            if (not result.passed and result.unsupported and result.score >= pass_score
                    and all(b.startswith("出典で確認できない主張") for b in result.blockers)):
                new_body, n = remove_unsupported_sentences(draft.body, result.unsupported)
                if n:
                    self.db.event("info", "quality", f"#{art_id} 根拠のない{n}文を削除して再審査")
                    draft = replace(draft, body=new_body)
                    result = checker.check(draft, items, materials, past, allow, art_id)
        except ParseError as e:
            self._finish_article(art_id, "rejected", None, {"blockers": [f"出力形式エラー: {e}"]}, 0)
            return RunResult("skipped", f"記事の出力形式エラー: {e}", art_id)

        cost = self._article_cost(art_id)
        if not result.passed:
            self.db.execute("UPDATE articles SET title=?, body_md=?, meta_description=? WHERE id=?",
                            (draft.title, draft.body, draft.meta, art_id))
            self._finish_article(art_id, "rejected", result.score, json.loads(result.to_json()), revisions, cost)
            self._reject_streak(+1)
            self.db.event("info", "quality", f"#{art_id} 不合格のため公開中止: {result.blockers[:2] or result.issues[:2]}")
            reasons = "; ".join(str(x) for x in (result.blockers[:3] or result.issues[:3]))[:400]
            return RunResult("skipped", f"品質基準を満たさなかったため公開を中止しました（{result.score:.0f}点）: {reasons}", art_id)
        self._reject_streak(0)

        # SEO・内部リンク・収益化
        conflicts = keyword_conflicts(self.db, topic.get("keyword", ""))
        if conflicts:
            self.db.event("info", "seo", f"#{art_id} キーワードが近い既存記事: {conflicts[:2]}")
        related = related_articles(self.db, draft.tags, topic.get("category", ""), art_id)
        body = add_internal_links(draft.body, related)
        body, used_affs = apply_monetization(self.cfg, body, topic["tier"])
        body, auto_ok = apply_paywall(self.cfg, body, topic["tier"])
        gate = final_gate(body, {i["url"] for i in items}, allowed_urls(self.cfg) - {(self.cfg.s("media.site_url") or "").rstrip("/")},
                          self.cfg.s("media.site_url") or "")
        report = json.loads(result.to_json())
        report["affiliates"] = used_affs
        report["keyword_conflicts"] = conflicts
        if gate:
            report["blockers"] = gate
            self._finish_article(art_id, "rejected", result.score, report, revisions, cost)
            return RunResult("skipped", f"最終検査で公開中止: {gate[:2]}", art_id)

        meta = trim_meta(draft.meta)
        self.db.execute("UPDATE articles SET title=?, body_md=?, meta_description=?, tags=?, social_text=? WHERE id=?",
                        (draft.title, body, meta, ",".join(draft.tags), draft.social, art_id))
        self._finish_article(art_id, "ready", result.score, report, revisions, cost)
        self._save_outbox(art_id)
        for it in items:
            self.db.execute("UPDATE source_items SET used=1 WHERE id=?", (it["id"],))

        # 配信
        if not self.cfg.wp_configured and self._wp is None:
            return RunResult("ok", f"記事 #{art_id} を作成（WordPress未接続のため outbox に保存）", art_id)
        wp = self._wp or WordPress(self.cfg)
        # モック（テスト用定型文）は絶対に公開しない
        live = self.cfg.s("publish.mode") == "publish" and auto_ok and self.cfg.llm_mode == "live"
        # 予約投稿（future）は WordPress の内部タイマーが訪問者のアクセスで動く仕組みのため、
        # アクセスの少ないサイトでは時刻を過ぎても公開されないことがある。処理の直後にそのまま公開する（D34）
        when = datetime.now(JST) if live else None
        category = topic.get("category") or self.cfg.s("publish.default_category")
        media_id = self._eyecatch(wp, art_id, slug, draft.title, category)
        res = wp.upsert_post(slug=slug, title=draft.title, html=md_to_html(body), excerpt=meta,
                             status="publish" if live else "draft", category=category,
                             tags=draft.tags, publish_at=None, featured_media=media_id)
        check = wp.verify(res["id"])
        status = "published" if check["status"] in ("future", "publish") else "draft_posted"
        self.db.execute("UPDATE articles SET wp_post_id=?, url=?, status=?, published_at=? WHERE id=?",
                        (res["id"], check.get("link"), status, when.isoformat() if when else None, art_id))
        return RunResult("ok", f"記事 #{art_id} を WordPress に {check['status']} で保存", art_id)

    # ------------------------------------------------------------------
    def _eyecatch(self, wp, art_id: int, slug: str, title: str, category: str) -> int | None:
        """アイキャッチ画像を作ってWordPressに登録する。失敗しても記事の投稿は止めない。"""
        done = self.db.kv_get(f"eyecatch:{art_id}")
        if done:
            return int(done)
        try:
            from .eyecatch import render
            png = render(title, category, self.cfg.s("media.name") or "")
            if not png:
                self.db.event("warn", "eyecatch", "日本語フォントが無いため、アイキャッチ画像を作れませんでした")
                return None
            (self.cfg.root / "outbox").mkdir(exist_ok=True)
            (self.cfg.root / "outbox" / f"{slug}.png").write_bytes(png)
            mid = wp.upload_image(png, f"{slug}.png", title)
            self.db.kv_set(f"eyecatch:{art_id}", str(mid))
            return mid
        except Exception as e:  # noqa: BLE001
            self.db.event("warn", "eyecatch", self.cfg.redact(f"#{art_id} アイキャッチ画像の登録に失敗: {e}")[:300])
            return None

    def _backfill_eyecatch(self, limit: int = 3) -> None:
        """画像の無い既存の記事（下書き・予約済み）に、アイキャッチ画像を後から付ける。"""
        if not (self.cfg.wp_configured or self._wp):
            return
        rows = [r for r in self.db.query(
            "SELECT id, slug, title, category, wp_post_id FROM articles "
            "WHERE status IN ('draft_posted','published') AND wp_post_id IS NOT NULL ORDER BY id DESC LIMIT 50")
            if not self.db.kv_get(f"eyecatch:{r['id']}")][:limit]
        if not rows:
            return
        try:
            wp = self._wp or WordPress(self.cfg)
        except PublishError:
            return
        for r in rows:
            mid = self._eyecatch(wp, r["id"], r["slug"], r["title"], r["category"] or "")
            if mid:
                try:
                    wp.set_featured(r["wp_post_id"], mid)
                    self.db.event("info", "eyecatch", f"#{r['id']} にアイキャッチ画像を設定しました")
                except PublishError as e:
                    self.db.event("warn", "eyecatch", self.cfg.redact(str(e))[:300])

    def _article_cost(self, art_id: int) -> float:
        return float(self.db.scalar("SELECT SUM(cost_usd) FROM api_calls WHERE article_id=? AND mock=0", (art_id,)))

    def _finish_article(self, art_id, status, score, report, revisions, cost=0.0):
        self.db.execute("UPDATE articles SET status=?, quality_score=?, quality_report=?, revisions=?, cost_usd=? WHERE id=?",
                        (status, score, json.dumps(report, ensure_ascii=False), revisions, cost, art_id))

    def _save_outbox(self, art_id: int) -> Path:
        r = self.db.one("SELECT * FROM articles WHERE id=?", (art_id,))
        p = self.cfg.root / "outbox" / f"{r['slug']}.md"
        write(p, f"# {r['title']}\n\n> meta: {r['meta_description']}\n> tags: {r['tags']}\n> 区分: {r['tier']} / 品質: {r['quality_score']}点\n\n{r['body_md']}\n\n---\nSNS用: {r['social_text']}\n")
        return p

    def _reject_streak(self, delta: int) -> None:
        n = 0 if delta == 0 else int(self.db.kv_get("reject_streak", "0")) + delta
        self.db.kv_set("reject_streak", str(n))
        if n >= int(self.cfg.s("safety.reject_streak_limit", 5)):
            emergency_stop(self.cfg, self.db, f"品質不合格が{n}回連続。情報源またはプロンプトの見直しが必要です")

    def _track_failures(self, res: RunResult) -> None:
        n = int(self.db.kv_get("consecutive_failures", "0"))
        n = n + 1 if res.status == "failed" else 0
        self.db.kv_set("consecutive_failures", str(n))
        if n >= int(self.cfg.s("safety.consecutive_failure_limit", 3)):
            emergency_stop(self.cfg, self.db, f"日次処理が{n}回連続で失敗: {res.message}")
        if self.budget.level() == "stopped":
            emergency_stop(self.cfg, self.db, "予算上限の95%に到達")

    def _reports(self) -> None:
        write(self.cfg.root / "reports" / "dashboard.md", dashboard(self.cfg, self.db))
        write(self.cfg.root / "reports" / "review_list.md", review_list(self.cfg, self.db))

    # ------------------------------------------------------------------
    def weekly(self) -> RunResult:
        run_id = self.db.start_run("weekly")
        notes = []
        notes.append("収益CSV取込: %d件" % import_revenue_csv(self.db, self.cfg.root / "data" / "revenue.csv"))
        notes.append("会員CSV取込: %d件" % import_members_csv(self.db, self.cfg.root / "data" / "members.csv"))
        try:
            notes.append("Search Console: " + fetch_search_console(self.cfg, self.db))
        except Exception as e:  # noqa: BLE001
            notes.append(f"Search Console 取得失敗: {type(e).__name__}")
            self.db.event("warn", "analytics", f"Search Console 取得失敗: {type(e).__name__}")
        try:
            chk = (self._collector or Collector(self.cfg, self.db)).check_sources()
            ng = [k for k, v in chk.items() if v.startswith("NG")]
            notes.append(f"情報源の再検証: 有効 {len(chk) - len(ng)} / 無効 {len(ng)} {ng}")
            if ng:
                self.db.event("warn", "sources", f"取得できない情報源: {ng}")
        except Exception as e:  # noqa: BLE001
            notes.append(f"情報源の再検証に失敗: {type(e).__name__}")
        notes += weekly_improve(self.cfg, self.db)
        stopped, _ = is_stopped(self.cfg)
        llm = None if stopped else (self._llm or LLM(self.cfg, self.db, self.budget, run_id=run_id))
        rep = weekly_report(self.cfg, self.db, llm)
        rep += "\n## 今週の自動処理メモ\n" + "\n".join(f"- {n}" for n in notes) + "\n"
        from datetime import date
        y, w, _ = date.today().isocalendar()
        write(self.cfg.root / "reports" / "weekly" / f"{y}-W{w:02d}.md", rep)
        gz = bk.backup(self.cfg.db_path, self.cfg.root / "backups")
        ok = bk.verify(gz)
        if not ok:
            self.db.event("critical", "backup", "週次バックアップの検証に失敗")
        self.db.finish_run(run_id, "ok", "; ".join(notes))
        self._reports()
        flush_critical(self.cfg, self.db)
        return RunResult("ok", "; ".join(notes))
