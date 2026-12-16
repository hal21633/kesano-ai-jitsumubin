"""モック応答（LLM_MODE=mock / APIキー未設定時）。課金APIを呼ばずに全工程を動作確認するためのもの。

注意: モックの記事は「仕組みの動作確認用の定型文」であり、公開用の記事ではありません。
公開モード publish かつ mock の場合、パイプラインは投稿しません（cli で拒否）。
"""
from __future__ import annotations

import json
import re


def _ids(text: str) -> list[int]:
    return [int(x) for x in re.findall(r"\[ID:(\d+)\]", text)]


def _urls(text: str) -> list[str]:
    return re.findall(r"^URL: (\S+)", text, re.MULTILINE)


def _titles(text: str) -> list[str]:
    return re.findall(r"^\[ID:\d+\] (.+)$", text, re.MULTILINE)


def mock_response(agent: str, system: str, user: str) -> str:
    if agent == "planner":
        ids = _ids(user)
        titles = _titles(user)
        cands = []
        for k in range(0, max(0, len(ids) - 1), 2):
            cands.append({
                "title": f"【動作確認】{titles[k][:20]}の要点",
                "angle": "小さな会社の実務担当者が確認すべき点を整理する",
                "keyword": titles[k][:15], "category": "AIツール更新", "tier": "free",
                "item_ids": ids[k:k + 2], "reader_value": 4, "evidence_strength": 4, "monetization_fit": 3})
        return json.dumps({"candidates": cands}, ensure_ascii=False)

    if agent in ("writer", "reviser"):
        mats = user.split("## 資料", 1)[-1]
        urls = _urls(mats)
        titles = _titles(mats)
        para = ("この節はシステムの動作確認用に自動で作られた定型文です。実際の記事では、資料に書かれた事実だけを使い、"
                "小さな会社の実務担当者にとって何が変わるのかを具体的に説明します。資料に無い情報は書かず、"
                "推測を含む場合はその旨を明記します。読者が今日から確認できることを、短く整理して示します。")
        body = ["導入: 公式発表の内容を、小さな会社の仕事への影響という観点で整理します（動作確認用の記事です）。", "",
                "## 何が変わるのか", ""]
        body += [f"- 公式発表「{t}」が公開されました。" for t in titles] + ["", para, "", para, "",
                 "## 小さな会社の仕事への影響", "", para, "", para, "", para, "", para, "", para, "",
                 "### 部署ごとの見方", "", para, "", para, "",
                 "## まず確認したいこと", "", "- 自社で使っているプランが対象か", "- 社内の利用ルールに影響があるか",
                 "- 担当者への周知が必要か", "", para, "", "## 出典", ""]
        body += [f"- {u}" for u in urls]
        return ("TITLE: 【動作確認】公式発表の要点と実務への影響\n"
                "META: 公式発表の内容を、小さな会社の実務担当者向けに整理した動作確認用の記事です。資料に基づく事実と確認事項をまとめています。\n"
                "TAGS: 動作確認, AIツール, 業務効率化\n---BODY---\n" + "\n".join(body) +
                "\n---SOCIAL---\n公式発表の要点を、小さな会社の実務目線で整理しました（動作確認用）。")

    if agent == "reviewer":
        bad = "NG_TEST" in user
        return json.dumps({
            "scores": {"accuracy": 24, "source_reliability": 19, "usefulness": 18, "originality": 13,
                       "writing": 9, "seo": 5, "monetization": 4},
            "unsupported_claims": ["テスト用の未確認主張"] if bad else [],
            "factual_errors": [], "fabricated_experience": False, "exaggeration": [],
            "copyright_risk": False, "issues": []}, ensure_ascii=False)

    if agent == "strategist":
        return "### 所見\n（モック）データ不足のため判断を保留します。\n### 来週の方針（自動で実行する範囲）\n- 現行方針を継続\n### 承認が必要な提案\n- なし\n"
    return ""
