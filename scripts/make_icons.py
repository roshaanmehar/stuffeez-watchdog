"""Draw the staff app's icons into chatwatch/static/. Needs Pillow (dev only):

    python -m pip install pillow && python scripts/make_icons.py

A white speech bubble with a clock hand on the shop's green; the badge is the
same bubble in white on transparent, which Android shows in the status bar.
"""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "chatwatch" / "static"
GREEN = (15, 81, 50, 255)
WHITE = (255, 255, 255, 255)


def bubble(draw: ImageDraw.ImageDraw, size: int, scale: float, fill, hand) -> None:
    c = size / 2
    r = size * 0.30 * scale
    draw.ellipse([c - r, c - r * 1.02, c + r, c + r * 0.98], fill=fill)
    # the bubble's tail, bottom left
    draw.polygon([(c - r * 0.55, c + r * 0.70), (c - r * 0.95, c + r * 1.15), (c - r * 0.10, c + r * 0.93)], fill=fill)
    if hand:
        w = max(2, int(size * 0.035 * scale))
        draw.line([(c, c), (c, c - r * 0.55)], fill=hand, width=w)
        draw.line([(c, c), (c + r * 0.42, c + r * 0.05)], fill=hand, width=w)
        d = w * 0.9
        draw.ellipse([c - d, c - d, c + d, c + d], fill=hand)


def icon(size: int, scale: float, rounded: bool) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if rounded:
        draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=int(size * 0.22), fill=GREEN)
    else:
        draw.rectangle([0, 0, size, size], fill=GREEN)
    bubble(draw, size, scale, WHITE, GREEN)
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    icon(192, 1.0, True).save(OUT / "icon-192.png")
    icon(512, 1.0, True).save(OUT / "icon-512.png")
    icon(512, 0.8, False).save(OUT / "icon-maskable-512.png")  # safe zone for masks
    icon(180, 1.0, False).save(OUT / "apple-touch-icon.png")  # iOS rounds it itself
    badge = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
    bubble(ImageDraw.Draw(badge), 96, 1.3, WHITE, (0, 0, 0, 0))
    badge.save(OUT / "badge-96.png")
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
