"""設定と環境変数の読み込み。秘密情報は環境変数からのみ読む。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(os.environ.get("AIMEDIA_ROOT", Path(__file__).resolve().parent.parent))

SECRET_KEYS = (
    "ANTHROPIC_API_KEY", "WP_APP_PASSWORD", "SMTP_PASSWORD", "GSC_SERVICE_ACCOUNT_JSON",
)


def _load_dotenv(path: Path) -> None:
    """ローカル実行用の .env を読み込む（既存の環境変数は上書きしない）。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split("#", 1)[0].strip() if not v.strip().startswith('"') else v.strip().strip('"')
        os.environ.setdefault(k.strip(), v)


def _yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@dataclass
class Config:
    root: Path
    settings: dict[str, Any]
    sources: list[dict[str, Any]]
    affiliates: list[dict[str, Any]]
    env: dict[str, str] = field(default_factory=dict)

    # ---- 便利アクセサ ----
    def s(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.settings
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    @property
    def db_path(self) -> Path:
        return self.root / "data" / "aimedia.sqlite"

    @property
    def llm_mode(self) -> str:
        mode = self.env.get("LLM_MODE", "live").lower()
        if mode == "live" and not self.env.get("ANTHROPIC_API_KEY"):
            return "mock"  # キー未設定なら絶対に課金APIを呼ばない
        return mode

    @property
    def automation_enabled(self) -> bool:
        return self.env.get("AUTOMATION_ENABLED", "true").lower() not in ("false", "0", "no")

    @property
    def wp_configured(self) -> bool:
        return all(self.env.get(k) for k in ("WP_BASE_URL", "WP_USERNAME", "WP_APP_PASSWORD"))

    def redact(self, text: str) -> str:
        """ログ出力前に秘密情報を伏せ字にする。"""
        for k in SECRET_KEYS:
            v = self.env.get(k)
            if v and len(v) >= 6:
                text = text.replace(v, f"[{k}:REDACTED]")
        return text


def load_config(root: Path | None = None) -> Config:
    root = Path(root or ROOT)
    _load_dotenv(root / ".env")
    settings = _yaml(root / "config" / "settings.yaml")
    sources = _yaml(root / "config" / "sources.yaml").get("sources", []) or []
    affiliates = _yaml(root / "config" / "affiliates.yaml").get("affiliates", []) or []
    env = {k: v for k, v in os.environ.items()}
    return Config(root=root, settings=settings, sources=sources, affiliates=affiliates, env=env)
