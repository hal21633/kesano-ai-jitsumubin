"""「導入を考えている人向け」ガイド記事（ステップ3・D31）。

ニュースの新着とは別に、検索で長く読まれる解説記事を週1本つくる。
- 企画は config/evergreen.yaml に書かれたものだけ（AIに企画を作らせない）。
- 材料は企画ごとの公式ページ。robots.txt で許可されたページだけ取得する。
- 書いた記事の審査・公開は、ニュース記事と同じ品質チェックを通る。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

import yaml

from .config import Config
from .db import DB, JST, now_iso, today
from .safety import detect_injection, sanitize_untrusted

PAGE_MAX_CHARS = 9000
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def load_topics(cfg: Config) -> list[dict]:
    path = cfg.root / "config" / "evergreen.yaml"
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = []
    for t in data.get("topics") or []:
        if t.get("id") and t.get("title") and t.get("urls"):
            out.append(t)
    return out


def is_guide_day(cfg: Config, now: datetime | None = None) -> bool:
    if not cfg.s("evergreen.enabled", True):
        return False
    now = now or datetime.now(JST)
    return now.weekday() == int(cfg.s("evergreen.weekday", 6))


def _title_from_html(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:120] if m else ""


class GuidePlanner:
    def __init__(self, cfg: Config, db: DB, collector):
        self.cfg, self.db, self.collector = cfg, db, collector
        self.last_reason = ""

    def done_ids(self) -> set[str]:
        rows = self.db.query("SELECT idempotency_key FROM articles WHERE idempotency_key LIKE 'guide-%' "
                             "AND status NOT IN ('rejected','failed')")
        return {r["idempotency_key"][len("guide-"):] for r in rows}

    def tried_today(self) -> set[str]:
        raw = self.db.kv_get(f"guide_skip:{today()}", "") or ""
        return {x for x in raw.split(",") if x}

    def next_topic(self) -> dict | None:
        done, skip = self.done_ids(), self.tried_today()
        for t in load_topics(self.cfg):
            if t["id"] not in done and t["id"] not in skip:
                return t
        return None

    def fetch_page(self, url: str) -> dict | None:
        """公式ページを取得して source_items に保存（同じURLは中身を新しくする）。"""
        try:
            if not self.collector.allowed_by_robots(url):
                self.db.event("info", "guide", f"robots.txt により取得しません: {url}")
                return None
            html = self.collector._get(url).decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            self.db.event("info", "guide", f"公式ページの取得に失敗: {url} {type(e).__name__}")
            return None
        m = re.search(r"<(main|article)[^>]*>(.*?)</\1>", html, re.IGNORECASE | re.DOTALL)
        body = sanitize_untrusted(m.group(2) if m else html, PAGE_MAX_CHARS)
        # 画面例のメールアドレス（you@your-company.com など）を記事に写さないよう材料から外す
        body = EMAIL_RE.sub("（メールアドレス）", body)
        if detect_injection(body):
            self.db.event("warn", "injection", f"公式ページに指示文らしき表現。使いません: {url}")
            return None
        if len(body) < 200:
            self.db.event("info", "guide", f"公式ページの本文が短すぎます: {url}")
            return None
        title = _title_from_html(html) or url
        h = hashlib.sha256((url + "\n" + body).encode("utf-8")).hexdigest()
        row = self.db.one("SELECT id FROM source_items WHERE url=?", (url,))
        if row:
            self.db.execute("UPDATE source_items SET title=?, body_text=?, content_hash=?, fetched_at=?, trust=1 "
                            "WHERE id=?", (title, body, h, now_iso(), row["id"]))
            item_id = row["id"]
        else:
            item_id = self.db.execute(
                "INSERT INTO source_items(source_id,url,title,published_at,fetched_at,content_hash,body_text,trust,used)"
                " VALUES('guide',?,?,NULL,?,?,?,1,0)", (url, title, now_iso(), h, body)).lastrowid
        return dict(self.db.one("SELECT * FROM source_items WHERE id=?", (item_id,)))

    def plan(self) -> tuple[dict, list[dict]] | None:
        """次のガイド企画と材料を返す。材料が足りなければ見送り（その日は同じ企画を再挑戦しない）。"""
        t = self.next_topic()
        if not t:
            self.last_reason = "ガイド記事の企画がすべて書き終わっています（config/evergreen.yaml に追加できます）"
            return None
        items = [it for it in (self.fetch_page(u) for u in t["urls"]) if it]
        size = sum(len(i["body_text"]) for i in items)
        need = int(self.cfg.s("evergreen.min_material_chars", 1500))
        if size < need:
            skip = self.tried_today() | {t["id"]}
            self.db.kv_set(f"guide_skip:{today()}", ",".join(sorted(skip)))
            self.last_reason = f"ガイド「{t['title'][:24]}」は公式ページの材料が足りません（{size}字）"
            return None
        topic_id = self.db.execute(
            "INSERT INTO topics(created_at,title,angle,keyword,category,tier,score,item_ids,status)"
            " VALUES(?,?,?,?,?,'free',0,?,'selected')",
            (now_iso(), t["title"], t.get("angle", ""), t.get("keyword", ""),
             t.get("category") or self.cfg.s("publish.default_category"),
             json.dumps([i["id"] for i in items]))).lastrowid
        topic = {"topic_id": topic_id, "title": t["title"], "angle": t.get("angle", ""),
                 "keyword": t.get("keyword", ""), "category": t.get("category"), "tier": "free",
                 "guide_id": t["id"], "item_ids": [i["id"] for i in items]}
        return topic, items
