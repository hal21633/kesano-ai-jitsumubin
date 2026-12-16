"""Agent 10: データ分析担当。

取得元:
- Google Search Console API（任意・無料。サービスアカウント設定時のみ）
- 収益・会員数: ASP（A8.net等）や codoc には個人向けの公開APIが確認できないため、
  data/revenue.csv / data/members.csv に月1回記入（GitHubの画面から編集可）→ 自動取り込み。
"""
from __future__ import annotations

import csv
import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import requests

from .config import Config
from .db import DB


def import_revenue_csv(db: DB, path: Path) -> int:
    """列: date,source,amount_jpy,status,note"""
    if not path.exists():
        return 0
    n = 0
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not row.get("date") or not row.get("amount_jpy"):
                continue
            try:
                db.execute("INSERT INTO revenue(date,source,amount_jpy,status,note) VALUES(?,?,?,?,?)",
                           (row["date"], row.get("source", "other"), int(row["amount_jpy"]),
                            row.get("status") or "confirmed", row.get("note") or ""))
                n += 1
            except (sqlite3.IntegrityError, ValueError):
                pass
    return n


def import_members_csv(db: DB, path: Path) -> int:
    """列: date,free_count,paid_count,churned"""
    if not path.exists():
        return 0
    n = 0
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not row.get("date"):
                continue
            db.execute("INSERT INTO members(date,free_count,paid_count,churned) VALUES(?,?,?,?) "
                       "ON CONFLICT(date) DO UPDATE SET free_count=excluded.free_count, "
                       "paid_count=excluded.paid_count, churned=excluded.churned",
                       (row["date"], int(row.get("free_count") or 0), int(row.get("paid_count") or 0),
                        int(row.get("churned") or 0)))
            n += 1
    return n


def import_fixed_costs_csv(db: DB, path: Path) -> int:
    """列: month,label,amount_jpy （例: 2027-01,レンタルサーバー,1100）。GitHubの画面で編集できる。"""
    if not path.exists():
        return 0
    n = 0
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                db.execute("INSERT INTO fixed_costs(month,label,amount_jpy) VALUES(?,?,?) "
                           "ON CONFLICT(month,label) DO UPDATE SET amount_jpy=excluded.amount_jpy",
                           (row["month"].strip(), row["label"].strip(), int(row["amount_jpy"])))
                n += 1
            except (KeyError, ValueError, AttributeError):
                pass
    return n


def fetch_search_console(cfg: Config, db: DB, days: int = 7) -> str:
    raw = cfg.env.get("GSC_SERVICE_ACCOUNT_JSON")
    site = cfg.env.get("GSC_SITE_URL")
    if not raw or not site:
        return "未接続（Search Console 未設定）"
    try:
        from google.oauth2 import service_account  # type: ignore
        from google.auth.transport.requests import Request  # type: ignore
    except ImportError:
        return "未接続（google-auth 未インストール）"
    creds = service_account.Credentials.from_service_account_info(
        json.loads(raw), scopes=["https://www.googleapis.com/auth/webmasters.readonly"])
    creds.refresh(Request())
    end = date.today() - timedelta(days=3)  # GSC は数日遅れ
    start = end - timedelta(days=days)
    url = f"https://searchconsole.googleapis.com/webmasters/v3/sites/{requests.utils.quote(site, safe='')}/searchAnalytics/query"
    body = {"startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": ["date", "page"], "rowLimit": 5000}
    r = requests.post(url, json=body, headers={"Authorization": f"Bearer {creds.token}"}, timeout=60)
    r.raise_for_status()
    rows = r.json().get("rows", [])
    for row in rows:
        d, page = row["keys"]
        db.execute("INSERT INTO metrics_daily(date,page,clicks,impressions,ctr,position,source) VALUES(?,?,?,?,?,?, 'gsc') "
                   "ON CONFLICT(date,page,source) DO UPDATE SET clicks=excluded.clicks, impressions=excluded.impressions, "
                   "ctr=excluded.ctr, position=excluded.position",
                   (d, page, int(row.get("clicks", 0)), int(row.get("impressions", 0)),
                    float(row.get("ctr", 0)), float(row.get("position", 0))))
    return f"取得 {len(rows)} 行"


def summary(db: DB, month: str) -> dict:
    rev = db.scalar("SELECT SUM(amount_jpy) FROM revenue WHERE substr(date,1,7)=? AND status='confirmed'", (month,))
    pend = db.scalar("SELECT SUM(amount_jpy) FROM revenue WHERE substr(date,1,7)=? AND status='pending'", (month,))
    clicks = db.scalar("SELECT SUM(clicks) FROM metrics_daily WHERE substr(date,1,7)=?", (month,))
    impr = db.scalar("SELECT SUM(impressions) FROM metrics_daily WHERE substr(date,1,7)=?", (month,))
    mem = db.one("SELECT * FROM members ORDER BY date DESC LIMIT 1")
    return {
        "revenue_confirmed_jpy": int(rev), "revenue_pending_jpy": int(pend),
        "search_clicks": int(clicks), "search_impressions": int(impr),
        "free_members": mem["free_count"] if mem else None,
        "paid_members": mem["paid_count"] if mem else None,
        "churned": mem["churned"] if mem else None,
    }
