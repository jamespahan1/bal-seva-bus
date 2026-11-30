"""Generate the PWA icons (a simple bus mark in the app's navy/green). Replace with the real logo later:
put a square PNG at balseva/static/icons/source.png and re-run this script."""
import os
import sys

from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(__file__), "..", "balseva", "static", "icons")
BLUE_TOP, BLUE_BOTTOM, WHITE = (58, 139, 255), (0, 82, 199), (255, 255, 255)
PORCELAIN = (233, 238, 245)


def _gradient(size):
    img = Image.new("RGBA", (size, size))
    d = ImageDraw.Draw(img)
    for y in range(size):
        t = y / max(1, size - 1)
        d.line([(0, y), (size, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(BLUE_TOP, BLUE_BOTTOM)) + (255,))
    return img


def bus_mark(size, padding=0.0, rounded=True):
    """Porcelain Light app icon: blue gradient tile with a white bus (like the in-app brand mark).
    padding > 0 keeps the bus inside the maskable safe zone; rounded=False fills the square (maskable/iOS)."""
    tile = _gradient(size)
    if rounded:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=int(size * 0.22), fill=255)
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        img.paste(tile, (0, 0), mask)
    else:
        img = tile
    d = ImageDraw.Draw(img)
    s = size * (1 - 2 * padding)
    o = size * padding
    u = s / 100.0
    P = lambda x, y: (o + x * u, o + y * u)  # noqa: E731
    d.rounded_rectangle([P(24, 20), P(76, 74)], radius=11 * u, fill=WHITE)
    d.rounded_rectangle([P(30, 28), P(70, 48)], radius=4 * u, fill=BLUE_BOTTOM)
    d.ellipse([P(31, 57), P(40, 66)], fill=BLUE_BOTTOM)
    d.ellipse([P(60, 57), P(69, 66)], fill=BLUE_BOTTOM)
    d.rounded_rectangle([P(29, 74), P(38, 82)], radius=2 * u, fill=WHITE)
    d.rounded_rectangle([P(62, 74), P(71, 82)], radius=2 * u, fill=WHITE)
    return img


def main():
    os.makedirs(OUT, exist_ok=True)
    src = os.path.join(OUT, "source.png")
    for name, size, pad, rounded in [("icon-192.png", 192, 0.06, True), ("icon-512.png", 512, 0.06, True),
                                     ("maskable-512.png", 512, 0.18, False), ("apple-touch-icon.png", 180, 0.10, False),
                                     ("favicon-32.png", 32, 0.0, True), ("badge-72.png", 72, 0.0, True)]:
        if os.path.exists(src):
            img = Image.open(src).convert("RGBA").resize((size, size))
        else:
            img = bus_mark(size, pad, rounded)
        img.save(os.path.join(OUT, name), optimize=True)
    print("icons written to", os.path.abspath(OUT), file=sys.stderr)


if __name__ == "__main__":
    main()
