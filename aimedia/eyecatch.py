"""アイキャッチ画像（記事の顔になる1枚）を自動で作る。

- 大きさは 1200×630（SNS・検索で推奨されることの多い 1.91:1）
- 濃い背景＋白い文字で、スマートフォンの小さな表示でも読みやすくする
- 他社の写真・ロゴは使わない（著作権・商標の心配がない）。画像AIも使わない（費用0円）
- 日本語フォント（Noto Sans CJK）が無い環境では作らずにスキップする（文字化けした画像を出さない）
"""
from __future__ import annotations

import io
import os
from pathlib import Path

WIDTH, HEIGHT = 1200, 630
WHITE = (255, 255, 255)
SUB = (214, 224, 235)
ACCENT = (255, 181, 71)  # 琥珀色（朝の光）。濃い背景の上でもはっきり見える

# カテゴリごとの背景色。どれも白い文字とのコントラスト比が 7:1 以上になる濃い色
PALETTE = {
    "AIツール更新": (30, 58, 95),       # 紺
    "業務SaaS更新": (15, 76, 92),       # 深い青緑
    "使い方テンプレート": (38, 84, 56),  # 深緑
    "比較・選び方": (84, 44, 104),       # 深い紫
    "ルール・ガイドライン": (110, 40, 40),  # えんじ
}
DEFAULT_BG = PALETTE["AIツール更新"]

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Bold.otf",
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
]
NO_LINE_START = set("、。，．・：；？！ー）」』】〉》〕」’”)]}")


def find_font() -> str | None:
    env = os.environ.get("AIMEDIA_FONT")
    if env and Path(env).exists():
        return env
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return p
    return None


def wrap(text: str, font, max_width: int) -> list[str]:
    """日本語を1文字ずつ詰めて折り返す。句読点などが行頭に来ないようにする。"""
    lines, cur = [], ""
    for ch in text:
        if font.getlength(cur + ch) <= max_width or not cur:
            cur += ch
            continue
        if ch in NO_LINE_START:  # 行頭禁則: 前の行に入れる
            cur += ch
            continue
        lines.append(cur)
        cur = ch
    if cur:
        lines.append(cur)
    return lines


def render(title: str, category: str = "", media_name: str = "けさのAI実務便",
           tagline: str = "毎朝7時、AIと業務ツールの実務アップデート") -> bytes | None:
    """PNG のバイト列を返す。フォントが無い場合は None。"""
    font_path = find_font()
    if not font_path:
        return None
    from PIL import Image, ImageDraw, ImageFont

    bg = PALETTE.get(category, DEFAULT_BG)
    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    d = ImageDraw.Draw(img)
    left, right = 96, WIDTH - 96
    d.rectangle([0, 0, 24, HEIGHT], fill=ACCENT)  # 左端の帯

    # カテゴリ（左上）
    if category:
        f_cat = ImageFont.truetype(font_path, 30, index=0)
        w = int(f_cat.getlength(category))
        d.rounded_rectangle([left, 64, left + w + 40, 64 + 52], radius=26, fill=ACCENT)
        d.text((left + 20, 64 + 26), category, font=f_cat, fill=bg, anchor="lm")

    # タイトル（中央。最大3行に収まるまで文字を小さくする）
    area_top, area_bottom = 150, HEIGHT - 150
    lines, f_title, size = [], None, 68
    while size >= 44:
        f_title = ImageFont.truetype(font_path, size, index=0)
        lines = wrap(title, f_title, right - left)
        if len(lines) <= 3:
            break
        size -= 4
    if len(lines) > 3:  # それでも長ければ3行目を省略
        lines = lines[:3]
        while f_title.getlength(lines[2] + "…") > right - left and lines[2]:
            lines[2] = lines[2][:-1]
        lines[2] += "…"
    elif len(lines) > 1:
        # 行の長さをそろえる（最後の行に1〜2文字だけ残るのを防ぐ）。同じ行数に収まる最小の幅を探す
        lo, hi = (right - left) // 2, right - left
        while lo < hi:
            mid = (lo + hi) // 2
            if len(wrap(title, f_title, mid)) <= len(lines):
                hi = mid
            else:
                lo = mid + 1
        lines = wrap(title, f_title, lo)
    line_h = int(size * 1.45)
    y = area_top + (area_bottom - area_top - line_h * len(lines)) // 2
    for ln in lines:
        d.text((left, y), ln, font=f_title, fill=WHITE)
        y += line_h

    # メディア名（左下）
    f_brand = ImageFont.truetype(font_path, 36, index=0)
    f_sub = ImageFont.truetype(font_path, 24, index=0)
    d.line([left, HEIGHT - 128, right, HEIGHT - 128], fill=SUB, width=2)
    d.text((left, HEIGHT - 76), media_name, font=f_brand, fill=WHITE, anchor="lm")
    d.text((right, HEIGHT - 76), tagline, font=f_sub, fill=SUB, anchor="rm")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
