"""Agent 03: 情報収集担当。公式RSS/Atomから一次情報を集め、出典URL・取得日・公開日を保存する。

- 取得するのは設定済みの公式フィードのみ。
- robots.txt で禁止されたページ本文は取得しない。
- CAPTCHA・ログイン・アクセス制限の回避は行わない（失敗したらその情報源は使わない）。
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime
from urllib import robotparser
from urllib.parse import urlparse

import requests

from .config import Config
from .db import DB, now_iso
from .safety import sanitize_untrusted, detect_injection

UA = "KesanoAIJitsumubinBot/0.1 (+contact via site)"
MAX_BYTES = 2_000_000


def _text(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def _find(item: ET.Element, *names: str) -> ET.Element | None:
    for n in names:
        for child in item.iter():
            tag = child.tag.split("}")[-1]
            if tag == n:
                return child
    return None


def _parse_date(s: str) -> str | None:
    if not s:
        return None
    try:
        return parsedate_to_datetime(s).isoformat()
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).isoformat()
    except ValueError:
        return None


def parse_feed(xml_bytes: bytes) -> list[dict]:
    """RSS 2.0 / Atom を解析して [{title,url,published,summary}] を返す。"""
    root = ET.fromstring(xml_bytes)
    entries = []
    items = [e for e in root.iter() if e.tag.split("}")[-1] in ("item", "entry")]
    for it in items:
        title = _text(_find(it, "title"))
        link_el = _find(it, "link")
        url = ""
        if link_el is not None:
            url = link_el.get("href") or (link_el.text or "").strip()
        summary = _text(_find(it, "encoded")) or _text(_find(it, "content")) \
            or _text(_find(it, "description")) or _text(_find(it, "summary"))
        published = _parse_date(_text(_find(it, "pubDate", "published", "updated", "date")))
        # 分類（category）も資料に含める。M365ロードマップでは、提供先のクラウド
        # （一般企業向け Worldwide / 米国政府向け GCC 等）や開発段階がここにしか書かれていない
        cats = []
        for child in it:
            if child.tag.split("}")[-1] == "category":
                c = (child.text or child.get("term") or "").strip()
                if c and c not in cats:
                    cats.append(c)
        if cats:
            summary = f"{summary}\n[分類] {'; '.join(cats)}"
        if title and url.startswith(("http://", "https://")):
            entries.append({"title": title, "url": url, "published": published, "summary": summary})
    return entries


class Collector:
    def __init__(self, cfg: Config, db: DB, session: requests.Session | None = None):
        self.cfg = cfg
        self.db = db
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = UA
        self._robots: dict[str, robotparser.RobotFileParser] = {}

    def _get(self, url: str, max_bytes: int = MAX_BYTES) -> bytes:
        r = self.session.get(url, timeout=30, stream=True)
        r.raise_for_status()
        data = r.raw.read(max_bytes + 1, decode_content=True) if hasattr(r, "raw") and r.raw else r.content
        if len(data) > max_bytes:
            raise ValueError("レスポンスが大きすぎます")
        return data

    def allowed_by_robots(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = robotparser.RobotFileParser()
            try:
                txt = self._get(base + "/robots.txt").decode("utf-8", "ignore")
                rp.parse(txt.splitlines())
            except Exception:
                rp.parse([])  # robots.txt が取れない場合はフィード本文のみ使う
            self._robots[base] = rp
        return self._robots[base].can_fetch(UA, url)

    PAGE_MARK = "\n[公式ページ本文の抜粋]\n"

    def enrich(self, item: dict, max_chars: int = 6000) -> dict:
        """採用候補の資料について、公式ページの本文を取得して材料を厚くする。
        robots.txt で許可されたページだけ。失敗しても要約のまま続ける。"""
        if self.PAGE_MARK in item["body_text"]:
            return item
        url = item["url"]
        try:
            if not self.allowed_by_robots(url):
                self.db.event("info", "enrich", f"robots.txt により本文取得をしません: {url}")
                return item
            html_text = self._get(url).decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            self.db.event("info", "enrich", f"本文取得に失敗（要約のみで続行）: {url} {type(e).__name__}")
            return item
        m = re.search(r"<(main|article)[^>]*>(.*?)</\1>", html_text, re.IGNORECASE | re.DOTALL)
        page = sanitize_untrusted(m.group(2) if m else html_text, max_chars)
        if detect_injection(page):
            self.db.event("warn", "injection", f"公式ページ本文に指示文らしき表現。本文は使いません: {url}")
            return item
        if len(page) < 200:
            return item
        body = item["body_text"] + self.PAGE_MARK + page
        self.db.execute("UPDATE source_items SET body_text=? WHERE id=?", (body, item["id"]))
        return {**item, "body_text": body}

    def active_sources(self) -> list[dict]:
        verified = set((self.db.kv_get("verified_sources") or "").split(","))
        return [s for s in self.cfg.sources if s.get("verified") or s["id"] in verified]

    def unverified_sources(self) -> list[dict]:
        active = {s["id"] for s in self.active_sources()}
        return [s for s in self.cfg.sources if s["id"] not in active]

    def check_sources(self, only_new: bool = False) -> dict[str, str]:
        """各フィードを取得できるか検証し、成功したものだけ有効化する。
        only_new=True のときは、まだ確認していない情報源だけを確認して追加する。"""
        result, ok_ids = {}, []
        targets = self.unverified_sources() if only_new else self.cfg.sources
        if only_new:
            ok_ids = [s["id"] for s in self.active_sources()]
        for s in targets:
            try:
                entries = parse_feed(self._get(s["url"], int(s.get("max_bytes", MAX_BYTES))))
                result[s["id"]] = f"OK ({len(entries)}件)"
                if entries:
                    ok_ids.append(s["id"])
            except Exception as e:  # noqa: BLE001
                result[s["id"]] = f"NG: {type(e).__name__}"
        self.db.kv_set("verified_sources", ",".join(ok_ids))
        return result

    def collect(self) -> dict[str, int]:
        stats = {"new": 0, "dup": 0, "error": 0, "suspicious": 0}
        for s in self.active_sources():
            try:
                entries = parse_feed(self._get(s["url"], int(s.get("max_bytes", MAX_BYTES))))
            except Exception as e:  # noqa: BLE001
                stats["error"] += 1
                self.db.event("warn", "collect", f"{s['id']} 取得失敗: {type(e).__name__}")
                continue
            for e in entries[:30]:
                body = sanitize_untrusted(f"{e['title']}\n{e['summary']}")
                h = hashlib.sha256(body.encode()).hexdigest()
                suspicious = bool(detect_injection(body))
                trust = 9 if suspicious else int(s.get("trust", 3))  # 9 = 企画・根拠に使わない
                try:
                    self.db.execute(
                        "INSERT INTO source_items(source_id,url,title,published_at,fetched_at,content_hash,body_text,trust)"
                        " VALUES(?,?,?,?,?,?,?,?)",
                        (s["id"], e["url"], sanitize_untrusted(e["title"], 300), e["published"],
                         now_iso(), h, body, trust),
                    )
                    stats["new"] += 1
                    if suspicious:  # 記録だけ残し、記事の根拠には使わない
                        stats["suspicious"] += 1
                        self.db.event("warn", "injection", f"指示文らしき表現を検出: {e['url']}")
                except sqlite3.IntegrityError:  # UNIQUE 制約 = 既に取得済み
                    stats["dup"] += 1
        return stats
