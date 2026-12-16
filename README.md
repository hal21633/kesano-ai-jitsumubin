# けさのAI実務便 — 完全自動AIメディア運営システム

小さな会社の非エンジニア担当者向けに、AI・業務ツールの公式発表を毎朝1本、
「仕事で何が変わるか」の実務記事にして WordPress に自動で予約公開するシステムです。
GitHub Actions で動くので、パソコンの電源を切っていても動きます。

```
公式RSS ─▶ 情報収集 ─▶ 企画(Haiku) ─▶ 執筆(Opus) ─▶ 機械的検証 ＋ 独立AI審査(Sonnet) ─▶ 修正(最大2回)
        ─▶ SEO・内部リンク ─▶ 承認済みアフィリエイト・広告表記 ─▶ 最終検査 ─▶ WordPress（下書き／予約公開）
        ─▶ 費用・結果をDBへ ─▶ ダッシュボード ／ 週次: 分析・改善・経営レポート・バックアップ検証
```

## はじめに読むもの
1. **SETUP_GUIDE.md** — あなたが行う設定（2〜3時間）
2. **PROJECT_STATUS.md** — できていること・未完了のこと
3. **OPERATIONS.md** — 停止・再開・復旧
4. 市場調査: MARKET_RESEARCH.md ／ 事業計画: BUSINESS_PLAN.md ／ 予算: BUDGET.md ／ 判断記録: DECISIONS.md

## コマンド（パソコンで試す場合）
```bash
bash scripts/install.sh          # 初回セットアップ（テストまで自動）
python -m aimedia health         # 接続確認
python -m aimedia daily          # 日次処理
python -m aimedia weekly         # 週次処理
python -m aimedia budget         # 予算状況
python -m aimedia report         # ダッシュボード更新
python -m aimedia stop "理由"     # 緊急停止 / resume で再開
python -m aimedia backup | restore
```
APIキーが無いとき（または `LLM_MODE=mock`）は、課金APIを呼ばない「モック」で動きます。モックの記事は公開されません。

## フォルダ構成
| パス | 内容 |
|---|---|
| `aimedia/` | 本体（collector=収集, planner=企画, writer=執筆, quality=審査, seo, monetize, publisher=投稿, budget=予算, llm=API, analytics=分析, improve=改善, reporting=レポート, backup, safety=安全装置, pipeline=全体の流れ） |
| `prompts/` | 各エージェントのプロンプト |
| `config/` | settings.yaml（設定）, sources.yaml（情報源）, affiliates.yaml（承認済みリンク） |
| `.github/workflows/` | daily / weekly / control（停止・確認ボタン）/ test |
| `data/` | DB（SQLite）と、あなたが記入するCSV（収益・会員・固定費） |
| `reports/` | dashboard.md, review_list.md, weekly/ |
| `outbox/` | 生成記事のMarkdown控え |
| `backups/` | DBバックアップ（14世代） |
| `tests/` | 自動テスト（41件） |

## エージェントと実装の対応
| Agent | 実装 |
|---|---|
| 01 事業責任者 | `pipeline.py`（全体の制御）, `reporting.weekly_report`（Haiku で所見）, `improve.py` |
| 02 市場調査 / 04 記事企画 | `planner.py` + `prompts/planner.md`（候補をルールで採点・重複を避ける） |
| 03 情報収集 | `collector.py`（公式RSS・出典URL・取得日・公開日・重複排除） |
| 05 記事執筆 | `writer.py` + `prompts/writer.md` / `reviser.md`（Opus 5.5） |
| 06 品質管理 | `quality.py`（機械的検証＋独立審査 Sonnet 5.5）+ `prompts/reviewer.md` |
| 07 SEO | `seo.py`（スラッグ・メタ・内部リンク・キーワード競合） |
| 08 自動配信 | `publisher.py`（WordPress REST API・冪等・再試行・確認） |
| 09 マネタイズ | `monetize.py`（承認済みリンクのみ・広告表記・誘導文・codoc） |
| 10 データ分析 | `analytics.py`, `reporting.py` |
| 11 システム管理 | `budget.py`, `llm.py`, `safety.py`, `backup.py`, `notifier.py` |
