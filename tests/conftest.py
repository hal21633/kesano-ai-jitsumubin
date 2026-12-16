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


@pytest.fixture
def feeds():
    return FeedSession({
        "https://a.example/rss": (FIX / "rss.xml").read_bytes(),
        "https://b.example/atom": (FIX / "atom.xml").read_bytes(),
    })
