# 収益化プラットフォーム比較（2026-12-16 調査）

○=対応 △=条件付き ×=非対応 ?=未確認

| 項目 | note | WordPress（国内レンタルサーバー） | Ghost(Pro) | Substack | codoc（WP用プラグイン） | Stripe直接 |
|---|---|---|---|---|---|---|
| 初期費用 | 0円 | 0円〜（契約による） | 0 | 0 | 0円 | 0 |
| 月額 | 0円（note proは法人向けの有料プラン） | 約500〜1,100円（長期契約の月額換算。一括前払いが多い） | 15〜18ドル〜 | 0 | 0円 | 0 |
| 販売手数料 | ?（公式で確認） | — | 0%（Stripe手数料は別） | 10%＋決済手数料 | 15%（決済手数料込み） | 決済手数料のみ |
| 公式の投稿API | △ note pro の対応サービスのみ。下書き保存まで | ○ REST API（標準機能） | ○ Admin API | ×（公開APIは確認できず） | —（WPの記事内で動く） | — |
| 自動投稿 | ×（規約に沿う方法なし） | ○ | ○ | × | ○（ブロックの挿入で） | — |
| 有料記事・月額課金 | ○（手動） | codoc等で○ | ○ | ○ | ○ 単体・購読・チップ | 自作が必要 |
| 会員管理 | ○ | codocに任せられる | ○ | ○ | ○（codoc側） | 自作 |
| SEO | ○（ドメインはnote） | ◎ 独自ドメイン | ○ | △ | — | — |
| 日本語 | ◎ | ◎ | △ 英語UI | △ | ◎ | ○ |
| 初心者の管理しやすさ | ◎ | ○ | ○ | ◎ | ○ | × |
| データ移行 | △ | ◎ | ○ | ○ | △ 会員データはcodoc側 | ◎ |
| 停止リスク（自動化） | 非公式自動化は規約リスク | 低（自分のサーバー） | 低 | — | 低 | 低 |

## 結論
**WordPress＋codoc＋MailPoet（無料）＋国内ASP（A8.net・もしもアフィリエイト）** を採用（DECISIONS.md D2・D3・D11）。

## 根拠URL
- note API（note pro向け・対応サービスのみ・下書き保存）: https://www.help-note.com/hc/ja/articles/63304278903321
- codoc（手数料15%・初期/月額0円・Stripe決済）: https://codoc.jp/en/lp_web_services ／ https://wordpress.org/plugins/codoc
- Ghost(Pro) 料金: https://ghost.org/pricing
- WordPress REST API（アプリケーションパスワード）: https://developer.wordpress.org/rest-api/
- MailPoet 無料プラン: https://kb.mailpoet.com/article/223-licenses-and-sales
- GitHub Actions の課金: https://docs.github.com/en/billing/concepts/product-billing/github-actions
- Claude API 料金: https://platform.claude.com/docs/en/about-claude/pricing
- レンタルサーバー料金の比較（2026年10月時点・第三者まとめ。契約前に必ず公式で確認）: https://monohikaku.com/wordpress-rental-server-comparison/
