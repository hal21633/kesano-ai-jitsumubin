import json

import pytest

from aimedia import backup as bk
from aimedia.collector import Collector
from aimedia.pipeline import Pipeline
from aimedia.publisher import PublishError, WordPress
from aimedia.safety import is_stopped
from aimedia.textutil import md_to_html
from tests.conftest import FakeResp


class FakeWP:
    """WordPress REST API の最小限の偽物。"""
    def __init__(self, fail_times=0):
        self.posts, self.terms, self.headers, self.auth, self.media = {}, {}, {}, None, {}
        self.fail_times = fail_times
        self.log = []

    def request(self, method, url, params=None, json=None, **kw):
        self.log.append((method, url))
        if self.fail_times:
            self.fail_times -= 1
            return FakeResp(503)
        path = url.split("/wp-json/wp/v2", 1)[1]
        if path == "/users/me":
            return FakeResp(200, {"slug": "bot", "roles": ["editor"]})
        if path in ("/categories", "/tags"):
            if method == "GET":
                return FakeResp(200, [t for t in self.terms.values() if t["name"] == params["search"]])
            tid = len(self.terms) + 1
            self.terms[tid] = {"id": tid, "name": json["name"]}
            return FakeResp(201, self.terms[tid])
        if path == "/media" and method == "POST":
            mid = 900 + len(self.media)
            self.media[mid] = {"id": mid, "bytes": kw.get("data"), "headers": kw.get("headers")}
            return FakeResp(201, self.media[mid])
        if path.startswith("/media/"):
            mid = int(path.split("/")[2])
            self.media[mid].update(json or {})
            return FakeResp(200, self.media[mid])
        if path == "/posts" and method == "GET":
            return FakeResp(200, [p for p in self.posts.values() if p["slug"] == params["slug"]])
        if path == "/posts" and method == "POST":
            pid = len(self.posts) + 100
            self.posts[pid] = {**json, "id": pid, "link": f"https://site.example/{json['slug']}/"}
            return FakeResp(201, self.posts[pid])
        if path.startswith("/posts/"):
            pid = int(path.split("/")[2])
            if method == "POST":
                self.posts[pid].update(json)
            return FakeResp(200, self.posts[pid])
        return FakeResp(404)


def wp_cfg(cfg):
    cfg.env.update({"WP_BASE_URL": "https://site.example", "WP_USERNAME": "bot", "WP_APP_PASSWORD": "abcd efgh ijkl"})
    return cfg


def test_wp_requires_https(cfg):
    wp_cfg(cfg)
    cfg.env["WP_BASE_URL"] = "http://site.example"
    with pytest.raises(PublishError):
        WordPress(cfg)


def test_wp_upsert_is_idempotent(cfg):
    s = FakeWP()
    wp = WordPress(wp_cfg(cfg), session=s, sleep=lambda _: None)
    a = wp.upsert_post(slug="x1", title="t", html="<p>a</p>", excerpt="e", status="draft", category="AI", tags=["a"])
    b = wp.upsert_post(slug="x1", title="t2", html="<p>b</p>", excerpt="e", status="draft", category="AI", tags=["a"])
    assert a["id"] == b["id"] and len(s.posts) == 1 and s.posts[a["id"]]["title"] == "t2"
    assert len(s.terms) == 2  # カテゴリ・タグを重複作成しない


def test_wp_retry_then_ok(cfg):
    s = FakeWP(fail_times=2)
    wp = WordPress(wp_cfg(cfg), session=s, sleep=lambda _: None)
    assert wp.health()["user"] == "bot"


def make_pipeline(cfg, db, feeds, wp=None):
    return Pipeline(cfg, db, collector=Collector(cfg, db, session=feeds), wp=wp)


def test_daily_end_to_end_without_wordpress(cfg, db, feeds):
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "ok", res.message
    art = db.one("SELECT * FROM articles WHERE id=?", (res.article_id,))
    assert art["status"] == "ready" and art["quality_score"] >= 90
    assert (cfg.root / "outbox" / f"{art['slug']}.md").exists()
    assert (cfg.root / "reports" / "dashboard.md").exists()
    assert "けさのAI実務便" in (cfg.root / "reports" / "dashboard.md").read_text()
    assert db.scalar("SELECT COUNT(*) FROM article_sources WHERE article_id=?", (art["id"],)) >= 2
    assert list((cfg.root / "backups").glob("db-*.sqlite.gz"))
    # 同じ日に2回目 → 上限1本なので作らない
    res2 = make_pipeline(cfg, db, feeds).daily()
    assert res2.status == "skipped" and db.scalar("SELECT COUNT(*) FROM articles") == 1


def test_daily_posts_draft_to_wordpress(cfg, db, feeds):
    s = FakeWP()
    wp = WordPress(wp_cfg(cfg), session=s, sleep=lambda _: None)
    res = make_pipeline(cfg, db, feeds, wp).daily()
    assert res.status == "ok", res.message
    post = next(iter(s.posts.values()))
    assert post["status"] == "draft"  # 承認前は必ず下書き
    assert "<h2>" in post["content"] and "AIが下書き" in post["content"]
    art = db.one("SELECT * FROM articles")
    assert art["status"] == "draft_posted" and art["wp_post_id"] == post["id"]


def test_mock_is_never_published_even_in_publish_mode(cfg, db, feeds):
    cfg.settings["publish"]["mode"] = "publish"
    s = FakeWP()
    res = make_pipeline(cfg, db, feeds, WordPress(wp_cfg(cfg), session=s, sleep=lambda _: None)).daily()
    assert res.status == "ok"
    assert next(iter(s.posts.values()))["status"] == "draft"


def test_stopped_system_does_nothing(cfg, db, feeds):
    (cfg.root / "STOP").write_text("x")
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "stopped" and db.scalar("SELECT COUNT(*) FROM articles") == 0


def test_budget_restriction_skips_generation(cfg, db, feeds):
    db.execute("INSERT INTO fixed_costs(month,label,amount_jpy) VALUES(strftime('%Y-%m','now','+9 hours'),'server',9100)")
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "skipped" and "予算" in res.message
    assert db.scalar("SELECT COUNT(*) FROM articles") == 0


def test_reject_streak_triggers_emergency_stop(cfg, db, feeds, monkeypatch):
    cfg.settings["safety"]["reject_streak_limit"] = 1
    import aimedia.mock as m
    orig = m.mock_response
    monkeypatch.setattr(m, "mock_response",
                        lambda a, s, u: orig(a, s, u).replace("## 出典", "導入社数は5,000社。\n## 出典") if a in ("writer", "reviser") else orig(a, s, u))
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "skipped"
    art = db.one("SELECT * FROM articles")
    assert art["status"] == "rejected" and art["revisions"] == 2  # 修正は最大2回
    assert is_stopped(cfg)[0]


def test_consecutive_failures_stop(cfg, db, feeds):
    cfg.settings["safety"]["consecutive_failure_limit"] = 2
    p = make_pipeline(cfg, db, feeds)
    from aimedia.pipeline import RunResult
    p._track_failures(RunResult("failed", "x"))
    assert not is_stopped(cfg)[0]
    p._track_failures(RunResult("failed", "x"))
    assert is_stopped(cfg)[0]


def test_weekly_runs_and_writes_report(cfg, db, feeds):
    make_pipeline(cfg, db, feeds).daily()
    (cfg.root / "data" / "revenue.csv").write_text("date,source,amount_jpy,status,note\n2026-12-10,a8,1200,confirmed,test\n")
    res = make_pipeline(cfg, db, feeds).weekly()
    assert res.status == "ok"
    reps = list((cfg.root / "reports" / "weekly").glob("*.md"))
    assert reps and "週次経営レポート" in reps[0].read_text()
    assert db.scalar("SELECT SUM(amount_jpy) FROM revenue") == 1200


def test_backup_restore_roundtrip(cfg, db):
    db.kv_set("x", "before")
    gz = bk.backup(cfg.db_path, cfg.root / "backups")
    assert bk.verify(gz)
    db.kv_set("x", "after")
    db.close()
    bk.restore(gz, cfg.db_path)
    from aimedia.db import DB
    assert DB(cfg.db_path).kv_get("x") == "before"


def test_md_to_html():
    h = md_to_html("## 見出し\n\n本文 **強調** [リンク](https://a.example)\n\n- a\n- b\n\n| A | B |\n|---|---|\n| 1 | 2 |\n<!-- PAYWALL -->")
    assert "<h2>見出し</h2>" in h and "<strong>強調</strong>" in h and '<a href="https://a.example"' in h
    assert "<ul><li>a</li><li>b</li></ul>" in h and "<td>1</td>" in h and "<!-- PAYWALL -->" in h
    assert "<script>" not in md_to_html("<script>x</script>")


def test_fixed_costs_csv_imported_before_budget_check(cfg, db, feeds):
    from aimedia.db import this_month
    (cfg.root / "data" / "fixed_costs.csv").write_text(f"month,label,amount_jpy\n{this_month()},server,9200\n")
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "skipped" and "予算" in res.message


def test_single_official_source_is_enough(cfg, db, feeds, monkeypatch):
    """公式発表1件だけを根拠にした企画も採用される（2件必須にしない）。"""
    import aimedia.mock as m
    orig = m.mock_response

    def one_source(agent, s, u):
        out = orig(agent, s, u)
        if agent == "planner":
            data = json.loads(out)
            for c in data["candidates"]:
                c["item_ids"] = c["item_ids"][:1]
            return json.dumps(data, ensure_ascii=False)
        return out
    monkeypatch.setattr(m, "mock_response", one_source)
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "ok", res.message
    assert db.scalar("SELECT COUNT(*) FROM article_sources") == 1


def test_skip_reason_is_reported(cfg, db, feeds, monkeypatch):
    import aimedia.mock as m
    monkeypatch.setattr(m, "mock_response", lambda a, s, u: "これはJSONではありません" if a == "planner" else "")
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "skipped" and "JSON" in res.message
    assert "最近の処理ログ" in (cfg.root / "reports" / "dashboard.md").read_text()


def test_old_announcements_are_not_planned(cfg, db, feeds):
    """発表日が古い記事（例: 1年前）は、今日取得しても企画に使わない。"""
    from aimedia.planner import Planner
    from aimedia.llm import LLM
    from aimedia.budget import Budget
    Collector(cfg, db, session=feeds).collect()
    db.execute("UPDATE source_items SET published_at='2025-09-17T00:00:00+09:00'")
    p = Planner(cfg, db, LLM(cfg, db, Budget(cfg, db)))
    assert p.fresh_items() == []
    assert p.plan() is None and "0件" in p.last_reason


def test_truncated_planner_json_is_salvaged(cfg, db, feeds, monkeypatch):
    import aimedia.mock as m
    orig = m.mock_response
    monkeypatch.setattr(m, "mock_response",
                        lambda a, s, u: orig(a, s, u)[:-2] + ', {"title": "途中で切れた候補", "item_' if a == "planner" else orig(a, s, u))
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "ok", res.message


def test_rejection_reason_is_in_run_message(cfg, db, feeds, monkeypatch):
    import aimedia.mock as m
    orig = m.mock_response
    monkeypatch.setattr(m, "mock_response",
                        lambda a, s, u: orig(a, s, u).replace("## 出典", "導入社数は5,000社。\n## 出典") if a in ("writer", "reviser") else orig(a, s, u))
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "skipped" and "5000社" in res.message and "点" in res.message


def test_official_page_body_enriches_materials(cfg, db, feeds):
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "ok", res.message
    body = db.scalar("SELECT body_text FROM source_items s JOIN article_sources a ON a.item_id=s.id LIMIT 1", default="")
    assert "[公式ページ本文の抜粋]" in body and "メニュー" not in body  # main 部分だけを使う


def test_thin_materials_are_skipped(cfg, db, feeds):
    for u in list(feeds.mapping):
        if "/news/" in u or "/changelog/" in u:
            del feeds.mapping[u]  # 本文ページが取れない → 要約だけで短い
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "skipped" and "資料が短すぎる" in res.message
    assert db.scalar("SELECT COUNT(*) FROM api_calls WHERE agent='writer'") == 0  # 執筆費用をかけない


def test_items_are_capped_per_source(cfg, db, feeds):
    from aimedia.planner import Planner
    from aimedia.llm import LLM
    from aimedia.budget import Budget
    from aimedia.db import now_iso
    for i in range(20):
        db.execute("INSERT INTO source_items(source_id,url,title,published_at,fetched_at,content_hash,body_text,trust)"
                   " VALUES('flood',?,?,?,?,?,?,1)", (f"https://f.example/{i}", f"t{i}", now_iso(), now_iso(), f"h{i}", "x"))
    Collector(cfg, db, session=feeds).collect()
    items = Planner(cfg, db, LLM(cfg, db, Budget(cfg, db))).fresh_items()
    assert sum(1 for r in items if r["source_id"] == "flood") == 6
    assert any(r["source_id"] != "flood" for r in items)


def test_source_weight_affects_score(cfg, db):
    from aimedia.planner import Planner
    from aimedia.llm import LLM
    from aimedia.budget import Budget
    cfg.sources = [{"id": "m365", "weight": 1.3}, {"id": "aws", "weight": 0.6}]
    p = Planner(cfg, db, LLM(cfg, db, Budget(cfg, db)))
    c = {"title": "x", "reader_value": 4, "evidence_strength": 4, "monetization_fit": 3}
    assert p.score(c, [], ["m365"]) > p.score(c, [], ["aws"])
    assert p.score({"title": "y", "reader_value": "高い"}, [], []) > 0  # 不正な値でも落ちない


def test_large_feed_limit_per_source(cfg, db, feeds):
    big = b"<rss><channel>" + b"<item><title>t</title><link>https://a.example/x</link></item>" * 40000 + b"</channel></rss>"
    feeds.mapping["https://big.example/rss"] = big  # 約2.4MB
    cfg.sources.append({"id": "big", "url": "https://big.example/rss", "trust": 1, "verified": True})
    assert Collector(cfg, db, session=feeds).collect()["error"] == 1  # 既定の2MBでは受け取らない
    cfg.sources[-1]["max_bytes"] = 6_000_000
    assert Collector(cfg, db, session=feeds).collect()["error"] == 0


def test_streak_is_reset_after_resume(cfg, db, feeds):
    db.kv_set("reject_streak", "5")
    res = make_pipeline(cfg, db, feeds).daily()  # STOP ファイルは無い = 再開された状態
    assert res.status == "ok", res.message
    assert db.kv_get("reject_streak") == "0"


def test_eyecatch_is_uploaded_and_set(cfg, db, feeds):
    from aimedia.eyecatch import find_font
    if not find_font():
        pytest.skip("日本語フォントが無い環境")
    s = FakeWP()
    res = make_pipeline(cfg, db, feeds, WordPress(wp_cfg(cfg), session=s, sleep=lambda _: None)).daily()
    assert res.status == "ok", res.message
    post = next(iter(s.posts.values()))
    media = s.media[post["featured_media"]]
    assert media["bytes"][:8] == b"\x89PNG\r\n\x1a\n" and media["alt_text"] == post["title"]
    art = db.one("SELECT slug FROM articles")
    assert (cfg.root / "outbox" / f"{art['slug']}.png").exists()


def test_eyecatch_backfill_for_existing_draft(cfg, db, feeds):
    from aimedia.eyecatch import find_font
    if not find_font():
        pytest.skip("日本語フォントが無い環境")
    s = FakeWP()
    wp = WordPress(wp_cfg(cfg), session=s, sleep=lambda _: None)
    s.posts[100] = {"id": 100, "slug": "old", "title": "既存の下書き", "status": "draft", "link": "https://site.example/old/"}
    db.execute("INSERT INTO articles(idempotency_key,slug,title,body_md,category,status,created_at,wp_post_id)"
               " VALUES('k-old','old','既存の下書き','x','AIツール更新','draft_posted','2026-12-23T00:00:00+09:00',100)")
    (cfg.root / "STOP").write_text("x")  # 停止中でも…
    make_pipeline(cfg, db, feeds, wp).daily()
    assert "featured_media" not in s.posts[100]  # …停止中は何もしない
    (cfg.root / "STOP").unlink()
    make_pipeline(cfg, db, feeds, wp).daily()
    assert s.posts[100].get("featured_media") in s.media


def test_no_font_skips_image_but_posts_article(cfg, db, feeds, monkeypatch):
    import aimedia.eyecatch as e
    monkeypatch.setattr(e, "find_font", lambda: None)
    s = FakeWP()
    res = make_pipeline(cfg, db, feeds, WordPress(wp_cfg(cfg), session=s, sleep=lambda _: None)).daily()
    assert res.status == "ok"
    assert "featured_media" not in next(iter(s.posts.values()))
    assert db.scalar("SELECT COUNT(*) FROM events WHERE kind='eyecatch'") >= 1
