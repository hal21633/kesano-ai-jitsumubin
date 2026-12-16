import pytest

from aimedia.budget import Budget, BudgetExceeded
from aimedia.db import now_iso
from aimedia.llm import LLM, LLMError, RunCallLimit
from tests.conftest import FakeResp


def _spend(db, jpy):
    db.execute("INSERT INTO api_calls(ts,agent,model,cost_usd,cost_jpy,ok,mock) VALUES(?,?,?,?,?,1,0)",
               (now_iso(), "t", "m", 0, jpy))


def test_conversion_is_conservative(cfg, db):
    b = Budget(cfg, db)
    assert b.usd_to_jpy(1) == pytest.approx(165 * 1.1)
    assert b.cost_usd("writer", 1_000_000, 1_000_000) == pytest.approx(24.0)


def test_thresholds(cfg, db):
    b = Budget(cfg, db)
    b.daily_cap = 10_000
    assert b.level() == "ok"
    _spend(db, 3300)  # API枠4000円の82.5%
    assert b.level() == "warning"
    b.precheck("writer", 10)  # まだ通る
    _spend(db, 300)   # 90%
    assert b.level() == "restricted"
    with pytest.raises(BudgetExceeded):
        b.precheck("writer", 1)  # 有料モデルは止まる
    b.precheck("light", 1)       # 低コストモデルは可
    with pytest.raises(BudgetExceeded):
        b.precheck("light", 300)  # 95%を超える見込みは停止


def test_fixed_costs_count_toward_total(cfg, db):
    b = Budget(cfg, db)
    b.add_fixed_cost("server", 9000)
    assert b.status().total_ratio == pytest.approx(0.9)
    with pytest.raises(BudgetExceeded):
        b.precheck("light", 600)  # 総額 9600 > 9500


def test_daily_cap(cfg, db):
    b = Budget(cfg, db)
    _spend(db, 240)
    with pytest.raises(BudgetExceeded):
        b.precheck("light", 20)


class ApiSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def post(self, *a, **kw):
        self.calls += 1
        return self.responses.pop(0)


def _ok(text="こんにちは"):
    return FakeResp(200, {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 1000, "output_tokens": 500}})


def live_llm(cfg, db, responses):
    cfg.env["LLM_MODE"] = "live"
    cfg.env["ANTHROPIC_API_KEY"] = "sk-test-secret-123456"
    s = ApiSession(responses)
    return LLM(cfg, db, Budget(cfg, db), session=s, sleep=lambda _: None), s


def test_mock_mode_when_no_key(cfg, db):
    cfg.env["LLM_MODE"] = "live"
    assert cfg.llm_mode == "mock"  # キーが無ければ課金APIは呼ばない
    llm = LLM(cfg, db, Budget(cfg, db))
    llm.complete("strategist", "light", "s", "u")
    assert db.scalar("SELECT COUNT(*) FROM api_calls WHERE mock=1") == 1
    assert Budget(cfg, db).status().api_jpy == 0


def test_live_records_tokens_and_cost(cfg, db):
    llm, s = live_llm(cfg, db, [_ok()])
    assert llm.complete("writer", "writer", "sys", "user", article_id=7) == "こんにちは"
    row = db.one("SELECT * FROM api_calls")
    assert row["input_tokens"] == 1000 and row["output_tokens"] == 500 and row["article_id"] == 7
    assert row["cost_usd"] == pytest.approx(1000 / 1e6 * 4 + 500 / 1e6 * 20)


def test_retry_then_success_and_limit(cfg, db):
    llm, s = live_llm(cfg, db, [FakeResp(529), FakeResp(429), _ok()])
    assert llm.complete("planner", "light", "s", "u") == "こんにちは"
    assert s.calls == 3


def test_non_retryable_error_and_redaction(cfg, db):
    llm, s = live_llm(cfg, db, [FakeResp(400)])
    with pytest.raises(LLMError) as e:
        llm.complete("planner", "light", "s", "u")
    assert s.calls == 1 and "sk-test" not in str(e.value)


def test_retry_cap(cfg, db):
    llm, s = live_llm(cfg, db, [FakeResp(500)] * 10)
    with pytest.raises(LLMError):
        llm.complete("planner", "light", "s", "u")
    assert s.calls == 4  # 初回 + 再試行3回


def test_budget_blocks_before_calling(cfg, db):
    llm, s = live_llm(cfg, db, [_ok()])
    _spend(db, 3700)
    with pytest.raises(BudgetExceeded):
        llm.complete("writer", "writer", "s", "u")
    assert s.calls == 0  # 呼ぶ前に止まる


def test_call_limit_per_run(cfg, db):
    llm = LLM(cfg, db, Budget(cfg, db))
    llm.max_calls = 2
    llm.complete("strategist", "light", "s", "u")
    llm.complete("strategist", "light", "s", "u")
    with pytest.raises(RunCallLimit):
        llm.complete("strategist", "light", "s", "u")
