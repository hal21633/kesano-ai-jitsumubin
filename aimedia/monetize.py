"""Agent 09: マネタイズ担当。

- アフィリエイトは config/affiliates.yaml の「承認済みリンク」だけを使う。
- リンクを入れる記事は冒頭に広告表記（ステマ規制対応）。
- 会員・ニュースレターへの誘導文を自然な位置に入れる。
- 価格変更・新規契約は行わない（approvals テーブルへ提案のみ）。
"""
from __future__ import annotations

from .config import Config

AD_NOTICE = "※本記事には広告（アフィリエイトリンク）が含まれます。掲載の有無は記事内容の評価に影響しません。"


def match_affiliates(cfg: Config, text: str, limit: int = 2) -> list[dict]:
    hits = []
    for a in cfg.affiliates:
        if not a.get("url") or not a.get("approved_on"):
            continue  # 承認日が無いものは使わない
        if any(k in text for k in a.get("keywords", [])):
            hits.append(a)
    return hits[:limit]


def allowed_urls(cfg: Config) -> set[str]:
    urls = {a["url"] for a in cfg.affiliates if a.get("url") and a.get("approved_on")}
    site = cfg.s("media.site_url") or ""
    if site:
        urls.add(site.rstrip("/"))
    return urls


def is_internal(cfg: Config, url: str) -> bool:
    site = (cfg.s("media.site_url") or "").rstrip("/")
    return bool(site) and url.startswith(site + "/")


def apply_monetization(cfg: Config, body: str, tier: str) -> tuple[str, list[str]]:
    used: list[str] = []
    affs = match_affiliates(cfg, body)
    if affs:
        box = "\n\n## 記事で触れたサービスの公式情報\n" + "\n".join(
            f"- [{a['name']}]({a['url']})（PR）" for a in affs) + "\n"
        body = AD_NOTICE + "\n\n" + body
        body = body.replace("## 出典", box.strip() + "\n\n## 出典", 1) if "## 出典" in body else body + box
        used = [a["id"] for a in affs]
    cta = ("\n\n> 毎週の更新情報をメールで受け取れます（無料）。サイト下部の登録フォームからどうぞ。\n")
    body = body.replace("## 出典", cta.strip() + "\n\n## 出典", 1) if "## 出典" in body else body + cta
    disclosure = cfg.s("media.ai_disclosure")
    if disclosure:
        body += f"\n\n（{disclosure}）\n"
    return body, used


def apply_paywall(cfg: Config, body: str, tier: str) -> tuple[str, bool]:
    """戻り値: (本文, 自動公開してよいか)"""
    if tier != "paid":
        return body.replace("<!-- PAYWALL -->", ""), True
    mode = cfg.s("paywall.mode", "manual")
    markup = cfg.s("paywall.block_markup", "") or ""
    if mode == "codoc_block" and markup and "<!-- PAYWALL -->" in body:
        return body.replace("<!-- PAYWALL -->", markup, 1), True
    return body, False  # 手動設定が必要 → 下書き保存
