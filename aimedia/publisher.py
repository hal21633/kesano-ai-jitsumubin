"""Agent 08: 自動配信担当。WordPress 公式 REST API（アプリケーションパスワード認証）で投稿する。

- 同じ記事の二重投稿を防ぐため、投稿前にスラッグで既存投稿を検索し、あれば更新する。
- 失敗時は回数制限つきで再試行。
- 公開モードが draft の間は、必ず非公開の下書きとして保存する。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Callable

import requests

from .config import Config
from .db import JST

RETRY_STATUS = {429, 500, 502, 503, 504}


class PublishError(RuntimeError):
    pass


class WordPress:
    def __init__(self, cfg: Config, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if not cfg.wp_configured:
            raise PublishError("WordPress の接続情報（WP_BASE_URL / WP_USERNAME / WP_APP_PASSWORD）が未設定です")
        base = cfg.env["WP_BASE_URL"].rstrip("/")
        if not base.startswith("https://"):
            raise PublishError("WP_BASE_URL は https:// で始まる必要があります（HTTPS必須）")
        self.cfg = cfg
        self.api = base + "/wp-json/wp/v2"
        self.session = session or requests.Session()
        self.session.auth = (cfg.env["WP_USERNAME"], cfg.env["WP_APP_PASSWORD"])
        self.session.headers["User-Agent"] = "KesanoAIJitsumubinPublisher/0.1"
        self.sleep = sleep
        self.max_retries = int(cfg.s("budget.max_retries", 3))

    def _req(self, method: str, path: str, **kw) -> requests.Response:
        last = ""
        for attempt in range(self.max_retries + 1):
            try:
                r = self.session.request(method, self.api + path, timeout=30, **kw)
            except requests.RequestException as e:
                last = type(e).__name__
            else:
                if r.status_code < 400:
                    return r
                last = f"HTTP {r.status_code}"
                if r.status_code not in RETRY_STATUS:
                    break
            if attempt < self.max_retries:
                self.sleep(min(30, 2 ** attempt * 3))
        raise PublishError(self.cfg.redact(f"WordPress API エラー {method} {path}: {last}"))

    def health(self) -> dict:
        r = self._req("GET", "/users/me", params={"context": "edit"})
        me = r.json()
        return {"user": me.get("slug"), "roles": me.get("roles", [])}

    def find_by_slug(self, slug: str) -> dict | None:
        r = self._req("GET", "/posts", params={"slug": slug, "status": "any", "context": "edit"})
        items = r.json()
        return items[0] if items else None

    def term_id(self, taxonomy: str, name: str) -> int:
        r = self._req("GET", f"/{taxonomy}", params={"search": name, "per_page": 20})
        for t in r.json():
            if t.get("name") == name:
                return int(t["id"])
        r = self._req("POST", f"/{taxonomy}", json={"name": name})
        return int(r.json()["id"])

    def upload_image(self, png: bytes, filename: str, alt: str) -> int:
        """画像をメディアライブラリに登録して ID を返す。"""
        r = self._req("POST", "/media", data=png, headers={
            "Content-Type": "image/png",
            "Content-Disposition": f'attachment; filename="{filename}"',
        })
        mid = int(r.json()["id"])
        self._req("POST", f"/media/{mid}", json={"alt_text": alt[:120]})
        return mid

    def set_featured(self, post_id: int, media_id: int) -> None:
        self._req("POST", f"/posts/{post_id}", json={"featured_media": media_id})

    def upsert_post(self, *, slug: str, title: str, html: str, excerpt: str, status: str,
                    category: str, tags: list[str], publish_at: datetime | None = None,
                    featured_media: int | None = None) -> dict:
        if status not in ("draft", "future", "publish"):
            raise PublishError(f"不正な status: {status}")
        payload = {
            "slug": slug, "title": title, "content": html, "excerpt": excerpt, "status": status,
            "categories": [self.term_id("categories", category)] if category else [],
            "tags": [self.term_id("tags", t) for t in tags[:5]],
        }
        if featured_media:
            payload["featured_media"] = featured_media
        if status == "future" and publish_at:
            payload["date"] = publish_at.strftime("%Y-%m-%dT%H:%M:%S")
        existing = self.find_by_slug(slug)
        if existing:
            if existing.get("status") == "publish" and status != "publish":
                payload["status"] = "publish"  # 公開済みを下書きに戻さない
            r = self._req("POST", f"/posts/{existing['id']}", json=payload)
        else:
            r = self._req("POST", "/posts", json=payload)
        data = r.json()
        return {"id": data["id"], "status": data.get("status"), "link": data.get("link")}

    def verify(self, post_id: int) -> dict:
        r = self._req("GET", f"/posts/{post_id}", params={"context": "edit"})
        d = r.json()
        return {"id": d["id"], "status": d.get("status"), "link": d.get("link")}


def next_publish_time(cfg: Config, now: datetime | None = None) -> datetime:
    now = now or datetime.now(JST)
    hour = int(cfg.s("publish.post_hour", 7))
    t = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if t <= now + timedelta(minutes=10):
        t += timedelta(days=1)
    return t
