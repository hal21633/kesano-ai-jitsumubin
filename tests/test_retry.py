"""不合格時の自動やり直し（D35）のテスト。"""
import aimedia.mock as m
from aimedia.quality import remove_unsupported_sentences
from tests.test_publish_pipeline import make_pipeline


def test_remove_unsupported_sentences_keeps_sources_and_tables():
    body = ("## 何が変わるか\n表の列を選んでコピーできます。これまでは表全体をコピーして不要な列を消す手順をとる場面がありました。\n"
            "- ロードマップのページには説明がありません。提供は2月予定です。\n"
            "| 項目 | 内容 |\n|---|---|\n| 表全体をコピーして不要な列を消す手順 | 例 |\n"
            "## 出典\n- https://example.com/a これまでは表全体をコピーして不要な列を消す手順をとる場面")
    claims = ["「これまでは表全体をコピーして不要な列を消す手順をとる場面があった」は資料に根拠がない",
              "「ロードマップのページには説明がありません」は断定できない"]
    new, n = remove_unsupported_sentences(body, claims)
    assert n == 2
    assert "表の列を選んでコピーできます。" in new and "場面がありました" not in new
    assert "- 提供は2月予定です。" in new
    assert "| 表全体をコピーして不要な列を消す手順 | 例 |" in new   # 表は触らない
    assert new.endswith("手順をとる場面")                         # 出典は触らない


def test_rejected_article_is_rewritten_with_next_candidate(cfg, db, feeds, monkeypatch):
    cfg.settings["budget"]["max_api_calls_per_run"] = 20
    orig, n = m.mock_response, {"writer": 0}
    def resp(a, s, u):
        out = orig(a, s, u)
        if a == "writer":
            n["writer"] += 1
        if a in ("writer", "reviser") and n["writer"] == 1:   # 1本目だけ根拠のない数字を入れる
            out = out.replace("## 出典", "導入社数は5,000社。\n## 出典")
        return out
    monkeypatch.setattr(m, "mock_response", resp)
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "ok", res.message
    assert "差し替え" in res.message
    assert db.scalar("SELECT COUNT(*) FROM articles WHERE status='rejected'") == 1
    assert n["writer"] == 2


def test_no_retry_when_call_limit_is_low(cfg, db, feeds, monkeypatch):
    cfg.settings["budget"]["max_api_calls_per_run"] = 12
    orig = m.mock_response
    monkeypatch.setattr(m, "mock_response", lambda a, s, u: orig(a, s, u).replace(
        "## 出典", "導入社数は5,000社。\n## 出典") if a in ("writer", "reviser") else orig(a, s, u))
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "skipped" and "5000社" in res.message   # 失敗扱いにせず、不合格理由を返す


def test_unsupported_sentence_removed_then_passes(cfg, db, feeds, monkeypatch):
    import json
    orig = m.mock_response
    def resp(a, s, u):
        if a in ("writer", "reviser"):
            return orig(a, s, u).replace("## 出典", "これまでは別の手順で作業する場面がありました。\n\n## 出典")
        if a == "reviewer" and "これまでは別の手順" in u:
            d = json.loads(orig(a, s, u))
            d["unsupported_claims"] = ["「これまでは別の手順で作業する場面があった」は資料に根拠がない"]
            return json.dumps(d, ensure_ascii=False)
        return orig(a, s, u)
    monkeypatch.setattr(m, "mock_response", resp)
    res = make_pipeline(cfg, db, feeds).daily()
    assert res.status == "ok", (res.message, [dict(r) for r in db.query("SELECT kind,message FROM events")])
    body = db.scalar("SELECT body_md FROM articles WHERE id=?", (res.article_id,))
    assert "これまでは別の手順" not in body


def test_us_government_only_items_are_skipped():
    from aimedia.pipeline import us_gov_only
    assert us_gov_only({"body_text": "要約\n[分類] GCC; GCC High; Microsoft Copilot Studio; In development"})
    assert not us_gov_only({"body_text": "要約\n[分類] Worldwide (Standard Multi-Tenant); GCC; Teams"})
    assert not us_gov_only({"body_text": "分類のない記事"})
