"""Generate the PWA icons (a simple bus mark in the app's navy/green). Replace with the real logo later:
put a square PNG at balseva/static/icons/source.png and re-run this script."""
import os
import sys

from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(__file__), "..", "balseva", "static", "icons")
NAVY, GREEN, LIGHT = (7, 12, 22), (25, 195, 125), (232, 255, 244)


def bus_mark(size, padding=0.0):
    img = Image.new("RGBA", (size, size), NAVY + (255,))
    d = ImageDraw.Draw(img)
    s = size * (1 - 2 * padding)
    o = size * padding
    u = s / 100.0
    P = lambda x, y: (o + x * u, o + y * u)  # noqa: E731
    d.rounded_rectangle([P(20, 18), P(80, 78)], radius=12 * u, fill=GREEN)
    d.rounded_rectangle([P(27, 27), P(73, 50)], radius=4 * u, fill=NAVY)
    d.line([P(50, 27), P(50, 50)], fill=GREEN, width=max(1, int(3 * u)))
    d.ellipse([P(28, 59), P(38, 69)], fill=NAVY)
    d.ellipse([P(62, 59), P(72, 69)], fill=NAVY)
    d.rectangle([P(26, 78), P(36, 86)], fill=GREEN)
    d.rectangle([P(64, 78), P(74, 86)], fill=GREEN)
    d.rectangle([P(40, 21), P(60, 24)], fill=LIGHT)
    return img


def main():
    os.makedirs(OUT, exist_ok=True)
    src = os.path.join(OUT, "source.png")
    for name, size, pad in [("icon-192.png", 192, 0.04), ("icon-512.png", 512, 0.04), ("maskable-512.png", 512, 0.16),
                            ("apple-touch-icon.png", 180, 0.08), ("favicon-32.png", 32, 0.0), ("badge-72.png", 72, 0.0)]:
        if os.path.exists(src):
            img = Image.open(src).convert("RGBA").resize((size, size))
        else:
            img = bus_mark(size, pad)
        img.save(os.path.join(OUT, name), optimize=True)
    print("icons written to", os.path.abspath(OUT), file=sys.stderr)


if __name__ == "__main__":
    main()
