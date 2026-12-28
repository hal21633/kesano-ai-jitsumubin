# SETUP_GUIDE.md — 初心者向けセットアップ手順

所要時間の目安: 合計 2〜3時間（待ち時間を除く）。プログラミングの知識は不要です。
**APIキーやパスワードは、このチャットにも、どのファイルにも貼らないでください。** 入力するのは GitHub の「Secrets（金庫）」だけです。

> 画面のボタン名は、サービス側の変更で少し違うことがあります。似た名前のボタンを探してください。

---

## 手順1: GitHub アカウントと非公開リポジトリ（無料）
- **何をする**: システムの置き場所を作ります。
- **なぜ**: GitHub Actions（GitHubが提供する自動実行の仕組み）で、パソコンの電源を切っていても毎朝動かすためです。
- **どこで**: https://github.com/signup
- **操作**
  1. アカウントを作り、二段階認証を有効にする（Settings → Password and authentication）
  2. 右上の「＋」→「New repository」
  3. Repository name に `ai-media` と入力 → **Private（非公開）を必ず選ぶ** → Create repository
  4. 届いたファイル一式を入れる: 一番簡単なのは「GitHub Desktop」（https://desktop.github.com/）を使う方法です。リポジトリを Clone → 中身をそのフォルダにコピー → 「Commit to main」→「Push origin」
- **費用**: 0円
- **完了の確認**: リポジトリの「Actions」タブに `daily` `weekly` `control` `test` が表示される。`test` が緑のチェックになる

## 手順2: Claude API キー（20ドルの前払い・あなたの承認事項）
- **何をする**: 記事を書くAIを使うための鍵を作ります。
- **どこで**: https://console.anthropic.com/
- **操作**
  1. アカウントを作る → Billing でクレジットを **20ドル** 購入
  2. Limits（利用上限）で月の上限を **20ドル** に設定（システム側の予算管理と二重の安全装置）
  3. API Keys → Create Key → 名前に `ai-media` → 表示された鍵を**コピーするだけ**（どこにも保存しない）
  4. すぐに手順5で GitHub の Secrets に貼る
- **費用**: 20ドル（税込で約3,500円前後。為替で変わります）
- **完了の確認**: コンソールの Usage 画面が開ける

## 手順3: レンタルサーバーと WordPress（あなたの承認事項）
- **何をする**: 記事を公開するサイトを作ります。
- **どこで**: 国内の主要レンタルサーバー（エックスサーバー、ConoHa WING、さくら、ロリポップ等）の公式サイト
- **操作**
  1. **「WordPress簡単インストール」があるプラン**を選ぶ
  2. **申込み画面で「今回の支払い額」を確認し、2,500円以下の契約期間を選ぶ**（12ヶ月以上の一括前払いだと初月予算を超えます）
  3. ドメインは無料特典があれば使う。無ければ年1,500円以下のものを選ぶ
  4. 無料SSL（https）を有効にする（多くは自動）
  5. WordPress の管理画面 → 設定 → 一般 →「サイトのタイトル」に `けさのAI実務便`
  6. 設定 → パーマリンク →「投稿名」を選んで保存
- **費用**: 〜2,500円＋ドメイン〜1,500円
- **完了の確認**: `https://あなたのドメイン/wp-json/` をブラウザで開くと文字（JSON）が表示される
- 契約したら、支払額を手順8で固定費として登録します

## 手順4: 投稿専用ユーザーとアプリケーションパスワード
- **なぜ**: 管理者のパスワードをシステムに渡さないためです（必要最小限の権限）。
- **操作**
  1. WordPress 管理画面 → ユーザー → 新規追加 → ユーザー名 `aimedia-bot`、権限グループは **編集者**
  2. そのユーザーでログイン → ユーザー → プロフィール → 下の方の「アプリケーションパスワード」→ 名前に `github` → 追加
  3. 表示されたパスワード（スペース入り）をコピー → 手順5へ
- **完了の確認**: 一覧に `github` が表示される

## 手順5: GitHub に秘密情報を登録（Secrets）
- **どこで**: GitHub のリポジトリ → Settings → Secrets and variables → Actions
- **操作**: 「New repository secret」で、次の4つを1つずつ登録
  | Name | 値 |
  |---|---|
  | `ANTHROPIC_API_KEY` | 手順2の鍵 |
  | `WP_BASE_URL` | `https://あなたのドメイン`（最後の / は不要） |
  | `WP_USERNAME` | `aimedia-bot` |
  | `WP_APP_PASSWORD` | 手順4のパスワード |
- 同じ画面の「Variables」タブ → New variable → Name `AUTOMATION_ENABLED`、Value `true`
- **完了の確認**: Actions →「control」→「Run workflow」→ action に `health` を選んで実行 → ログに `WordPress: OK` と出る

## 手順6: サイトURLの設定と情報源の確認
1. GitHub 上で `config/settings.yaml` を開き、鉛筆アイコン（編集）を押す → `site_url: ""` を `site_url: "https://あなたのドメイン"` に直す → Commit changes
2. Actions →「daily」→「Run workflow」で1回実行（初回は情報源の自動検証も行われます）
3. 終わったら `reports/dashboard.md` を開いて状態を確認

## 手順7: 収益化の準備（無料）
1. **A8.net**（https://www.a8.net/）・**もしもアフィリエイト**（https://af.moshimo.com/）に、作ったサイトでメディア登録
2. 記事の話題に合う案件（業務SaaS・サーバー・学習サービス）に提携申請 → **承認されたものだけ** `config/affiliates.yaml` に記入（記入例はファイル内にあります）
3. **MailPoet**: WordPress → プラグイン → 新規追加 →「MailPoet」をインストール → 無料プラン → 「新しい記事の通知メール（Post Notification）」を週1回で作成 → 登録フォームをサイトのフッターに設置
4. **プライバシーポリシー**: WordPress → 設定 → プライバシー で固定ページを作る。取得する情報（メールアドレス）、利用目的（更新のお知らせ）、第三者提供なし、問い合わせ先（フォーム）を記載
5. **codoc（2ヶ月目から）**: https://codoc.jp/ に登録 → WordPress に codoc プラグインを入れる → 購読プランを作る（**価格はあなたが決める**）→「特定商取引法に基づく表記」を作る（あなたの情報が必要。BUSINESS_PLAN.md 第8章）
   - 自動で有料記事を出すには: codoc ブロックを入れた記事を1つ作る → エディタ右上「︙」→「コードエディター」→ codoc ブロックの部分（`<!-- wp:codoc/...` から始まる部分）をコピー → `settings.yaml` の `paywall.block_markup` に貼り、`paywall.mode` を `codoc_block`、`planning.paid_ratio_target` を `0.25` にする

## 手順8: 固定費の登録（予算管理の精度を上げるため）
GitHub 上で `data/fixed_costs.csv` を開いて編集（鉛筆アイコン）→ 支払った月と金額を1行ずつ追加 → Commit changes。翌朝の処理で予算に反映されます。
```
month,label,amount_jpy
2027-01,レンタルサーバー,1100
2027-01,ドメイン,0
```
一括前払いの場合は、**支払った月に全額**を書いてください（実際の現金の支出で管理するため）。

## 手順9: テスト期間（5日）→ 本番の承認（1回だけ）
1. 5日間は `publish.mode: draft` のまま。WordPress に**下書き**がたまります
2. `reports/review_list.md`（記事・点数・費用・問題点の一覧）と、WordPress の下書きを読む
3. 問題なければ `config/settings.yaml` の `mode: draft` を `mode: publish` に変更して Commit → **これが本番承認です**。以後は毎朝の処理が終わりしだい（通常6〜7時台）自動で公開されます

## 手順10（任意）: Search Console と通知メール
- Search Console: https://search.google.com/search-console でサイトを登録 → Google Cloud でサービスアカウントを作成 → JSON鍵を Secrets の `GSC_SERVICE_ACCOUNT_JSON` に、`sc-domain:あなたのドメイン` を `GSC_SITE_URL` に登録 → Search Console の「ユーザーと権限」にサービスアカウントのメールを追加
- 通知メール: Gmail の「アプリパスワード」を作り、Secrets に `SMTP_HOST=smtp.gmail.com` `SMTP_PORT=587` `SMTP_USER` `SMTP_PASSWORD` `NOTIFY_TO` を登録 → `settings.yaml` の `notify.email_enabled: true`
- 設定しない場合も、GitHub は処理が失敗したときに登録メールへ通知します（GitHub の Settings → Notifications → Actions で確認）

## メディア名の商標確認（2026-12-17 完了：該当0件）
https://www.j-platpat.inpit.go.jp/ →「商標」→ 称呼（読み）検索で「ケサノエーアイジツムビン」「ジツムビン」、区分 41類（情報提供）・35類（広告）・9類あたりで似た登録がないか確認。気になる結果があれば別の名前にします（settings.yaml の `media.name` を変えるだけ）。
