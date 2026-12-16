"""テキスト処理の共通関数（重複判定・数値抽出・Markdown変換など）。"""
from __future__ import annotations

import html
import re
import unicodedata

URL_RE = re.compile(r"https?://[^\s)\]>\"'、。]+")
# 単位付きの数値（料金・割合・人数・日付など）を抽出
NUM_RE = re.compile(
    r"(\d[\d,，.]*)\s*(%|％|円|ドル|万|億|人|社|件|倍|GB|TB|MB|時間|分|秒|日|か月|ヶ月|カ月|月|年|ドル/月|USD|トークン)"
)


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def shingles(text: str, n: int = 5) -> set[str]:
    t = re.sub(r"\s+", "", norm(text))
    return {t[i:i + n] for i in range(max(0, len(t) - n + 1))}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def similarity(a: str, b: str) -> float:
    return jaccard(shingles(a, 2), shingles(b, 2))


def numbers_with_units(text: str) -> set[str]:
    out = set()
    for num, unit in NUM_RE.findall(norm(text)):
        num = num.replace(",", "").replace("，", "")
        out.add(f"{num}{unit.replace('％', '%')}")
    return out


def longest_common_run(a: str, b: str, min_len: int) -> int:
    """a と b で連続して一致する最長の長さ（min_len 以上を探す簡易版）。"""
    a, b = re.sub(r"\s+", "", a), re.sub(r"\s+", "", b)
    if len(a) < min_len or len(b) < min_len:
        return 0
    grams = {b[i:i + min_len] for i in range(len(b) - min_len + 1)}
    best = 0
    i = 0
    while i <= len(a) - min_len:
        if a[i:i + min_len] in grams:
            j = i + min_len
            while j < len(a) and a[i:j + 1] in b:
                j += 1
            best = max(best, j - i)
            i = j
        else:
            i += 1
    return best


# ---------------- Markdown → HTML（記事で使う範囲のみ） ----------------

def _inline(s: str) -> str:
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
               lambda m: f'<a href="{m.group(2)}" rel="noopener">{m.group(1)}</a>', s)
    s = re.sub(r"(?<![\"'>=])(https?://[^\s<]+)", r'<a href="\1" rel="noopener">\1</a>', s)
    return s


def md_to_html(md: str) -> str:
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("<!--") and line.strip().endswith("-->"):
            out.append(line.strip())
            i += 1
            continue
        if not line.strip():
            i += 1
            continue
        m = re.match(r"^(#{2,4})\s+(.*)", line)
        if m:
            lv = len(m.group(1))
            out.append(f"<h{lv}>{_inline(m.group(2).strip())}</h{lv}>")
            i += 1
            continue
        if line.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i].strip().strip("|"))
                i += 1
            cells = [[c.strip() for c in r.split("|")] for r in rows if not re.match(r"^[\s:\-|]+$", r)]
            if cells:
                head, body = cells[0], cells[1:]
                t = "<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead><tbody>"
                for r in body:
                    t += "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>"
                out.append(t + "</tbody></table>")
            continue
        if re.match(r"^\s*([-*]|\d+\.)\s+", line):
            ordered = bool(re.match(r"^\s*\d+\.", line))
            tag = "ol" if ordered else "ul"
            items = []
            while i < len(lines) and re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i]))
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + f"</{tag}>")
            continue
        if line.startswith(">"):
            out.append(f"<blockquote>{_inline(line.lstrip('> '))}</blockquote>")
            i += 1
            continue
        para = []
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{2,4}\s|\||\s*([-*]|\d+\.)\s|>|<!--)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + "<br>".join(_inline(p) for p in para) + "</p>")
    return "\n".join(out)
