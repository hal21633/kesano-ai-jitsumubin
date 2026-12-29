# OPERATIONS.md — 運用・障害復旧手順

## 毎日・毎週、自動で動くもの
| いつ（日本時間） | 何が | どこで確認 |
|---|---|---|
| 毎朝 5:47頃 | 情報収集 → 企画 → 執筆 → 審査 → WordPressに公開（処理が終わりしだい。通常6〜7時台） | `reports/dashboard.md` |
| 毎週月曜 7:13頃 | 収益・会員CSVの取り込み、Search Console、情報源の再検証、改善、経営レポート、バックアップ検証 | `reports/weekly/` |
| 毎朝 | DBのバックアップ（14世代） | `backups/` |
※ GitHub の予約実行は、混雑で数十分遅れることがあります。
※ 記事が不合格になったときは、根拠のない文だけを消して再審査し、それでもだめなら同じ実行の中で別の企画で1回書き直します（D35）。両方だめな日は記事を出しません。

## あなたが月1回やること（10分）
1. `data/revenue.csv` に、ASP・codoc の管理画面にある**確定報酬**を記入
2. `data/members.csv` に会員数を記入（codoc・MailPoet の管理画面の数字）
3. `data/fixed_costs.csv` に、その月に支払ったサーバー代などを記入
4. `reports/weekly/` の最新レポートを読み、「承認が必要な提案」に返事をする

## 緊急停止
- **一番早い方法**: GitHub → Settings → Secrets and variables → Actions → Variables → `AUTOMATION_ENABLED` を `false` に変更
- **ボタンで**: Actions →「control」→ Run workflow → action に `stop` を選ぶ
- WordPress 側で今すぐ止めたい記事: 投稿一覧で「下書きへ切り替え」
- APIの課金を確実に止める: Anthropic コンソールで API キーを無効化（Disable）

## 再開手順
1. 停止理由を確認する（`STOP` ファイルの中身、または `reports/dashboard.md` の「エラー・警告」）
2. 原因を解消する（下の表を参照）
3. `AUTOMATION_ENABLED` を `true` に戻し、Actions →「control」→ `resume` を実行
4. Actions →「daily」→ Run workflow で1回実行し、`dashboard.md` で確認

## よくある異常と対処
| 症状（dashboard / メール） | 原因 | 対処 |
|---|---|---|
| `予算レベル restricted/stopped` | 今月の予算の90%/95%に到達 | 来月1日に自動で再開します。急ぐ場合だけ、承認のうえ `settings.yaml` の `budget` を変更 |
| `品質不合格が5回連続` で停止 | 情報源が薄い／プロンプトが合っていない | `reports/review_list.md` で不合格の理由を見る。情報源を追加する（`config/sources.yaml`） |
| `日次処理が3回連続で失敗` | APIキーの期限切れ・WordPressのパスワード変更・サーバー障害 | Actions →「control」→ `health` で接続を確認。Secrets を更新 |
| `WordPress API エラー HTTP 401` | アプリケーションパスワードが無効 | SETUP_GUIDE 手順4で作り直し、Secrets の `WP_APP_PASSWORD` を更新 |
| `HTTP 403`（WordPress） | サーバーのWAF（攻撃防御機能）がAPIを遮断 | サーバーの管理画面で、WAFの「REST API」関連の設定を確認 |
| `Claude API 呼び出し失敗 HTTP 401` | APIキーが無効 | 新しいキーを作って Secrets を更新 |
| `HTTP 429/529` が続く | API混雑・利用上限 | 自動で再試行します。続く場合はコンソールの上限設定を確認 |
| `取得できない情報源` | フィードのURLが変わった | `config/sources.yaml` から外すか、公式サイトで新しいURLを確認 |
| 指示文らしき表現を検出 | 外部の記事に命令文が含まれていた | その情報は記事の根拠に使われません（自動）。対応は不要 |

## 復旧（データベースが壊れた・誤操作した）
1. パソコンで: `python -m aimedia restore`（最新のバックアップから復元。元のDBは `.before-restore.sqlite` として残る）
2. 特定の日に戻す: `python -m aimedia restore backups/db-20270110-054712.sqlite.gz`
3. GitHub だけで戻す: リポジトリの「History」から `data/aimedia.sqlite` を過去のコミットに戻す
4. WordPress 本体の復旧は、レンタルサーバーの自動バックアップ機能を使う

## 二重投稿の心配
- 同じ企画は `idempotency_key` で一度しか処理しません
- WordPress への投稿は、同じスラッグがあれば「更新」になり、新しく投稿はしません
- 日次・週次・停止の処理は、同時に動かない設定です（`concurrency`）

## 承認が必要な操作（システムは自動で行いません）
価格の変更、予算上限の変更、ジャンルの大幅変更、新しい有料契約、セキュリティ設定の変更、システムコードの本番反映、本番公開の開始（`publish.mode`）。
