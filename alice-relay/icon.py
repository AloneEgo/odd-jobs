#!/usr/bin/env python3
"""Иконка навыка alice-relay: белый речевой пузырь с тремя точками на фиолетовом
градиенте (Pillow, суперсэмплинг 4x).

    python icon.py            # -> icon.png (512x512) и icon_224.png (224x224)
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = 512
SS = 4
N = OUT * SS

TOP = (108, 86, 255)      # #6C56FF
BOTTOM = (36, 24, 148)    # #241894
DOT = (86, 62, 224, 255)  # #563EE0


def gradient(size: int) -> Image.Image:
    col = Image.new("RGB", (1, size))
    px = col.load()
    for y in range(size):
        t = y / (size - 1)
        px[0, y] = tuple(int(round(TOP[i] + (BOTTOM[i] - TOP[i]) * t)) for i in range(3))
    return col.resize((size, size))


def main() -> None:
    here = Path(__file__).resolve().parent
    img = gradient(N).convert("RGBA")

    # мягкие блики: светлый сверху-слева, тёмный снизу-справа
    blob = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(blob)
    d.ellipse((-N * 0.30, -N * 0.40, N * 0.80, N * 0.60), fill=(255, 255, 255, 26))
    d.ellipse((N * 0.45, N * 0.55, N * 1.35, N * 1.45), fill=(0, 0, 0, 46))
    img.alpha_composite(blob.filter(ImageFilter.GaussianBlur(int(N * 0.05))))

    # пузырь и хвостик
    radius = int(N * 0.16)
    bx0, by0, bx1, by1 = N * 0.185, N * 0.235, N * 0.815, N * 0.675
    tail = [(N * 0.395, by1 - 4), (N * 0.362, N * 0.840), (N * 0.565, by1 - 4)]

    # тень под пузырём
    shadow = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    dy = N * 0.03
    sd.rounded_rectangle((bx0, by0 + dy, bx1, by1 + dy), radius=radius, fill=(12, 6, 70, 130))
    sd.polygon([(x, y + dy) for x, y in tail], fill=(12, 6, 70, 130))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(int(N * 0.022))))

    # белый пузырь
    bubble = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bubble)
    bd.rounded_rectangle((bx0, by0, bx1, by1), radius=radius, fill=(255, 255, 255, 255))
    bd.polygon(tail, fill=(255, 255, 255, 255))
    img.alpha_composite(bubble)

    # три точки
    dots = ImageDraw.Draw(img)
    cy = (by0 + by1) / 2 - N * 0.012
    rr = N * 0.042
    for cx in (N * 0.36, N * 0.50, N * 0.64):
        dots.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=DOT)

    # скруглённые углы
    mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, N - 1, N - 1), radius=int(N * 0.22), fill=255)
    img.putalpha(mask)

    out = img.resize((OUT, OUT), Image.LANCZOS)
    out.save(here / "icon.png", optimize=True)
    out.resize((224, 224), Image.LANCZOS).save(here / "icon_224.png", optimize=True)
    print("saved", here / "icon.png", out.size)


if __name__ == "__main__":
    main()
