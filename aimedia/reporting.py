"""Agent 10/01: 管理ダッシュボード・週次経営レポート・テスト記事一覧。

ダッシュボードは reports/dashboard.md（GitHub の非公開リポジトリ上で閲覧 = GitHub ログインで保護）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from .analytics import summary
from .budget import Budget
from .config import Config
from .db import DB, JST, now_iso, this_month, today
from .safety import is_stopped


def _yen(x: float | int | None) -> str:
    return "—" if x is None else f"{int(round(x)):,}円"


def dashboard(cfg: Config, db: DB) -> str:
    b = Budget(cfg, db)
    st = b.status()
    month = this_month()
    stopped, why = is_stopped(cfg)
    s = summary(db, month)
    last_run = db.one("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
    gen_today = db.scalar("SELECT COUNT(*) FROM articles WHERE substr(created_at,1,10)=?", (today(),))
    published = db.scalar("SELECT COUNT(*) FROM articles WHERE status='published'")
    drafts = db.query("SELECT id,title,status,quality_score FROM articles WHERE status IN ('draft_posted','ready') ORDER BY id DESC LIMIT 10")
    recent_q = db.query("SELECT id,title,status,quality_score,cost_usd FROM articles ORDER BY id DESC LIMIT 7")
    errors = db.query("SELECT ts,level,kind,message FROM events WHERE level IN ('error','critical','warn') ORDER BY id DESC LIMIT 8")
    activity = db.query("SELECT ts,level,kind,message FROM events WHERE kind IN ('collect','sources','plan','quality','daily') ORDER BY id DESC LIMIT 8")
    improvements = db.query("SELECT created_at,area,change,status FROM improvements ORDER BY id DESC LIMIT 5")
    pending = db.scalar("SELECT COUNT(*) FROM approvals WHERE status='pending'")
    profit = s["revenue_confirmed_jpy"] - st.total_jpy
    mode = cfg.s("publish.mode")
    lines = [
        f"# 管理ダッシュボード（{cfg.s('media.name')}）",
        f"_更新: {now_iso()}_  ",
        "",
        "## 稼働状況",
        f"- システム: {'🛑 停止中 — ' + why if stopped else '✅ 稼働中'}",
        f"- 公開モード: **{mode}**（draft=下書き保存のみ / publish=自動公開）",
        f"- AIモード: {cfg.llm_mode}（mock の場合は課金APIを呼んでいません）",
        f"- WordPress接続: {'設定済み' if cfg.wp_configured else '未設定'}",
        f"- 最終実行: {last_run['kind'] + ' / ' + last_run['status'] + ' / ' + last_run['started_at'] if last_run else 'なし'}",
        f"- 承認待ちの提案: {pending} 件",
        "",
        "## 今月のお金",
        "| 項目 | 金額 |", "|---|---|",
        f"| 月間売上（確定） | {_yen(s['revenue_confirmed_jpy'])} |",
        f"| 月間売上（未確定） | {_yen(s['revenue_pending_jpy'])} |",
        f"| 運営費合計 | {_yen(st.total_jpy)} |",
        f"| うち固定費 | {_yen(st.fixed_jpy)} |",
        f"| うちAPI利用料（推計・税込） | {_yen(st.api_jpy)} |",
        f"| 月間利益 | {_yen(profit)} |",
        f"| 予算消化率 | {st.ratio:.0%}（{b.level()}） |",
        f"| 残り予算 | {_yen(st.remaining_jpy)} |",
        "",
        "## コンテンツ",
        f"- 本日の記事生成数: {gen_today}",
        f"- 公開済み記事数: {published}",
        f"- 月間検索クリック: {s['search_clicks']:,} / 表示回数: {s['search_impressions']:,}",
        f"- 無料会員: {s['free_members'] if s['free_members'] is not None else '未入力'} / 有料会員: {s['paid_members'] if s['paid_members'] is not None else '未入力'}",
        "",
        "### 公開予定・下書き",
    ]
    lines += [f"- #{r['id']} {r['title']}（{r['status']}, {r['quality_score'] or '-'}点）" for r in drafts] or ["- なし"]
    lines += ["", "### 最近の品質審査", "| # | タイトル | 結果 | 点数 | 生成費用 |", "|---|---|---|---|---|"]
    lines += [f"| {r['id']} | {r['title']} | {r['status']} | {r['quality_score'] or '-'} | {_yen(b.usd_to_jpy(r['cost_usd']))} |" for r in recent_q] or ["| - | なし | | | |"]
    lines += ["", "## エラー・警告（最新8件）"]
    lines += [f"- {r['ts']} [{r['level']}] {r['kind']}: {r['message'][:160]}" for r in errors] or ["- なし"]
    lines += ["", "## 最近の処理ログ（収集・企画・審査）"]
    lines += [f"- {r['ts']} [{r['kind']}] {r['message'][:200]}" for r in activity] or ["- なし"]
    lines += ["", "## 改善施策"]
    lines += [f"- {r['created_at'][:10]} [{r['status']}] {r['area']}: {r['change'][:160]}" for r in improvements] or ["- まだありません"]
    return "\n".join(lines) + "\n"


def weekly_data(cfg: Config, db: DB) -> dict:
    since = (datetime.now(JST) - timedelta(days=7)).isoformat()
    b = Budget(cfg, db)
    arts = db.query("SELECT status, COUNT(*) c FROM articles WHERE created_at>=? GROUP BY status", (since,))
    by = {r["status"]: r["c"] for r in arts}
    total = sum(by.values())
    passed = by.get("published", 0) + by.get("draft_posted", 0) + by.get("ready", 0)
    runs = db.query("SELECT status, COUNT(*) c FROM runs WHERE started_at>=? GROUP BY status", (since,))
    rb = {r["status"]: r["c"] for r in runs}
    calls = db.one("SELECT COUNT(*) n, SUM(input_tokens) i, SUM(output_tokens) o, SUM(cost_jpy) j FROM api_calls WHERE ts>=? AND mock=0", (since,))
    top = db.query("SELECT page, SUM(clicks) c, SUM(impressions) im FROM metrics_daily WHERE date>=? GROUP BY page ORDER BY c DESC LIMIT 5",
                   (since[:10],))
    return {
        "期間": f"{since[:10]}〜{today()}",
        "生成記事数": total, "品質合格数": passed,
        "品質合格率": round(passed / total, 2) if total else None,
        "実行回数": sum(rb.values()), "失敗実行": rb.get("failed", 0),
        "API呼び出し": calls["n"] or 0, "入力トークン": calls["i"] or 0, "出力トークン": calls["o"] or 0,
        "API費用円": round(calls["j"] or 0), "1記事あたりAPI費用円": round((calls["j"] or 0) / passed) if passed else None,
        "予算": {"消化率": round(b.status().ratio, 3), "残り円": round(b.status().remaining_jpy)},
        "検索上位ページ": [dict(r) for r in top],
        "売上・会員": summary(db, this_month()),
    }


def weekly_report(cfg: Config, db: DB, llm=None) -> str:
    data = weekly_data(cfg, db)
    narrative = ""
    if llm is not None:
        from .prompts import load_prompt
        try:
            narrative = llm.complete("strategist", "light", "あなたは慎重な事業責任者です。",
                                     load_prompt(cfg, "weekly_strategist", data=json.dumps(data, ensure_ascii=False, indent=1)))
        except Exception as e:  # noqa: BLE001  予算停止などでも数値レポートは出す
            narrative = f"（AI所見は生成できませんでした: {type(e).__name__}）"
    body = [f"# 週次経営レポート {data['期間']}", "", "## 数値", "```json",
            json.dumps(data, ensure_ascii=False, indent=2), "```", "", narrative or "", "",
            "> 注: データが少ない段階の増減は偶然の可能性があります。売上は ASP・codoc の確定値を記入した分のみ集計しています。"]
    return "\n".join(body) + "\n"


def review_list(cfg: Config, db: DB) -> str:
    """テスト段階用: 生成記事・出典・品質評価・費用・問題点の一覧。"""
    b = Budget(cfg, db)
    rows = db.query("SELECT * FROM articles ORDER BY id DESC LIMIT 30")
    out = ["# テスト記事レビュー一覧", "", "| # | タイトル | 状態 | 点数 | 費用 | 出典数 | 主な問題 |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        rep = json.loads(r["quality_report"] or "{}")
        n_src = db.scalar("SELECT COUNT(*) FROM article_sources WHERE article_id=?", (r["id"],))
        probs = "; ".join((rep.get("blockers") or [])[:2] + (rep.get("issues") or [])[:1])[:120] or "なし"
        out.append(f"| {r['id']} | {r['title']} | {r['status']} | {r['quality_score'] or '-'} | "
                   f"{_yen(b.usd_to_jpy(r['cost_usd']))} | {n_src} | {probs.replace('|', '/')} |")
    return "\n".join(out) + "\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
