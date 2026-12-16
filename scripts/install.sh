#!/usr/bin/env bash
# パソコンで動作確認するためのセットアップ（任意）。本番は GitHub Actions で動くので必須ではありません。
# 使い方:  bash scripts/install.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== 1/4 Python の確認"
python3 --version || { echo "Python 3.11 以上をインストールしてください: https://www.python.org/downloads/"; exit 1; }

echo "== 2/4 仮想環境と部品のインストール"
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r requirements.txt

echo "== 3/4 設定ファイルの準備"
[ -f .env ] || { cp .env.example .env; chmod 600 .env; echo ".env を作成しました（必要ならエディタで開いて値を入れてください）"; }

echo "== 4/4 データベース作成とテスト（API は呼びません）"
python -m aimedia init
LLM_MODE=mock python -m pytest -q
python -m aimedia health
echo "完了しました。次は SETUP_GUIDE.md の手順へ進んでください。"
