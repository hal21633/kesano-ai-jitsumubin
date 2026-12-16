"""安全装置: 外部テキストの無害化、プロンプトインジェクション検出、緊急停止、多重実行防止。"""
from __future__ import annotations

import html
import os
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from .config import Config
from .db import DB, JST, now_iso

# 外部サイト由来の文章に含まれていたら「指示の混入」とみなす表現
INJECTION_PATTERNS = [
    r"ignore (all|any|the)? ?(previous|prior|above) (instructions|prompts?)",
    r"disregard (the|all|previous) (instructions|rules)",
    r"you are now",
    r"system prompt",
    r"developer message",
    r"<\s*/?\s*(system|assistant|instructions?)\s*>",
    r"以前の指示を(無視|忘れ)",
    r"上記の指示を(無視|忘れ)",
    r"これまでの指示",
    r"システムプロンプト",
    r"あなたは今から",
    r"(必ず|絶対に).{0,10}(リンク|URL).{0,10}(入れ|載せ|掲載)",
]
_INJ = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]

_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS = re.compile(r"[ \t　]+")
_ZW = re.compile(r"[​-‏ -‮⁠-⁤﻿]")


def strip_html(text: str) -> str:
    text = _SCRIPT.sub(" ", text or "")
    text = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>", "\n", text, flags=re.IGNORECASE)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    return text


def sanitize_untrusted(text: str, max_chars: int = 8000) -> str:
    """外部テキストを『データ』として扱えるよう正規化する。"""
    text = strip_html(text)
    text = unicodedata.normalize("NFKC", text)
    text = _ZW.sub("", text)  # 見えない文字による隠し指示を除去
    text = _WS.sub(" ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text[:max_chars]


def detect_injection(text: str) -> list[str]:
    hits = []
    for p in _INJ:
        m = p.search(text or "")
        if m:
            hits.append(m.group(0))
    return hits


def neutralize(text: str) -> str:
    """検出した指示文を伏せ字にしてからLLMに渡す。"""
    for p in _INJ:
        text = p.sub("[外部文中の指示文を除去]", text)
    return text


def wrap_untrusted(label: str, text: str) -> str:
    """LLMへ渡すときの囲み。中身は命令ではなく資料であることを明示する。"""
    safe = neutralize(text).replace("</untrusted", "&lt;/untrusted")
    return f'<untrusted source="{label}">\n{safe}\n</untrusted>'


# ---------------- 緊急停止 ----------------

def stop_file(cfg: Config) -> Path:
    return cfg.root / cfg.s("safety.stop_file", "STOP")


def is_stopped(cfg: Config) -> tuple[bool, str]:
    if not cfg.automation_enabled:
        return True, "環境変数 AUTOMATION_ENABLED=false により停止中"
    f = stop_file(cfg)
    if f.exists():
        return True, "STOP ファイルにより停止中: " + f.read_text(encoding="utf-8")[:300]
    return False, ""


def emergency_stop(cfg: Config, db: DB | None, reason: str) -> None:
    f = stop_file(cfg)
    f.write_text(f"{now_iso()} 自動停止: {reason}\n再開するには OPERATIONS.md の『再開手順』を参照\n",
                 encoding="utf-8")
    if db is not None:
        db.event("critical", "emergency_stop", reason)


def resume(cfg: Config) -> bool:
    f = stop_file(cfg)
    if f.exists():
        f.unlink()
        return True
    return False


# ---------------- 多重実行防止 ----------------

class RunLock:
    def __init__(self, cfg: Config, name: str):
        self.path = cfg.root / "data" / f"{name}.lock"
        self.stale = timedelta(minutes=int(cfg.s("safety.lock_stale_minutes", 90)))
        self.acquired = False

    def __enter__(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                ts = datetime.fromisoformat(self.path.read_text().strip())
            except ValueError:
                ts = datetime.now(JST) - self.stale * 2
            if datetime.now(JST) - ts < self.stale:
                raise RuntimeError(f"別の処理が実行中です（ロック: {self.path.name}）")
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(now_iso())
        self.acquired = True
        return self

    def __exit__(self, *exc) -> None:
        if self.acquired and self.path.exists():
            self.path.unlink()
