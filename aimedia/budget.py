"""予算管理: 費用の換算・集計・事前停止。

考え方:
- APIを呼ぶ「前」に最大コスト（max_tokens を全部使った場合）を見積もり、
  上限を超えるなら呼ばない（事後に気づいても遅いため）。
- 為替は設定値（実勢より円安）で、消費税も上乗せして安全側に計算する。
- 固定費（サーバー・ドメイン等）は fixed_costs に登録し、月の総額に含める。
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import Config
from .db import DB, this_month, today


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class BudgetStatus:
    month: str
    limit_jpy: float
    fixed_jpy: float
    api_jpy: float
    api_cap_jpy: float
    today_api_jpy: float
    daily_cap_jpy: float

    @property
    def total_jpy(self) -> float:
        return self.fixed_jpy + self.api_jpy

    @property
    def total_ratio(self) -> float:
        return self.total_jpy / self.limit_jpy if self.limit_jpy else 1.0

    @property
    def api_ratio(self) -> float:
        return self.api_jpy / self.api_cap_jpy if self.api_cap_jpy else 1.0

    @property
    def ratio(self) -> float:
        """判定に使う消化率（総額と API 枠の厳しい方）。"""
        return max(self.total_ratio, self.api_ratio)

    @property
    def remaining_jpy(self) -> float:
        return max(0.0, self.limit_jpy - self.total_jpy)


class Budget:
    def __init__(self, cfg: Config, db: DB):
        self.cfg = cfg
        self.db = db
        b = cfg.s("budget", {})
        self.limit = float(b.get("monthly_limit_jpy", 10000))
        self.fx = float(b.get("fx_jpy_per_usd", 165))
        self.tax = float(b.get("tax_rate", 0.10))
        self.api_cap = float(b.get("api_cap_jpy", 4000))
        self.warn = float(b.get("warn_ratio", 0.8))
        self.restrict = float(b.get("restrict_ratio", 0.9))
        self.hard = float(b.get("hard_stop_ratio", 0.95))
        self.daily_cap = float(b.get("daily_cap_jpy", 250))

    # ---- 換算 ----
    def usd_to_jpy(self, usd: float) -> float:
        return usd * self.fx * (1.0 + self.tax)

    def price(self, tier: str) -> tuple[float, float]:
        m = self.cfg.s(f"models.{tier}", {})
        return float(m.get("input_usd_per_mtok", 0)), float(m.get("output_usd_per_mtok", 0))

    def cost_usd(self, tier: str, in_tok: int, out_tok: int) -> float:
        pi, po = self.price(tier)
        return in_tok / 1e6 * pi + out_tok / 1e6 * po

    @staticmethod
    def estimate_input_tokens(text: str) -> int:
        # 日本語は1文字≒1トークン前後。安全側に「1文字=1トークン」で見積もる。
        return max(1, len(text))

    # ---- 集計 ----
    def status(self, month: str | None = None) -> BudgetStatus:
        month = month or this_month()
        fixed = float(self.db.scalar("SELECT SUM(amount_jpy) FROM fixed_costs WHERE month=?", (month,)))
        api = float(self.db.scalar(
            "SELECT SUM(cost_jpy) FROM api_calls WHERE substr(ts,1,7)=? AND mock=0", (month,)))
        today_api = float(self.db.scalar(
            "SELECT SUM(cost_jpy) FROM api_calls WHERE substr(ts,1,10)=? AND mock=0", (today(),)))
        return BudgetStatus(month, self.limit, fixed, api, self.api_cap, today_api, self.daily_cap)

    def add_fixed_cost(self, label: str, amount_jpy: int, month: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO fixed_costs(month,label,amount_jpy) VALUES(?,?,?) "
            "ON CONFLICT(month,label) DO UPDATE SET amount_jpy=excluded.amount_jpy",
            (month or this_month(), label, int(amount_jpy)),
        )

    # ---- 事前チェック ----
    def precheck(self, tier: str, est_jpy: float) -> None:
        """呼び出し前に必ず実行。超過の恐れがあれば BudgetExceeded を投げる。"""
        st = self.status()
        if st.total_jpy + est_jpy > self.limit * self.hard:
            raise BudgetExceeded(f"月間総予算の{int(self.hard*100)}%に達するため停止（見込み {st.total_jpy+est_jpy:.0f}円）")
        if st.api_jpy + est_jpy > self.api_cap * self.hard:
            raise BudgetExceeded(f"API予算枠の{int(self.hard*100)}%に達するため停止（見込み {st.api_jpy+est_jpy:.0f}円）")
        if st.ratio >= self.restrict and tier in ("writer", "reviewer"):
            raise BudgetExceeded(f"予算消化率{st.ratio:.0%}（{int(self.restrict*100)}%以上）のため有料モデルを制限中")
        if st.today_api_jpy + est_jpy > self.daily_cap:
            raise BudgetExceeded(f"本日のAPI上限 {self.daily_cap:.0f}円 に達するため停止")

    def level(self) -> str:
        r = self.status().ratio
        if r >= self.hard:
            return "stopped"
        if r >= self.restrict:
            return "restricted"
        if r >= self.warn:
            return "warning"
        return "ok"
