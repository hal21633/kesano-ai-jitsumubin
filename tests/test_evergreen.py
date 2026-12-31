"""導入ガイド記事（D31）のテスト。"""
from datetime import datetime

import yaml

from aimedia.collector import Collector
from aimedia.db import JST
from aimedia.evergreen import GuidePlanner, is_guide_day, load_topics
from aimedia.pipeline import Pipeline
from tests.conftest import PAGE, FeedSession
from tests.test_publish_pipeline import FakeWP, wp_cfg

G1 = "https://vendor.example/business/"
G2 = "https://vendor.example/compare/"
GPAGE = PAGE.replace(b"<html>", "<html><head><title>サービス公式 プラン</title></head>".encode())


def guide_setup(cfg, monkeypatch, pages=None):
    cfg.settings["evergreen"] = {"enabled": True, "weekday": 6, "min_material_chars": 1500}
    (cfg.root / "config" / "evergreen.yaml").write_text(yaml.safe_dump({"topics": [
        {"id": "svc-start", "title": "サービスを小さな会社で始める前に確認すること",
         "keyword": "サービス 導入", "category": "比較・選び方", "angle": "導入前の確認",
         "urls": [G1, G2]},
        {"id": "svc-two", "title": "二本目のガイド", "urls": [G1]},
    ]}, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr("aimedia.pipeline.is_guide_day", lambda cfg: True)
    return FeedSession(pages if pages is not None else {G1: GPAGE, G2: GPAGE})


def test_real_topic_file_is_valid(root):
    from aimedia.config import load_config
    topics = load_topics(load_config(root))
    assert len(topics) >= 5
    assert len({t["id"] for t in topics}) == len(topics)
    for t in topics:
        assert all(u.startswith("https://") for u in t["urls"])
        assert "pricing.html" not in " ".join(t["urls"])  # robots.txt で禁止されているページは使わない


def test_guide_day(cfg):
    cfg.settings["evergreen"] = {"enabled": True, "weekday": 6}
    assert is_guide_day(cfg, datetime(2026, 12, 27, 6, tzinfo=JST))       # 日曜
    assert not is_guide_day(cfg, datetime(2026, 12, 28, 6, tzinfo=JST))   # 月曜
    cfg.settings["evergreen"]["enabled"] = False
    assert not is_guide_day(cfg, datetime(2026, 12, 27, 6, tzinfo=JST))


def test_guide_article_published_and_not_repeated(cfg, db, monkeypatch):
    session = guide_setup(cfg, monkeypatch)
    s = FakeWP()
    from aimedia.publisher import WordPress
    p = Pipeline(wp_cfg(cfg), db, collector=Collector(cfg, db, session=session),
                 wp=WordPress(cfg, session=s, sleep=lambda _: None))
    res = p.daily()
    assert res.status == "ok", res.message
    art = db.one("SELECT * FROM articles WHERE id=?", (res.article_id,))
    assert art["idempotency_key"] == "guide-svc-start" and art["slug"] == "guide-svc-start"
    assert db.scalar("SELECT COUNT(*) FROM article_sources WHERE article_id=?", (art["id"],)) == 2
    assert any(p_["slug"] == "guide-svc-start" for p_ in s.posts.values())
    # 書き終わった企画は飛ばして次の企画へ
    assert GuidePlanner(cfg, db, None).next_topic()["id"] == "svc-two"


def test_guide_falls_back_to_news_when_pages_unavailable(cfg, db, feeds, monkeypatch):
    guide_setup(cfg, monkeypatch, pages={})
    p = Pipeline(cfg, db, collector=Collector(cfg, db, session=feeds))
    res = p.daily()
    assert res.status == "ok", res.message
    art = db.one("SELECT * FROM articles WHERE id=?", (res.article_id,))
    assert art["idempotency_key"].startswith("topic-")   # ニュース記事で代替
    assert "ガイド記事は見送り" in res.message


def test_guide_respects_robots(cfg, db, monkeypatch):
    pages = {G1: PAGE, G2: PAGE, "https://vendor.example/robots.txt": b"User-agent: *\nDisallow: /compare/\n"}
    session = guide_setup(cfg, monkeypatch, pages)
    gp = GuidePlanner(cfg, db, Collector(cfg, db, session=session))
    assert gp.fetch_page(G2) is None
    assert gp.fetch_page(G1) is not None


def test_truncated_output_is_rejected():
    import pytest
    from aimedia.writer import ParseError, parse_draft
    with pytest.raises(ParseError):
        parse_draft("TITLE: t\nMETA: m\nTAGS: a\n---BODY---\n## 見出し\n本文が途中で")
    with pytest.raises(ParseError):   # 出典の途中で切れた
        parse_draft("TITLE: t\nMETA: m\nTAGS: a\n---BODY---\n## 見出し\n本文\n## 出典\n- https://ex.com/a\n- Microsoft 365 ロード")


def test_missing_social_only_is_accepted():
    from aimedia.writer import parse_draft
    d = parse_draft("TITLE: t\nMETA: 紹介文の代わり\nTAGS: a\n---BODY---\n## 見出し\n本文\n## 出典\n- https://ex.com/a\n")
    assert d.social == "紹介文の代わり" and d.body.endswith("https://ex.com/a")


def test_prompt_length_fits_output_limit(cfg):
    from aimedia.writer import Writer
    assert Writer(cfg, None).target_max_chars() <= 6000 * 0.6
    assert Writer(cfg, None, max_tokens=12000).target_max_chars() == min(7200, cfg.s("quality.max_chars", 7000))



def test_guide_page_emails_removed(cfg, db, monkeypatch):
    page = GPAGE.replace(b"</p>", " you@your-company.com</p>".encode(), 1)
    session = guide_setup(cfg, monkeypatch, {G1: page})
    item = GuidePlanner(cfg, db, Collector(cfg, db, session=session)).fetch_page(G1)
    assert "@" not in item["body_text"] and "（メールアドレス）" in item["body_text"]


def test_guide_writer_gets_larger_output_limit(cfg, db, monkeypatch):
    session = guide_setup(cfg, monkeypatch)
    seen = []
    from aimedia.llm import LLM
    orig = LLM.complete
    def spy(self, agent, tier, system, user, max_tokens=None, article_id=None):
        if agent == "writer":
            seen.append(max_tokens)
        return orig(self, agent, tier, system, user, max_tokens=max_tokens, article_id=article_id)
    monkeypatch.setattr(LLM, "complete", spy)
    Pipeline(cfg, db, collector=Collector(cfg, db, session=session)).daily()
    assert seen and seen[0] == 12000


def test_reviewer_retries_once_on_broken_json(cfg, db, monkeypatch):
    session = guide_setup(cfg, monkeypatch)
    from aimedia.llm import LLM
    orig, calls = LLM.complete, []
    def flaky(self, agent, tier, system, user, max_tokens=None, article_id=None):
        if agent == "reviewer":
            calls.append(max_tokens)
            if len(calls) == 1:
                return '{"scores": {"accuracy": 20, "source_reliability"'   # 途中で切れたJSON
        return orig(self, agent, tier, system, user, max_tokens=max_tokens, article_id=article_id)
    monkeypatch.setattr(LLM, "complete", flaky)
    res = Pipeline(cfg, db, collector=Collector(cfg, db, session=session)).daily()
    assert res.status == "ok", res.message
    assert calls[:2] == [5000, 10000]


def test_live_publish_is_immediate_not_scheduled(cfg, db, monkeypatch):
    """予約投稿は低アクセスのサイトで公開されないことがあるため、すぐ公開する（D34）。"""
    session = guide_setup(cfg, monkeypatch)
    s = FakeWP()
    from aimedia.publisher import WordPress
    c = wp_cfg(cfg)
    c.settings["publish"]["mode"] = "publish"
    monkeypatch.setattr(type(c), "llm_mode", property(lambda self: "live"))
    from aimedia.llm import LLM
    monkeypatch.setattr(LLM, "mock", property(lambda self: True))   # 課金APIは呼ばない
    p = Pipeline(c, db, collector=Collector(c, db, session=session),
                 wp=WordPress(c, session=s, sleep=lambda _: None))
    res = p.daily()
    posted = [x for x in s.posts.values()]
    assert posted, res.message
    assert all(x["status"] in ("publish", "draft") for x in posted)
    assert not any(x["status"] == "future" for x in posted)
