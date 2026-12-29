"""Agent 06: 品質管理・ファクトチェック担当。

2段構え:
1) 機械的検証（ルールベース、AIを使わない）… 公開禁止条件を確実に止める
2) 独立したAI審査（執筆とは別モデル・別プロンプト）… 採点と指摘

AIの採点だけでは合格にしない。機械的検証で1つでも禁止事項があれば不合格。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .config import Config
from .llm import LLM
from .prompts import extract_json, load_prompt
from .safety import detect_injection
from .textutil import URL_RE, jaccard, longest_common_run, numbers_with_units, shingles
from .writer import Draft

FABRICATED_EXPERIENCE = [
    r"使ってみ(た|ました)", r"試してみ(た|ました)", r"試したところ", r"実際に使(った|いました|用した)",
    r"筆者の環境", r"私(が|も)(使|試|導入)", r"編集部で(検証|試)", r"検証したところ", r"愛用",
]
EXAGGERATION = [
    r"絶対に?", r"必ず(稼|儲|成功|上が|伸び)", r"誰でも(簡単|すぐ)", r"確実に(稼|儲|成功)",
    r"100%", r"１００％", r"最強", r"完全無料で稼", r"今だけ", r"残りわずか", r"放置で稼",
]
AI_CLICHES = [r"いかがでしたか", r"徹底解説", r"と言えるでしょう", r"結論から言うと"]
PII = [
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    r"0\d{1,4}-\d{1,4}-\d{3,4}",
    r"\b0[789]0\d{8}\b",
]
DISCLOSURE = re.compile(r"(広告|PR|プロモーション|アフィリエイト)")
RUBRIC_MAX = {"accuracy": 25, "source_reliability": 20, "usefulness": 20, "originality": 15,
              "writing": 10, "seo": 5, "monetization": 5}


_MONTHS = {m: i for i, names in enumerate([
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",),
    ("june", "jun"), ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"),
    ("october", "oct"), ("november", "nov"), ("december", "dec")], start=1) for m in names}
_MON = r"(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?"


def english_dates_to_ja(text: str) -> str:
    """英語の資料に書かれた日付を、記事で使う日本語の書き方に直して並べる（照合用）。
    例: "December 17, 2026" → "2026年12月17日" / "Nov 13" → "11月13日" / "2026-12-17" → "2026年12月17日"
    """
    out = []
    for m in re.finditer(_MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", text, re.IGNORECASE):
        mon, day, year = _MONTHS[m.group(1).lower()], int(m.group(2)), m.group(3)
        out.append(f"{year}年{mon}月{day}日" if year else f"{mon}月{day}日")
    for m in re.finditer(r"(\d{1,2})\s+" + _MON + r"(?:,?\s+(\d{4}))?", text, re.IGNORECASE):
        day, mon, year = int(m.group(1)), _MONTHS[m.group(2).lower()], m.group(3)
        out.append(f"{year}年{mon}月{day}日" if year else f"{mon}月{day}日")
    for m in re.finditer(_MON + r",?\s+(\d{4})", text, re.IGNORECASE):
        out.append(f"{m.group(2)}年{_MONTHS[m.group(1).lower()]}月")
    for m in re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text):
        out.append(f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日")
    return "\n".join(out)


def source_date_text(sources: list[dict]) -> str:
    """資料の公開日を、記事で使われる書き方（2026年12月18日 など）にして返す。
    フィードの時刻は協定世界時のことが多いため、日本時間に直した日付も含める。"""
    from datetime import datetime, timedelta, timezone
    out = []
    for src in sources:
        raw = src.get("published_at")
        if not raw and src.get("source_id") == "guide":
            # ガイド記事は公開日の無い公式ページが材料。「〇年〇月時点」の根拠として取得日を使う
            raw = src.get("fetched_at")
        if not raw:
            continue
        try:
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        variants = [dt]  # 同じ時刻は set だと1つにまとめられてしまうため list にする
        if dt.tzinfo:
            variants.append(dt.astimezone(timezone(timedelta(hours=9))))
        for d in variants:
            out.append(f"{d.year}年{d.month}月{d.day}日")
    return "\n".join(out)


def final_gate(body: str, src_urls: set[str], affiliate_urls: set[str], site_url: str) -> list[str]:
    """SEO・収益化リンクを追加した『公開直前の本文』を機械的に再検査する（AIは使わない）。"""
    site = (site_url or "").rstrip("/")
    blockers = []
    urls = {u.rstrip(".,") for u in URL_RE.findall(body)}
    for u in urls:
        if u in src_urls or u in affiliate_urls or (site and u.startswith(site + "/")):
            continue
        blockers.append(f"未承認のURL: {u}")
    if urls & affiliate_urls and not DISCLOSURE.search(body[:400]):
        blockers.append("広告表記が冒頭にありません")
    if detect_injection(body):
        blockers.append("指示文の混入")
    return blockers


@dataclass
class QualityResult:
    passed: bool
    score: float
    blockers: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    scores: dict = field(default_factory=dict)
    mechanical: dict = field(default_factory=dict)
    unsupported: list = field(default_factory=list)   # AI審査が「根拠なし」とした主張（D35）

    def to_json(self) -> str:
        return json.dumps(self.__dict__, ensure_ascii=False)


class QualityChecker:
    def __init__(self, cfg: Config, llm: LLM | None, review_max_tokens: int | None = None):
        self.cfg, self.llm = cfg, llm
        self.review_max_tokens = review_max_tokens  # 長いガイド記事は審査結果も長くなる（D33）

    # ---------- 1) 機械的検証 ----------
    def mechanical(self, draft: Draft, sources: list[dict], past_bodies: list[str],
                   allowed_urls: set[str]) -> tuple[list[str], list[str], dict]:
        blockers: list[str] = []
        issues: list[str] = []
        body = draft.body
        full = f"{draft.title}\n{draft.meta}\n{body}\n{draft.social}"
        src_text = "\n".join(s["title"] + "\n" + s["body_text"] for s in sources)
        src_urls = {s["url"] for s in sources}
        info: dict = {}

        # 出典
        cited = {u.rstrip(".,") for u in URL_RE.findall(body)}
        if "## 出典" not in body:
            blockers.append("出典セクションがありません")
        if len(cited & src_urls) < min(len(src_urls), int(self.cfg.s("quality.min_sources", 2))):
            blockers.append("重要な主張の出典（取得済み資料のURL）が不足しています")
        # 許可されていないURL（捏造URL・不正なアフィリエイトリンク）
        bad = [u for u in cited if u not in src_urls and u not in allowed_urls]
        if bad:
            blockers.append(f"資料・承認済みリンク以外のURLがあります: {bad[:3]}")
        info["cited_urls"] = sorted(cited)

        # 数値の裏付け
        art_nums = numbers_with_units(body)
        src_nums = numbers_with_units(src_text + "\n" + english_dates_to_ja(src_text) + "\n" + source_date_text(sources))
        unverified = sorted(n for n in art_nums if n not in src_nums)
        info["unverified_numbers"] = unverified
        if unverified:
            blockers.append(f"資料で確認できない数値があります: {unverified[:5]}")

        # 架空体験・誇大・個人情報・指示混入
        for pats, label in ((FABRICATED_EXPERIENCE, "架空の体験談の疑い"), (EXAGGERATION, "誇大表現"),
                            (PII, "個人情報の疑い")):
            hits = [m.group(0) for p in pats for m in re.finditer(p, full)]
            if hits:
                blockers.append(f"{label}: {hits[:3]}")
        if detect_injection(full):
            blockers.append("外部サイト由来の指示文が混入している疑い")
        cl = [m.group(0) for p in AI_CLICHES for m in [re.search(p, body)] if m]
        if cl:
            issues.append(f"AIらしい定型表現を削除: {cl}")

        # 広告表記
        if any(u in allowed_urls for u in cited) and not DISCLOSURE.search(body[:400]):
            blockers.append("アフィリエイトリンクがあるのに冒頭に広告表記がありません")

        # 著作権（長い連続一致）
        # 出典欄と、資料の題名をそのまま示した部分は転載チェックの対象外（題名の明記は当然のため）
        copy_body = body.split("## 出典", 1)[0]
        for src in sources:
            copy_body = copy_body.replace(src["title"], "")
        copy_src = "\n".join(src["body_text"].replace(src["title"], "") for src in sources)
        run = longest_common_run(copy_body, copy_src, int(self.cfg.s("quality.verbatim_run_chars", 60)))
        info["longest_verbatim_run"] = run
        if run:
            blockers.append(f"資料と{run}文字連続で一致する箇所があります（転載の疑い）")

        # 過去記事との重複
        sh = shingles(body)
        dup = max((jaccard(sh, shingles(p)) for p in past_bodies), default=0.0)
        info["max_dup_jaccard"] = round(dup, 3)
        if dup >= float(self.cfg.s("quality.dup_jaccard_block", 0.45)):
            blockers.append(f"過去記事との重複が大きい（類似度 {dup:.2f}）")

        # 分量・構成
        n = len(re.sub(r"\s", "", body))
        info["chars"] = n
        min_c = int(self.cfg.s("quality.min_chars", 1800))
        if n < min_c * 0.8:
            blockers.append(f"本文が短すぎます（{n}字 / 目安{min_c}字以上）。情報不足の可能性")
        elif n < min_c:
            issues.append(f"本文がやや短いです（{n}字）")
        if n > int(self.cfg.s("quality.max_chars", 7000)) * 1.3:
            issues.append(f"本文が長すぎます（{n}字）")
        if len(draft.title) > 40:
            issues.append("タイトルが長すぎます（40字以内）")
        if not (60 <= len(draft.meta) <= 160):
            issues.append("メタディスクリプションは80〜120字程度にしてください")
        return blockers, issues, info

    # ---------- 2) 独立AI審査 ----------
    def ai_review(self, draft: Draft, materials: str, article_id: int | None) -> dict:
        prompt = load_prompt(self.cfg, "reviewer", article=draft.as_text(), materials=materials)
        system = "あなたは独立した厳格なファクトチェッカーです。JSONのみ出力します。"
        base = int(self.review_max_tokens or self.cfg.s("models.max_output_tokens.reviewer", 2500))
        raw = self.llm.complete("reviewer", "reviewer", system, prompt, max_tokens=base, article_id=article_id)
        try:
            return extract_json(raw)
        except (ValueError, json.JSONDecodeError):
            # 審査結果が途中で切れた・形式が崩れた: 上限を広げ、短く書くよう求めて1回だけやり直す
            raw = self.llm.complete(
                "reviewer", "reviewer", system,
                prompt + "\n\n前回の出力はJSONとして読めませんでした。各リスト最大5件・1件60字以内で、JSONだけを出力してください。",
                max_tokens=base * 2, article_id=article_id)
            return extract_json(raw)

    def check(self, draft: Draft, sources: list[dict], materials: str, past_bodies: list[str],
              allowed_urls: set[str], article_id: int | None = None) -> QualityResult:
        blockers, issues, info = self.mechanical(draft, sources, past_bodies, allowed_urls)
        if blockers and any("指示文" in b or "個人情報" in b for b in blockers):
            # 重大な問題はAI審査に回さず即不合格（費用節約）
            return QualityResult(False, 0, blockers, issues, {}, info)
        try:
            rv = self.ai_review(draft, materials, article_id)
        except (ValueError, json.JSONDecodeError):
            return QualityResult(False, 0, blockers + ["AI審査結果を解析できませんでした"], issues, {}, info)

        scores = {k: max(0, min(RUBRIC_MAX[k], float(rv.get("scores", {}).get(k, 0)))) for k in RUBRIC_MAX}
        score = sum(scores.values())
        for key, label in (("unsupported_claims", "出典で確認できない主張"), ("factual_errors", "事実誤認")):
            vals = [v for v in rv.get(key, []) if v]
            if vals:
                blockers.append(f"{label}: {vals[:3]}")
        if rv.get("fabricated_experience"):
            blockers.append("AI審査: 架空の体験談の疑い")
        if rv.get("copyright_risk"):
            blockers.append("AI審査: 著作権侵害の疑い")
        if rv.get("exaggeration"):
            issues.append(f"誇張の可能性: {rv['exaggeration'][:3]}")
        issues += [i for i in rv.get("issues", []) if i]
        passed = not blockers and score >= float(self.cfg.s("quality.pass_score", 90))
        return QualityResult(passed, score, blockers, issues, scores, info,
                             [v for v in rv.get("unsupported_claims", []) if v])


_SENT_SPLIT = re.compile(r"(?<=[。！？])")


def _claim_phrases(claim: str) -> list[str]:
    """審査コメントから、記事中の文を探すための引用部分（「…」）を取り出す。"""
    quoted = [q.strip("。") for q in re.findall(r"「([^「」]{6,})」", str(claim))]
    # 審査コメントは語尾を言い換えて引用することがあるため、引用の前7割（10字以上）でも探す
    return quoted + [q[:max(10, int(len(q) * 0.7))] for q in quoted if len(q) >= 14]


def remove_unsupported_sentences(body: str, claims: list) -> tuple[str, int]:
    """根拠なしとされた主張を含む文だけを本文から取り除く（出典・見出し・表は触らない）。D35"""
    phrases = [p for c in claims for p in _claim_phrases(c)]
    if not phrases:
        return body, 0
    out, removed, in_sources = [], 0, False
    for line in body.split("\n"):
        st = line.strip()
        if st.startswith("#"):
            in_sources = "出典" in st
            out.append(line)
            continue
        if in_sources or st.startswith("|") or not st:
            out.append(line)
            continue
        prefix = re.match(r"^\s*(?:[-*]|\d+\.)\s+", line)
        head = prefix.group(0) if prefix else ""
        sents = [x for x in _SENT_SPLIT.split(line[len(head):]) if x]
        keep = [x for x in sents if not any(p in x for p in phrases)]
        if len(keep) == len(sents):
            out.append(line)
            continue
        removed += len(sents) - len(keep)
        rest = "".join(keep).strip()
        if rest:
            out.append(head + rest)
    return "\n".join(out), removed
