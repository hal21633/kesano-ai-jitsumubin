from aimedia.budget import Budget
from aimedia.llm import LLM
from aimedia.mock import mock_response
from aimedia.prompts import materials_block
from aimedia.quality import QualityChecker, final_gate
from aimedia.writer import parse_draft

SOURCES = [
    {"id": 1, "title": "議事録の自動要約機能を追加", "url": "https://a.example/n1", "published_at": None,
     "fetched_at": "2026-12-16", "trust": 1,
     "body_text": "Business プランの利用者向けに議事録の自動要約機能を提供開始。提供開始日は12月14日。"},
    {"id": 2, "title": "請求書AI補助", "url": "https://a.example/n2", "published_at": None,
     "fetched_at": "2026-12-16", "trust": 1, "body_text": "請求書の明細をAIが提案する機能を全プランで提供。"},
]


def good_draft():
    mats = materials_block(SOURCES)
    return parse_draft(mock_response("writer", "", "## 資料\n" + mats)), mats


def checker(cfg, db):
    return QualityChecker(cfg, LLM(cfg, db, Budget(cfg, db)))


def test_good_article_passes(cfg, db):
    d, mats = good_draft()
    r = checker(cfg, db).check(d, SOURCES, mats, [], set())
    assert r.passed, r.blockers
    assert r.score >= 90


def _with(d, extra):
    d.body = d.body.replace("## 出典", extra + "\n\n## 出典")
    return d


def test_fabricated_number_blocked(cfg, db):
    d, mats = good_draft()
    _with(d, "導入企業は3,000社を超えました。")
    r = checker(cfg, db).check(d, SOURCES, mats, [], set())
    assert not r.passed and any("数値" in b for b in r.blockers)


def test_number_in_source_is_ok(cfg, db):
    d, mats = good_draft()
    _with(d, "提供開始日は12月14日です。")
    assert checker(cfg, db).check(d, SOURCES, mats, [], set()).passed


def test_unknown_url_blocked(cfg, db):
    d, mats = good_draft()
    _with(d, "詳しくは https://fake.example/x を参照。")
    r = checker(cfg, db).check(d, SOURCES, mats, [], set())
    assert any("URL" in b for b in r.blockers)


def test_fake_experience_and_hype_blocked(cfg, db):
    d, mats = good_draft()
    _with(d, "実際に使ってみたところ、誰でも簡単に効率化できました。")
    r = checker(cfg, db).check(d, SOURCES, mats, [], set())
    assert any("体験" in b for b in r.blockers) and any("誇大" in b for b in r.blockers)


def test_pii_blocked_without_ai_review(cfg, db):
    d, mats = good_draft()
    _with(d, "問い合わせは taro@example.com まで。")
    r = checker(cfg, db).check(d, SOURCES, mats, [], set())
    assert not r.passed and r.scores == {}  # AI審査に回さない
    assert db.scalar("SELECT COUNT(*) FROM api_calls WHERE agent='reviewer'") == 0


def test_verbatim_copy_blocked(cfg, db):
    src = [dict(s) for s in SOURCES]
    src[0]["body_text"] = "あ" * 10 + "これは出典の文章をそのまま長く写した場合に転載として検出されるべき非常に長い一文であり、検出の閾値である六十文字を確実に超えるように書かれています。"
    d, mats = good_draft()
    _with(d, src[0]["body_text"][10:])
    r = checker(cfg, db).check(d, src, mats, [], set())
    assert any("転載" in b for b in r.blockers)


def test_duplicate_blocked(cfg, db):
    d, mats = good_draft()
    r = checker(cfg, db).check(d, SOURCES, mats, [d.body], set())
    assert any("重複" in b for b in r.blockers)


def test_ai_reviewer_unsupported_claim_blocks(cfg, db):
    d, mats = good_draft()
    _with(d, "NG_TEST")
    r = checker(cfg, db).check(d, SOURCES, mats, [], set())
    assert any("出典で確認できない主張" in b for b in r.blockers)


def test_final_gate_affiliate_disclosure():
    aff = {"https://px.a8.net/x"}
    body = "本文\n- [サービス](https://px.a8.net/x)（PR）\n## 出典\n- https://a.example/n1"
    # 冒頭400字以内に「広告」等が無い長文
    body = "あ" * 500 + body
    assert any("広告表記" in b for b in final_gate(body, {"https://a.example/n1"}, aff, ""))
    assert final_gate("※本記事には広告が含まれます。\n" + body, {"https://a.example/n1"}, aff, "") == []
    assert final_gate("https://unapproved.example/aff", set(), aff, "")
    assert final_gate("[内部](https://site.example/post-1)", set(), aff, "https://site.example") == []


def test_salvage_truncated_planner_output():
    from aimedia.prompts import salvage_candidates
    raw = '```json\n{"candidates": [{"title": "A {括弧}", "item_ids": [1]}, {"title": "B", "item_ids": [2]}, {"title": "途中で切'
    got = salvage_candidates(raw)
    assert [c["title"] for c in got] == ["A {括弧}", "B"]


def test_planner_materials_are_shortened():
    from aimedia.prompts import materials_block
    item = dict(SOURCES[0], body_text="あ" * 3000)
    assert len(materials_block([item], max_body=500)) < 1200
    assert len(materials_block([item])) > 3000


def test_dates_from_published_at_are_verified(cfg, db):
    src = [dict(s) for s in SOURCES]
    src[0]["published_at"] = "2026-12-18T19:32:00+00:00"   # 日本時間では12月19日
    d, mats = good_draft()
    _with(d, "2026年12月18日（日本時間では12月19日）に発表されました。")
    r = checker(cfg, db).check(d, src, mats, [], set())
    assert not any("数値" in b for b in r.blockers), r.blockers
    _with(d, "2026年11月3日にも予告がありました。")
    r = checker(cfg, db).check(d, src, mats, [], set())
    assert any("数値" in b for b in r.blockers)  # 公開日以外の日付は引き続き止める


def test_quoting_source_title_in_citations_is_not_copying(cfg, db):
    src = [dict(s) for s in SOURCES]
    title = "Amazon Simple Email Service now supports Domain Connect for automated DNS configuration"
    src[0]["title"] = title
    src[0]["body_text"] = title + "\n" + src[0]["body_text"]
    d, mats = good_draft()
    d.body = d.body.replace("## 出典\n", f"## 出典\n- {title}\n")
    r = checker(cfg, db).check(d, src, mats, [], set())
    assert not any("転載" in b for b in r.blockers), r.blockers


def test_english_dates_in_source_are_verified(cfg, db):
    from aimedia.quality import english_dates_to_ja
    t = english_dates_to_ja("Deprecated on December 17, 2026. Notice from Nov 13. Ends 3 March 2027. In November 2026. 2026-12-08")
    for x in ("2026年12月17日", "11月13日", "2027年3月3日", "2026年11月", "2026年12月8日"):
        assert x in t, x
    src = [dict(s) for s in SOURCES]
    src[1]["body_text"] += " The models will be deprecated on December 17, 2026, as announced on November 13."
    d, mats = good_draft()
    _with(d, "11月13日に予告され、12月17日に提供が終了します。")
    r = checker(cfg, db).check(d, src, mats, [], set())
    assert not any("数値" in b for b in r.blockers), r.blockers
