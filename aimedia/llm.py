"""Claude API 呼び出し（費用記録・予算ゲート・再試行・モック）。

- 公式 Messages API を requests で直接呼ぶ（依存を減らし、テストしやすくするため）。
- APIキー未設定、または LLM_MODE=mock のときは一切課金APIを呼ばない。
"""
from __future__ import annotations

import json
import time
from typing import Callable

import requests

from .budget import Budget, BudgetExceeded
from .config import Config
from .db import DB, now_iso

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
RETRY_STATUS = {408, 429, 500, 502, 503, 504, 529}

MockFn = Callable[[str, str, str], str]


class LLMError(RuntimeError):
    pass


class RunCallLimit(RuntimeError):
    pass


class LLM:
    def __init__(self, cfg: Config, db: DB, budget: Budget, run_id: int | None = None,
                 mock_fn: MockFn | None = None, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self.db = db
        self.budget = budget
        self.run_id = run_id
        self.mock_fn = mock_fn
        self.session = session or requests.Session()
        self.sleep = sleep
        self.calls_this_run = 0
        self.max_calls = int(cfg.s("budget.max_api_calls_per_run", 12))
        self.max_retries = int(cfg.s("budget.max_retries", 3))

    @property
    def mock(self) -> bool:
        return self.cfg.llm_mode != "live"

    def complete(self, agent: str, tier: str, system: str, user: str,
                 max_tokens: int | None = None, article_id: int | None = None) -> str:
        if self.calls_this_run >= self.max_calls:
            raise RunCallLimit(f"1回の実行あたりのAPI呼び出し上限({self.max_calls})に到達")
        self.calls_this_run += 1

        model = self.cfg.s(f"models.{tier}.id")
        max_tokens = int(max_tokens or self.cfg.s(f"models.max_output_tokens.{tier}", 2000))
        est_in = self.budget.estimate_input_tokens(system + user)
        est_jpy = self.budget.usd_to_jpy(self.budget.cost_usd(tier, est_in, max_tokens))

        if self.mock:
            text = (self.mock_fn or _default_mock)(agent, system, user)
            in_t, out_t = est_in, len(text)
            self._record(agent, model, in_t, out_t, tier, article_id, ok=True, mock=True)
            return text

        self.budget.precheck(tier, est_jpy)  # 超過見込みなら BudgetExceeded
        headers = {
            "x-api-key": self.cfg.env["ANTHROPIC_API_KEY"],
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        last_err = ""
        for attempt in range(self.max_retries + 1):
            try:
                r = self.session.post(API_URL, headers=headers, data=json.dumps(body), timeout=300)
            except requests.RequestException as e:
                last_err = f"通信エラー: {type(e).__name__}"
            else:
                if r.status_code == 200:
                    data = r.json()
                    usage = data.get("usage", {})
                    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
                    self._record(agent, model, int(usage.get("input_tokens", 0)),
                                 int(usage.get("output_tokens", 0)), tier, article_id, ok=True)
                    return text
                last_err = f"HTTP {r.status_code}"
                if r.status_code not in RETRY_STATUS:
                    break
            if attempt < self.max_retries:
                self.sleep(min(60, 2 ** attempt * 5))
        self._record(agent, model, 0, 0, tier, article_id, ok=False)
        raise LLMError(self.cfg.redact(f"Claude API 呼び出し失敗 ({agent}): {last_err}"))

    def _record(self, agent: str, model: str, in_t: int, out_t: int, tier: str,
                article_id: int | None, ok: bool, mock: bool = False) -> None:
        usd = self.budget.cost_usd(tier, in_t, out_t)
        self.db.execute(
            "INSERT INTO api_calls(ts,run_id,agent,model,input_tokens,output_tokens,cost_usd,cost_jpy,article_id,ok,mock)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (now_iso(), self.run_id, agent, model, in_t, out_t, usd, self.budget.usd_to_jpy(usd),
             article_id, 1 if ok else 0, 1 if mock else 0),
        )


def _default_mock(agent: str, system: str, user: str) -> str:
    from .mock import mock_response
    return mock_response(agent, system, user)


__all__ = ["LLM", "LLMError", "RunCallLimit", "BudgetExceeded"]
