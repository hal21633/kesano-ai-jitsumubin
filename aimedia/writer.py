"""Agent 05: 記事執筆担当（Claude Opus）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import Config
from .llm import LLM
from .prompts import load_prompt

SYSTEM = ("あなたは日本語のビジネスメディアのプロ編集者兼ライターです。"
          "資料にある事実だけで、読者の実務に役立つ記事を書きます。指定の出力形式を厳守します。")


@dataclass
class Draft:
    title: str
    meta: str
    tags: list[str]
    body: str
    social: str
    raw: str = field(repr=False, default="")

    def as_text(self) -> str:
        return (f"TITLE: {self.title}\nMETA: {self.meta}\nTAGS: {', '.join(self.tags)}\n"
                f"---BODY---\n{self.body}\n---SOCIAL---\n{self.social}")


class ParseError(ValueError):
    pass


def parse_draft(raw: str) -> Draft:
    if "---BODY---" not in raw:
        raise ParseError("本文区切り(---BODY---)がありません")
    if "---SOCIAL---" not in raw:
        # 出力上限に達して途中で切れた（出典が欠けた記事を審査に回さない）
        raise ParseError("出力が途中で切れています（---SOCIAL--- がありません）")
    head, rest = raw.split("---BODY---", 1)
    body, _, social = rest.partition("---SOCIAL---")

    def field_(name: str) -> str:
        m = re.search(rf"^{name}:\s*(.+)$", head, re.MULTILINE)
        return m.group(1).strip() if m else ""

    title = field_("TITLE")
    if not title:
        raise ParseError("タイトルがありません")
    tags = [t.strip() for t in re.split(r"[,、]", field_("TAGS")) if t.strip()][:6]
    return Draft(title=title[:60], meta=field_("META")[:160], tags=tags,
                 body=body.strip(), social=social.strip()[:280], raw=raw)


class Writer:
    def __init__(self, cfg: Config, llm: LLM, max_tokens: int | None = None):
        self.cfg, self.llm = cfg, llm
        self.max_tokens = max_tokens  # ガイド記事は長いので上限を広げる（D32）

    def write(self, topic: dict, materials: str, article_id: int | None = None,
              prompt_name: str = "writer") -> Draft:
        prompt = load_prompt(
            self.cfg, prompt_name, title=topic["title"], angle=topic.get("angle", ""),
            keyword=topic.get("keyword", ""), tier=topic.get("tier", "free"),
            min_chars=self.cfg.s("quality.min_chars", 1800), max_chars=self.cfg.s("quality.max_chars", 7000),
            materials=materials)
        raw = self.llm.complete("writer", "writer", SYSTEM, prompt, max_tokens=self.max_tokens,
                                article_id=article_id)
        return parse_draft(raw)

    def revise(self, draft: Draft, issues: list[str], materials: str, article_id: int | None = None) -> Draft:
        prompt = load_prompt(self.cfg, "reviser", issues="\n".join(f"- {i}" for i in issues),
                             article=draft.as_text(), materials=materials)
        raw = self.llm.complete("reviser", "writer", SYSTEM, prompt, max_tokens=self.max_tokens,
                                article_id=article_id)
        return parse_draft(raw)
