"""Agent 02/04: 市場調査・記事企画。候補を作り、ルールで採点して1本選ぶ。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from .config import Config
from .db import DB, JST, now_iso
from .llm import LLM
from .prompts import extract_json, load_prompt, materials_block, salvage_candidates
from .safety import sanitize_untrusted
from .textutil import similarity


class Planner:
    def __init__(self, cfg: Config, db: DB, llm: LLM):
        self.cfg, self.db, self.llm = cfg, db, llm
        self.last_reason = ""  # 企画しなかった理由（画面・ログに表示する）
        self.candidates: list[dict] = []  # 点数の高い順の候補（先頭が採用候補）

    def _skip(self, level: str, reason: str) -> None:
        self.last_reason = reason
        self.db.event(level, "plan", reason)

    def fresh_items(self, limit: int = 25):
        days = int(self.cfg.s("planning.lookback_days", 7))
        since = (datetime.now(JST) - timedelta(days=days)).isoformat()
        rows = self.db.query(
            # 発表日（無ければ取得日）が lookback_days 以内のものだけ。古い記事を新着扱いしない
            "SELECT * FROM source_items WHERE used=0 AND trust<=2 AND COALESCE(published_at, fetched_at)>=? "
            "ORDER BY COALESCE(published_at, fetched_at) DESC LIMIT 300", (since,))
        # 発表数の多い情報源（AWSなど）だけで候補が埋まらないよう、情報源ごとに上限を設ける
        per_src = int(self.cfg.s("planning.max_items_per_source", 6))
        count: dict[str, int] = {}
        out = []
        for r in rows:
            if count.get(r["source_id"], 0) >= per_src:
                continue
            count[r["source_id"]] = count.get(r["source_id"], 0) + 1
            out.append(r)
            if len(out) >= limit:
                break
        return out

    def past_titles(self, limit: int = 60) -> list[str]:
        return [r["title"] for r in self.db.query(
            "SELECT title FROM articles ORDER BY id DESC LIMIT ?", (limit,))]

    def category_weights(self) -> dict[str, float]:
        raw = self.db.kv_get("category_weights")
        return json.loads(raw) if raw else {}

    def source_weight(self, source_ids: list[str]) -> float:
        """sources.yaml の weight（読者との関係の深さ）。複数あれば最も高いもの。"""
        w = {s["id"]: float(s.get("weight", 1.0)) for s in self.cfg.sources}
        return max((w.get(i, 1.0) for i in source_ids), default=1.0)

    def score(self, c: dict, past: list[str], source_ids: list[str] | None = None) -> float:
        def num(k):
            try:
                return max(1.0, min(5.0, float(c.get(k, 1))))
            except (TypeError, ValueError):
                return 1.0
        base = (num("reader_value") * 0.4 + num("evidence_strength") * 0.4 + num("monetization_fit") * 0.2) * 20
        dup = max((similarity(c.get("title", ""), t) for t in past), default=0.0)
        weight = self.category_weights().get(c.get("category", ""), 1.0)
        return round(base * weight * self.source_weight(source_ids or []) * (1 - dup), 2)

    def plan(self) -> dict | None:
        items = self.fresh_items()
        if not items:
            self._skip("warn", "未使用の新しい一次情報が0件のため企画しません（情報源の取得状況を確認）")
            return None
        past = self.past_titles()
        prompt = load_prompt(
            self.cfg, "planner",
            n=int(self.cfg.s("planning.candidates_per_day", 5)),
            categories=" / ".join(self.cfg.s("planning.categories", [])),
            past_titles="\n".join(f"- {t}" for t in past) or "（なし）",
            materials=materials_block(items, max_body=int(self.cfg.s("planning.material_chars", 500))),
        )
        raw = self.llm.complete("planner", "light", "あなたは慎重な編集者です。JSONのみ出力します。", prompt,
                                max_tokens=int(self.cfg.s("planning.max_output_tokens", 4000)))
        try:
            cands = extract_json(raw).get("candidates", [])
        except (ValueError, json.JSONDecodeError, AttributeError):
            cands = salvage_candidates(raw)  # 途中で切れた出力から、完全な候補だけ救出する
            if not cands:
                head = sanitize_untrusted(raw, 200).replace("\n", " ")
                self._skip("warn", f"企画担当AIの出力（JSON）を解析できませんでした。出力の冒頭: {head}")
                return None
            self.db.event("info", "plan", f"企画の出力が途中で切れていたため、完全な候補{len(cands)}件だけを使います")

        trust = {it["id"]: it["trust"] for it in items}
        src_of = {it["id"]: it["source_id"] for it in items}
        min_src = int(self.cfg.s("quality.min_sources", 2))
        allow_paid = float(self.cfg.s("planning.paid_ratio_target", 0)) > 0
        scored = []
        for c in cands:
            ids = list(dict.fromkeys(int(i) for i in c.get("item_ids", []) if str(i).isdigit() and int(i) in trust))
            # 根拠の条件: 公式の一次情報（trust=1）が1件以上、または資料が min_sources 件以上
            if not ids or (len(ids) < min_src and not any(trust[i] == 1 for i in ids)):
                continue
            c["item_ids"] = ids
            if c.get("tier") != "paid" or not allow_paid:
                c["tier"] = "free"
            c["score"] = self.score(c, past, [src_of[i] for i in ids])
            cur = self.db.execute(
                "INSERT INTO topics(created_at,title,angle,keyword,category,tier,score,item_ids) VALUES(?,?,?,?,?,?,?,?)",
                (now_iso(), c.get("title", "")[:80], c.get("angle", ""), c.get("keyword", ""),
                 c.get("category", ""), c["tier"], c["score"], json.dumps(ids)))
            c["topic_id"] = cur.lastrowid
            scored.append(c)
        if not scored:
            why = "企画AIが該当なしと判断" if not cands else "いずれも根拠資料の条件を満たさない"
            self._skip("warn", f"記事候補{len(cands)}件（{why}）。資料{len(items)}件")
            return None
        self.candidates = sorted(scored, key=lambda x: x["score"], reverse=True)
        best = self.candidates[0]
        self.db.execute("UPDATE topics SET status='selected' WHERE id=?", (best["topic_id"],))
        return best
