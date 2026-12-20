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


def materials_block(items: list[sqlite3.Row] | list[dict], max_body: int | None = None) -> str:
    """資料ブロック。max_body を指定すると本文をその文字数で切る（企画用の要約版）。"""
    parts = []
    for it in items:
        head = (f"[ID:{it['id']}] {it['title']}\nURL: {it['url']}\n"
                f"公開日: {it['published_at'] or '不明'} / 取得日: {it['fetched_at']} / 信頼度: {it['trust']}")
        body = it["body_text"]
        if max_body and len(body) > max_body:
            body = body[:max_body] + "…"
        parts.append(head + "\n" + wrap_untrusted(f"item-{it['id']}", body))
    return "\n\n".join(parts)


def salvage_candidates(text: str) -> list[dict]:
    """出力が途中で切れた場合でも、完全な形で残っている候補オブジェクトだけを取り出す。"""
    out, depth, start, in_str, esc = [], 0, None, False, False
    body = text[text.find("[") + 1:] if "[" in text else text
    for i, ch in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    obj = json.loads(body[start:i + 1])
                    if isinstance(obj, dict) and "title" in obj:
                        out.append(obj)
                except json.JSONDecodeError:
                    pass
                start = None
    return out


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
