#!/usr/bin/env python3
"""Иконка навыка alice-relay: телефонистка в гарнитуре передаёт сообщение.

Белая фигура (голова, плечи) в жёлтой гарнитуре с микрофоном; сверху справа —
речевой пузырь с тремя точками. Pillow, суперсэмплинг 4x.

    python icon.py            # -> icon.png (512x512) и icon_224.png (224x224)
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = 512
SS = 4
N = OUT * SS
K = N / 512.0

TOP = (108, 86, 255)       # #6C56FF
BOTTOM = (36, 24, 148)     # #241894
ACCENT = (255, 209, 102)   # #FFD166 — гарнитура
DOT = (86, 62, 224)        # #563EE0 — точки в пузыре
WHITE = (255, 255, 255)


def px(v: float) -> float:
    return v * K


def gradient(size: int) -> Image.Image:
    col = Image.new("RGB", (1, size))
    p = col.load()
    for y in range(size):
        t = y / (size - 1)
        p[0, y] = tuple(int(round(TOP[i] + (BOTTOM[i] - TOP[i]) * t)) for i in range(3))
    return col.resize((size, size))


def main() -> None:
    here = Path(__file__).resolve().parent
    img = gradient(N).convert("RGBA")

    # мягкий блик и затемнение угла
    blob = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(blob)
    d.ellipse((px(-150), px(-200), px(400), px(300)), fill=(255, 255, 255, 24))
    d.ellipse((px(230), px(280), px(700), px(760)), fill=(0, 0, 0, 44))
    img.alpha_composite(blob.filter(ImageFilter.GaussianBlur(int(px(26)))))

    # светлый ореол за фигурой
    halo = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse((px(66), px(96), px(446), px(476)), fill=(255, 255, 255, 26))
    img.alpha_composite(halo)

    # --- фигура телефонистки (белая) ---
    fig = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fig)
    fd.ellipse((px(134), px(314), px(378), px(700)), fill=WHITE + (255,))   # плечи
    fd.ellipse((px(200), px(192), px(312), px(304)), fill=WHITE + (255,))   # голова

    # --- гарнитура (жёлтая) ---
    hd = ImageDraw.Draw(fig)
    # ободок вокруг головы
    arc_box = (px(186), px(160), px(326), px(330))
    hd.arc(arc_box, start=180, end=360, fill=ACCENT + (255,), width=int(px(15)))
    # чашки
    hd.rounded_rectangle((px(176), px(224), px(212), px(304)), radius=int(px(16)), fill=ACCENT + (255,))
    hd.rounded_rectangle((px(300), px(224), px(336), px(304)), radius=int(px(16)), fill=ACCENT + (255,))
    # микрофон: дужка от правой чашки ко рту и капсула
    hd.line([(px(320), px(296)), (px(296), px(314))], fill=ACCENT + (255,), width=int(px(11)))
    hd.ellipse((px(270), px(298), px(302), px(322)), fill=ACCENT + (255,))

    # тень под фигурой
    shadow = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse((px(160), px(700), px(352), px(760)), fill=(8, 4, 60, 0))
    img.alpha_composite(shadow)

    # --- пузырь сообщения ---
    b = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    bd = ImageDraw.Draw(b)
    bd.rounded_rectangle((px(330), px(92), px(462), px(176)), radius=int(px(28)), fill=WHITE + (255,))
    bd.polygon([(px(356), px(170)), (px(344), px(210)), (px(398), px(170))], fill=WHITE + (255,))
    for cx in (366, 396, 426):
        bd.ellipse((px(cx - 9), px(125), px(cx + 9), px(143)), fill=DOT + (255,))

    # фигура и пузырь поверх фона
    img.alpha_composite(fig)
    img.alpha_composite(b)

    # скруглённые углы
    mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, N - 1, N - 1), radius=int(px(112)), fill=255)
    img.putalpha(mask)

    out = img.resize((OUT, OUT), Image.LANCZOS)
    out.save(here / "icon.png", optimize=True)
    out.resize((224, 224), Image.LANCZOS).save(here / "icon_224.png", optimize=True)
    print("saved", here / "icon.png", out.size)


if __name__ == "__main__":
    main()
