"""Agent 01/10: 週次の自動改善。

自動で適用するのは「低リスクで元に戻せる」変更だけ:
- カテゴリの選定重み（よく読まれるカテゴリを少し優先）
- 品質不合格が多い場合の注意喚起イベント
それ以外（価格・予算・ジャンル変更・コード反映）は approvals に提案として積むだけ。
データが少ないときは変更しない（偶然の変動を成功と見なさない）。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta

from .config import Config
from .db import DB, JST, now_iso

MIN_CLICKS_FOR_DECISION = 100   # カテゴリ合計クリックがこれ未満なら判断しない
MAX_WEIGHT_STEP = 0.1
WEIGHT_RANGE = (0.7, 1.3)


def weekly_improve(cfg: Config, db: DB) -> list[str]:
    notes: list[str] = []
    since = (datetime.now(JST) - timedelta(days=28)).strftime("%Y-%m-%d")
    rows = db.query(
        "SELECT a.category, SUM(m.clicks) c FROM metrics_daily m JOIN articles a ON m.page = a.url "
        "WHERE m.date>=? GROUP BY a.category", (since,))
    clicks = {r["category"]: r["c"] or 0 for r in rows}
    total = sum(clicks.values())
    before = json.loads(db.kv_get("category_weights") or "{}")
    if total >= MIN_CLICKS_FOR_DECISION and len(clicks) >= 2:
        avg = total / len(clicks)
        after = dict(before)
        for cat, c in clicks.items():
            cur = before.get(cat, 1.0)
            step = MAX_WEIGHT_STEP if c > avg * 1.2 else (-MAX_WEIGHT_STEP if c < avg * 0.8 else 0)
            after[cat] = round(min(WEIGHT_RANGE[1], max(WEIGHT_RANGE[0], cur + step)), 2)
        if after != before:
            db.kv_set("category_weights", json.dumps(after, ensure_ascii=False))
            db.execute("INSERT INTO improvements(created_at,area,change,before_metrics,after_metrics,status) VALUES(?,?,?,?,?, 'applied')",
                       (now_iso(), "category_weights", f"カテゴリ重みを調整 {before} → {after}",
                        json.dumps(clicks, ensure_ascii=False), None))
            notes.append("カテゴリ重みを調整しました")
    else:
        notes.append(f"検索クリックが少ない（直近28日 {total}）ため、企画方針は変更しません")

    # 品質合格率
    since7 = (datetime.now(JST) - timedelta(days=7)).isoformat()
    st = defaultdict(int)
    for r in db.query("SELECT status FROM articles WHERE created_at>=?", (since7,)):
        st[r["status"]] += 1
    tot = sum(st.values())
    if tot >= 3 and st.get("rejected", 0) / tot > 0.5:
        db.execute("INSERT INTO improvements(created_at,area,change,status) VALUES(?,?,?, 'needs_approval')",
                   (now_iso(), "quality", "不合格率が50%超。情報源の追加またはプロンプト見直しを提案（自動では変更しません）"))
        notes.append("品質不合格率が高いため見直しを提案しました")

    # リライト候補（表示は多いがクリック率が低い）
    cands = db.query(
        "SELECT page, SUM(impressions) im, SUM(clicks) c FROM metrics_daily WHERE date>=? GROUP BY page "
        "HAVING im>=300 AND (CAST(c AS REAL)/im) < 0.01 ORDER BY im DESC LIMIT 3", (since,))
    for c in cands:
        db.execute("INSERT INTO improvements(created_at,area,change,status) VALUES(?,?,?, 'proposed')",
                   (now_iso(), "rewrite", f"タイトル・導入文のリライト候補: {c['page']}（表示{c['im']}・クリック{c['c']}）"))
        notes.append(f"リライト候補: {c['page']}")
    return notes
