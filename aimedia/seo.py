"""Agent 07: SEO担当。スラッグ・メタ情報・内部リンク・キーワード競合確認。"""
from __future__ import annotations

import hashlib
import re

from .db import DB, today
from .textutil import similarity


def make_slug(topic_id: int, title: str) -> str:
    h = hashlib.sha1(title.encode()).hexdigest()[:6]
    return f"{today().replace('-', '')}-{topic_id}-{h}"


def trim_meta(meta: str, limit: int = 120) -> str:
    meta = re.sub(r"\s+", " ", meta).strip()
    return meta if len(meta) <= limit else meta[: limit - 1] + "…"


def keyword_conflicts(db: DB, keyword: str, threshold: float = 0.6) -> list[str]:
    """同じキーワードを狙う既存記事（カニバリゼーション）を探す。"""
    rows = db.query("SELECT a.title, t.keyword FROM articles a JOIN topics t ON a.topic_id=t.id "
                    "WHERE a.status IN ('published','draft_posted')")
    return [r["title"] for r in rows if keyword and r["keyword"] and similarity(keyword, r["keyword"]) >= threshold]


def related_articles(db: DB, tags: list[str], category: str, exclude_id: int | None, limit: int = 3) -> list[dict]:
    rows = db.query("SELECT id,title,url,tags,category FROM articles WHERE status='published' AND url IS NOT NULL "
                    "ORDER BY id DESC LIMIT 200")
    scored = []
    for r in rows:
        if r["id"] == exclude_id:
            continue
        rt = set((r["tags"] or "").split(","))
        s = len(rt & set(tags)) * 2 + (1 if r["category"] == category else 0)
        if s:
            scored.append((s, r))
    scored.sort(key=lambda x: (-x[0], -x[1]["id"]))
    return [dict(r) for _, r in scored[:limit]]


def add_internal_links(body: str, related: list[dict]) -> str:
    if not related:
        return body
    block = "\n\n## 関連記事\n" + "\n".join(f"- [{r['title']}]({r['url']})" for r in related) + "\n"
    if "## 出典" in body:
        return body.replace("## 出典", block.strip() + "\n\n## 出典", 1)
    return body + block
