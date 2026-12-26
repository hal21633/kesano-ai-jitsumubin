import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aimedia.config import load_config  # noqa: E402
from aimedia.db import DB  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


class FakeResp:
    def __init__(self, status=200, data=None, content=b""):
        self.status_code = status
        self._data = data
        self.content = content
        self.raw = None

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FeedSession:
    """URL→フィクスチャのXMLを返す偽セッション。"""
    def __init__(self, mapping):
        self.mapping = mapping
        self.headers = {}

    def get(self, url, **kw):
        if url in self.mapping:
            return FakeResp(200, content=self.mapping[url])
        return FakeResp(404)


@pytest.fixture
def root(tmp_path):
    for d in ("config", "prompts"):
        shutil.copytree(ROOT / d, tmp_path / d)
    (tmp_path / "data").mkdir()
    return tmp_path


@pytest.fixture
def cfg(root, monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "WP_BASE_URL", "WP_USERNAME", "WP_APP_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("AUTOMATION_ENABLED", "true")
    c = load_config(root)
    # ガイド記事は曜日で動くため、通常のテストでは止めておく（専用テストで有効にする）
    c.settings.setdefault("evergreen", {})["enabled"] = False
    c.sources = [
        {"id": "feed_a", "name": "A", "url": "https://a.example/rss", "trust": 1, "verified": True},
        {"id": "feed_b", "name": "B", "url": "https://b.example/atom", "trust": 1, "verified": True},
    ]
    return c


@pytest.fixture
def db(cfg):
    d = DB(cfg.db_path)
    yield d
    d.close()


PAGE = ("<html><body><nav>メニュー</nav><main><h1>公式のお知らせ</h1>"
        + "<p>この機能は、管理者が設定画面で有効にすると、組織内の利用者が使えるようになります。"
          "提供は順次始まり、すべての利用者に行き渡るまで時間がかかる場合があります。"
          "詳しい条件や対象プランは、公式のヘルプページに掲載されています。</p>" * 10
        + "</main><footer>フッター</footer></body></html>").encode()

PAGE_URLS = [
    "https://a.example/news/summary-feature", "https://a.example/news/invoice-ai",
    "https://b.example/changelog/formula-help", "https://b.example/changelog/ai-audit-log",
]


@pytest.fixture
def feeds():
    # サンプルの日付は「実行日の○日前」に置き換える（固定日付だと日がたつとテストが壊れるため）
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime
    now = datetime.now(timezone.utc)
    rss = (FIX / "rss.xml").read_text(encoding="utf-8")
    rss = rss.replace("Mon, 14 Dec 2026 09:00:00 +0900", format_datetime(now - timedelta(days=2)))
    rss = rss.replace("Tue, 15 Dec 2026 10:00:00 +0900", format_datetime(now - timedelta(days=1)))
    atom = (FIX / "atom.xml").read_text(encoding="utf-8")
    atom = atom.replace("2026-12-13T08:00:00Z", (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    atom = atom.replace("2026-12-12T08:00:00Z", (now - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    m = {
        "https://a.example/rss": rss.encode("utf-8"),
        "https://b.example/atom": atom.encode("utf-8"),
    }
    m.update({u: PAGE for u in PAGE_URLS})
    return FeedSession(m)
