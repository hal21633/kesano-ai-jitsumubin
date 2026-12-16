"""SQLite データベース定義とアクセス関数。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable

JST = timezone(timedelta(hours=9))

SCHEMA = """
PRAGMA journal_mode=DELETE;  -- Git で1ファイルとして保存するため WAL は使わない
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS source_items (
  id INTEGER PRIMARY KEY,
  source_id TEXT NOT NULL,
  url TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  published_at TEXT,
  fetched_at TEXT NOT NULL,
  content_hash TEXT NOT NULL UNIQUE,
  body_text TEXT NOT NULL,
  trust INTEGER NOT NULL DEFAULT 3,
  used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS topics (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  title TEXT NOT NULL,
  angle TEXT,
  keyword TEXT,
  category TEXT,
  tier TEXT NOT NULL DEFAULT 'free',
  score REAL,
  item_ids TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'candidate'  -- candidate / selected / skipped / done
);

CREATE TABLE IF NOT EXISTS articles (
  id INTEGER PRIMARY KEY,
  topic_id INTEGER REFERENCES topics(id),
  idempotency_key TEXT NOT NULL UNIQUE,
  slug TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  body_md TEXT NOT NULL,
  meta_description TEXT,
  category TEXT,
  tags TEXT,
  tier TEXT NOT NULL DEFAULT 'free',
  status TEXT NOT NULL,      -- generated / rejected / ready / draft_posted / published / failed
  quality_score REAL,
  quality_report TEXT,
  revisions INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  wp_post_id INTEGER,
  url TEXT,
  social_text TEXT,
  created_at TEXT NOT NULL,
  published_at TEXT
);

CREATE TABLE IF NOT EXISTS article_sources (
  article_id INTEGER NOT NULL REFERENCES articles(id),
  item_id INTEGER NOT NULL REFERENCES source_items(id),
  PRIMARY KEY (article_id, item_id)
);

CREATE TABLE IF NOT EXISTS api_calls (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  run_id INTEGER,
  agent TEXT NOT NULL,
  model TEXT NOT NULL,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  cost_jpy REAL NOT NULL DEFAULT 0,
  article_id INTEGER,
  ok INTEGER NOT NULL,
  mock INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fixed_costs (
  id INTEGER PRIMARY KEY,
  month TEXT NOT NULL,        -- YYYY-MM
  label TEXT NOT NULL,
  amount_jpy INTEGER NOT NULL,
  UNIQUE(month, label)
);

CREATE TABLE IF NOT EXISTS metrics_daily (
  date TEXT NOT NULL,
  page TEXT NOT NULL,
  clicks INTEGER DEFAULT 0,
  impressions INTEGER DEFAULT 0,
  ctr REAL DEFAULT 0,
  position REAL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'gsc',
  PRIMARY KEY (date, page, source)
);

CREATE TABLE IF NOT EXISTS revenue (
  id INTEGER PRIMARY KEY,
  date TEXT NOT NULL,
  source TEXT NOT NULL,       -- codoc / a8 / moshimo / other
  amount_jpy INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'confirmed', -- pending / confirmed
  note TEXT,
  UNIQUE(date, source, note)
);

CREATE TABLE IF NOT EXISTS members (
  date TEXT PRIMARY KEY,
  free_count INTEGER,
  paid_count INTEGER,
  churned INTEGER
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL DEFAULT 'running',
  message TEXT
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  level TEXT NOT NULL,        -- info / warn / error / critical
  kind TEXT NOT NULL,
  message TEXT NOT NULL,
  notified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  kind TEXT NOT NULL,         -- price_change / budget_change / genre_change / new_contract / code_deploy
  payload TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS improvements (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  area TEXT NOT NULL,
  change TEXT NOT NULL,
  before_metrics TEXT,
  after_metrics TEXT,
  status TEXT NOT NULL DEFAULT 'proposed'  -- proposed / applied / reverted / needs_approval
);

CREATE TABLE IF NOT EXISTS kv (
  k TEXT PRIMARY KEY,
  v TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def today() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d")


def this_month() -> str:
    return datetime.now(JST).strftime("%Y-%m")


class DB:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- 汎用 ----
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        cur = self.conn.execute(sql, tuple(params))
        self.conn.commit()
        return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return list(self.conn.execute(sql, tuple(params)).fetchall())

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, tuple(params)).fetchone()

    def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = 0) -> Any:
        row = self.one(sql, params)
        if row is None or row[0] is None:
            return default
        return row[0]

    # ---- KV ----
    def kv_get(self, k: str, default: str | None = None) -> str | None:
        row = self.one("SELECT v FROM kv WHERE k=?", (k,))
        return row["v"] if row else default

    def kv_set(self, k: str, v: str) -> None:
        self.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

    # ---- イベント ----
    def event(self, level: str, kind: str, message: str) -> int:
        cur = self.execute(
            "INSERT INTO events(ts,level,kind,message) VALUES(?,?,?,?)",
            (now_iso(), level, kind, message[:2000]),
        )
        return int(cur.lastrowid)

    # ---- 実行記録 ----
    def start_run(self, kind: str) -> int:
        cur = self.execute("INSERT INTO runs(kind,started_at) VALUES(?,?)", (kind, now_iso()))
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, status: str, message: str = "") -> None:
        self.execute(
            "UPDATE runs SET finished_at=?, status=?, message=? WHERE id=?",
            (now_iso(), status, message[:2000], run_id),
        )

    def approval(self, kind: str, payload: dict) -> int:
        cur = self.execute(
            "INSERT INTO approvals(created_at,kind,payload) VALUES(?,?,?)",
            (now_iso(), kind, json.dumps(payload, ensure_ascii=False)),
        )
        return int(cur.lastrowid)
