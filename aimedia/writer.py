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


def _sources_complete(body: str) -> bool:
    """紹介文（---SOCIAL---）だけが欠けた場合: 出典の欄がURLで終わっていれば本文は完成している（D37）。"""
    m = re.search(r"^##+\s*出典\s*$(.*)", body, re.MULTILINE | re.DOTALL)
    if not m:
        return False
    lines = [x.strip() for x in m.group(1).strip().splitlines() if x.strip()]
    return bool(lines) and all("http" in x for x in lines) and re.search(r"https?://\S+$", lines[-1]) is not None


def parse_draft(raw: str) -> Draft:
    if "---BODY---" not in raw:
        raise ParseError("本文区切り(---BODY---)がありません")
    head, rest = raw.split("---BODY---", 1)
    body, _, social = rest.partition("---SOCIAL---")
    if "---SOCIAL---" not in raw and not _sources_complete(body):
        # 出力上限に達して途中で切れた（出典が欠けた記事を審査に回さない）
        raise ParseError("出力が途中で切れています（出典の欄まで書かれていません）")

    def field_(name: str) -> str:
        m = re.search(rf"^{name}:\s*(.+)$", head, re.MULTILINE)
        return m.group(1).strip() if m else ""

    title = field_("TITLE")
    if not title:
        raise ParseError("タイトルがありません")
    tags = [t.strip() for t in re.split(r"[,、]", field_("TAGS")) if t.strip()][:6]
    meta = field_("META")[:160]
    return Draft(title=title[:60], meta=meta, tags=tags,
                 body=body.strip(), social=(social.strip() or meta)[:280], raw=raw)


class Writer:
    def __init__(self, cfg: Config, llm: LLM, max_tokens: int | None = None):
        self.cfg, self.llm = cfg, llm
        self.max_tokens = max_tokens  # ガイド記事は長いので上限を広げる（D32）

    def target_max_chars(self) -> int:
        """指示する最大文字数を、出力上限（トークン）で書き切れる長さに抑える（D37）。
        日本語の記事は表や見出し記号を含めて1字あたり約1.5トークン使うため、上限の6割を目安にする。"""
        limit = int(self.max_tokens or self.cfg.s("models.max_output_tokens.writer", 6000))
        cfg_max = int(self.cfg.s("quality.max_chars", 7000))
        return max(int(self.cfg.s("quality.min_chars", 1800)) + 600, min(cfg_max, int(limit * 0.6)))

    def write(self, topic: dict, materials: str, article_id: int | None = None,
              prompt_name: str = "writer") -> Draft:
        prompt = load_prompt(
            self.cfg, prompt_name, title=topic["title"], angle=topic.get("angle", ""),
            keyword=topic.get("keyword", ""), tier=topic.get("tier", "free"),
            min_chars=self.cfg.s("quality.min_chars", 1800), max_chars=self.target_max_chars(),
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
