"""プロンプトの読み込みと資料ブロックの組み立て。"""
from __future__ import annotations

import json
import re
import sqlite3

from .config import Config
from .safety import wrap_untrusted


def load_prompt(cfg: Config, name: str, **kw) -> str:
    tpl = (cfg.root / "prompts" / f"{name}.md").read_text(encoding="utf-8")
    common = (cfg.root / "prompts" / "common_rules.md").read_text(encoding="utf-8")
    kw.setdefault("common_rules", common)
    kw.setdefault("media_name", cfg.s("media.name", ""))
    return tpl.format(**kw)


def materials_block(items: list[sqlite3.Row] | list[dict]) -> str:
    parts = []
    for it in items:
        head = (f"[ID:{it['id']}] {it['title']}\nURL: {it['url']}\n"
                f"公開日: {it['published_at'] or '不明'} / 取得日: {it['fetched_at']} / 信頼度: {it['trust']}")
        parts.append(head + "\n" + wrap_untrusted(f"item-{it['id']}", it["body_text"]))
    return "\n\n".join(parts)


def extract_json(text: str) -> dict:
    """LLM出力からJSONオブジェクトを取り出す（前後の余計な文章やコードフェンスを許容）。"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("JSONが見つかりません")
    return json.loads(text[start:end + 1])
