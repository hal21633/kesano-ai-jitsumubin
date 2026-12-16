"""コマンドライン入口。  使い方: python -m aimedia <コマンド>"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import backup as bk
from .budget import Budget
from .collector import Collector
from .config import load_config
from .db import DB, this_month
from .pipeline import Pipeline
from .reporting import dashboard, review_list, write
from .safety import emergency_stop, is_stopped, resume


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="aimedia", description="けさのAI実務便 自動運営システム")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="データベースを作成")
    sub.add_parser("daily", help="日次処理（収集→企画→執筆→審査→投稿）")
    sub.add_parser("weekly", help="週次処理（分析→改善→経営レポート→バックアップ検証）")
    sub.add_parser("collect", help="情報収集だけ実行")
    sub.add_parser("sources-check", help="情報源フィードを検証して有効化")
    sub.add_parser("budget", help="予算状況を表示")
    fc = sub.add_parser("add-fixed-cost", help="固定費を登録（例: サーバー代）")
    fc.add_argument("label")
    fc.add_argument("amount_jpy", type=int)
    fc.add_argument("--month", default=None)
    sub.add_parser("report", help="ダッシュボードとレビュー一覧を更新")
    sub.add_parser("health", help="接続・設定のヘルスチェック")
    sub.add_parser("backup", help="バックアップ作成")
    rs = sub.add_parser("restore", help="バックアップから復元")
    rs.add_argument("file", nargs="?", default=None)
    st = sub.add_parser("stop", help="緊急停止")
    st.add_argument("reason", nargs="?", default="手動停止")
    sub.add_parser("resume", help="停止を解除")
    a = p.parse_args(argv)

    cfg = load_config()
    db = DB(cfg.db_path)

    if a.cmd == "init":
        print(f"DB を準備しました: {cfg.db_path}")
        return 0
    if a.cmd == "daily":
        res = Pipeline(cfg, db).daily()
        print(f"[{res.status}] {res.message}")
        return res.exit_code
    if a.cmd == "weekly":
        res = Pipeline(cfg, db).weekly()
        print(f"[{res.status}] {res.message}")
        return res.exit_code
    if a.cmd == "collect":
        print(json.dumps(Collector(cfg, db).collect(), ensure_ascii=False))
        return 0
    if a.cmd == "sources-check":
        for k, v in Collector(cfg, db).check_sources().items():
            print(f"{k}: {v}")
        return 0
    if a.cmd == "budget":
        b = Budget(cfg, db)
        s = b.status()
        print(f"{s.month}  合計 {s.total_jpy:,.0f}円 / 上限 {s.limit_jpy:,.0f}円（消化率 {s.ratio:.0%}, {b.level()}）")
        print(f"  固定費 {s.fixed_jpy:,.0f}円 / API {s.api_jpy:,.1f}円（API枠 {s.api_cap_jpy:,.0f}円）/ 本日API {s.today_api_jpy:,.1f}円")
        return 0
    if a.cmd == "add-fixed-cost":
        Budget(cfg, db).add_fixed_cost(a.label, a.amount_jpy, a.month or this_month())
        print("登録しました")
        return 0
    if a.cmd == "report":
        write(cfg.root / "reports" / "dashboard.md", dashboard(cfg, db))
        write(cfg.root / "reports" / "review_list.md", review_list(cfg, db))
        print("reports/ を更新しました")
        return 0
    if a.cmd == "health":
        return _health(cfg, db)
    if a.cmd == "backup":
        gz = bk.backup(cfg.db_path, cfg.root / "backups")
        print(f"{gz.name} 検証: {'OK' if bk.verify(gz) else 'NG'}")
        return 0
    if a.cmd == "restore":
        f = Path(a.file) if a.file else bk.latest(cfg.root / "backups")
        if not f:
            print("バックアップがありません")
            return 1
        db.close()
        bk.restore(f, cfg.db_path)
        print(f"{f.name} から復元しました（元のDBは .before-restore.sqlite に退避）")
        return 0
    if a.cmd == "stop":
        emergency_stop(cfg, db, a.reason)
        print("停止しました")
        return 0
    if a.cmd == "resume":
        print("停止を解除しました" if resume(cfg) else "停止していません")
        return 0
    return 1


def _health(cfg, db) -> int:
    ok = True
    stopped, why = is_stopped(cfg)
    print(f"停止状態: {'停止中 ' + why if stopped else '稼働可'}")
    print(f"AIモード: {cfg.llm_mode}")
    print(f"公開モード: {cfg.s('publish.mode')}")
    print(f"予算: {Budget(cfg, db).level()}")
    if cfg.wp_configured:
        from .publisher import WordPress
        try:
            print(f"WordPress: OK {WordPress(cfg).health()}")
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"WordPress: NG {cfg.redact(str(e))}")
    else:
        print("WordPress: 未設定")
    if cfg.s("publish.mode") == "publish" and cfg.llm_mode != "live":
        print("警告: 公開モード publish ですが AI がモックです。記事は公開されません。")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
