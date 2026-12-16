"""重大な異常のみメール通知する（SMTP）。未設定時は GitHub Actions の失敗通知に任せる。"""
from __future__ import annotations

import smtplib
from email.message import EmailMessage

from .config import Config
from .db import DB


def send_mail(cfg: Config, subject: str, body: str) -> bool:
    env = cfg.env
    if not cfg.s("notify.email_enabled") or not all(env.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "NOTIFY_TO")):
        return False
    msg = EmailMessage()
    msg["Subject"] = f"[{cfg.s('media.name')}] {subject}"
    msg["From"] = env["SMTP_USER"]
    msg["To"] = env["NOTIFY_TO"]
    msg.set_content(cfg.redact(body))
    with smtplib.SMTP(env["SMTP_HOST"], int(env.get("SMTP_PORT", 587)), timeout=30) as s:
        s.starttls()
        s.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
        s.send_message(msg)
    return True


def flush_critical(cfg: Config, db: DB) -> int:
    """未通知の critical/error イベントをまとめて1通送る。"""
    rows = db.query("SELECT id, ts, level, kind, message FROM events WHERE notified=0 AND level IN ('critical','error')")
    if not rows:
        return 0
    body = "\n".join(f"{r['ts']} [{r['level']}] {r['kind']}: {r['message']}" for r in rows)
    body += "\n\n対応方法は OPERATIONS.md を参照してください。"
    try:
        sent = send_mail(cfg, f"要確認: 異常 {len(rows)} 件", body)
    except Exception as e:  # noqa: BLE001
        db.event("warn", "notify", f"メール送信失敗: {type(e).__name__}")
        sent = False
    if sent:
        db.execute(f"UPDATE events SET notified=1 WHERE id IN ({','.join(str(r['id']) for r in rows)})")
    return len(rows)
