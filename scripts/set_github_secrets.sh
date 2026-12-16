#!/usr/bin/env bash
# GitHub CLI（gh）で Secrets を登録します。値はチャットに貼らず、このターミナルに直接入力します。
# 入力した文字は画面に表示されません。
# 事前準備: https://cli.github.com/ から gh を入れて `gh auth login` を済ませる
# 使い方: bash scripts/set_github_secrets.sh <GitHubユーザー名>/<リポジトリ名>
set -euo pipefail
REPO="${1:?リポジトリ名を指定してください 例: yourname/ai-media}"

for NAME in ANTHROPIC_API_KEY WP_BASE_URL WP_USERNAME WP_APP_PASSWORD; do
  echo "--- $NAME を入力して Enter（表示されません）"
  gh secret set "$NAME" --repo "$REPO"
done
read -r -p "通知メールを設定しますか？ (y/N) " yn
if [ "${yn:-N}" = "y" ]; then
  for NAME in SMTP_HOST SMTP_PORT SMTP_USER SMTP_PASSWORD NOTIFY_TO; do
    echo "--- $NAME"
    gh secret set "$NAME" --repo "$REPO"
  done
fi
gh variable set AUTOMATION_ENABLED --body true --repo "$REPO"
echo "登録しました。GitHub の Settings > Secrets and variables > Actions で確認できます。"
