"""Generate the browser-tab and home-screen icons: a yellow school bus with black stripes (side view).

One list of shapes per drawing is rendered two ways: as SVG (favicon.svg, bus.svg) and, supersampled with
Pillow, as PNG/ICO. Two drawings:
  * DETAIL: the full bus (four windows, door, two stripes, bumper, lights) for 48 px and up.
  * TAB: a simplified bus on a 32-unit pixel grid (three windows, windscreen, two thick stripes, big wheels)
    so it stays crisp at 16 and 32 px in a browser tab.
Home-screen icons put the detailed bus on a dark smoked-glass tile; the maskable icon keeps the bus inside
the 80 % safe circle. Run:  python scripts/make_icons.py   (writes balseva/static/icons/)."""
import io
import os
import struct
import sys

from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(__file__), "..", "balseva", "static", "icons")

YELLOW = "#F7B500"       # School Bus palette --primary
YELLOW_HI = "#FFC629"    # --btn-primary-top, roof highlight
INK = "#17140D"          # stripes, bumper, tyres (--text)
GLASS = "#2B2F36"        # windows: smoked glass
GLASS_HI = "#4A515C"     # window reflection
ARCH = "#5C4500"         # wheel arch shadow
HUB = "#C9CDD3"
LAMP = "#FFF4CC"
TAIL = "#D93A2B"
TILE_TOP, TILE_BOTTOM = "#3B3831", "#1F1D18"   # smoked-glass tile for home-screen icons

# Shapes: ("rect", x0, y0, x1, y1, radius, colour) | ("poly", [(x, y), ...], colour) | ("circle", cx, cy, r, colour)
#         | ("arch", cx, cy, r, colour): upper half-disc
# DETAIL bus: 100 units wide, 4..62 tall, facing right (front at x = 100).
DETAIL_BOX = (0, 4, 100, 62)
DETAIL = [
    ("rect", 0, 4, 100, 52, 7, YELLOW),
    ("rect", 3, 4, 97, 8, 2, YELLOW_HI),                     # roof highlight
    ("rect", 0, 30, 100, 33.5, 0, INK),                      # stripe 1
    ("rect", 0, 37, 100, 40.5, 0, INK),                      # stripe 2
    ("rect", 0, 45, 100, 52, 5, INK),                        # bumper / skirt
    ("rect", 0, 45, 100, 47, 0, INK),
    ("rect", 5, 11, 19.5, 26, 2, GLASS),                     # passenger windows
    ("rect", 22.5, 11, 37, 26, 2, GLASS),
    ("rect", 40, 11, 54.5, 26, 2, GLASS),
    ("rect", 57.5, 11, 72, 26, 2, GLASS),
    ("poly", [(6.5, 24), (12, 12.5), (15, 12.5), (9.5, 24)], GLASS_HI),
    ("poly", [(24, 24), (29.5, 12.5), (32.5, 12.5), (27, 24)], GLASS_HI),
    ("poly", [(41.5, 24), (47, 12.5), (50, 12.5), (44.5, 24)], GLASS_HI),
    ("poly", [(59, 24), (64.5, 12.5), (67.5, 12.5), (62, 24)], GLASS_HI),
    ("rect", 75, 11, 84, 45, 1.5, GLASS),                    # door
    ("rect", 79, 11, 80, 45, 0, INK),
    ("rect", 87, 11, 97, 28, 2.5, GLASS),                    # windscreen
    ("poly", [(88.5, 26), (92, 12.5), (94.5, 12.5), (91, 26)], GLASS_HI),
    ("rect", 96, 42, 100, 46, 1, LAMP),                      # headlight
    ("rect", 0, 42, 3, 46, 1, TAIL),                         # tail light
    ("arch", 22, 52, 11.5, ARCH),                            # wheel arches (upper half only)
    ("arch", 80, 52, 11.5, ARCH),
    ("circle", 22, 52, 9, INK),
    ("circle", 80, 52, 9, INK),
    ("circle", 22, 52, 4, HUB),
    ("circle", 80, 52, 4, HUB),
    ("circle", 22, 52, 1.5, INK),
    ("circle", 80, 52, 1.5, INK),
]

# TAB bus: 32-unit grid, whole units only so 16 px and 32 px renders land on pixel edges.
TAB_BOX = (0, 0, 32, 32)   # drawing spans y 4..28: centred
TAB = [
    ("rect", 0, 4, 32, 24, 4, YELLOW),
    ("rect", 2, 6, 8, 12, 1, GLASS),
    ("rect", 10, 6, 16, 12, 1, GLASS),
    ("rect", 18, 6, 23, 12, 1, GLASS),
    ("rect", 25, 6, 30, 13, 1, GLASS),                       # windscreen
    ("rect", 0, 14, 32, 16, 0, INK),                         # stripe 1
    ("rect", 0, 18, 32, 20, 0, INK),                         # stripe 2
    ("rect", 0, 22, 32, 24, 1, INK),                         # bumper
    ("circle", 8, 24, 4, INK),                               # wheels
    ("circle", 24, 24, 4, INK),
    ("circle", 8, 24, 1.5, HUB),
    ("circle", 24, 24, 1.5, HUB),
]


def _rgb(hexcol):
    h = hexcol.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def draw(img, shapes, scale, ox, oy, colour=None):
    """Draw shapes onto img at scale px/unit, offset (ox, oy) px. colour forces one fill (badge)."""
    d = ImageDraw.Draw(img)
    P = lambda x, y: (ox + x * scale, oy + y * scale)  # noqa: E731
    for s in shapes:
        col = colour(s[-1]) if callable(colour) else (colour or s[-1])
        if col is None:
            continue
        fill = (0, 0, 0, 0) if col == "clear" else _rgb(col)
        if s[0] == "rect":
            _, x0, y0, x1, y1, r, _c = s
            (a, b), (c, e) = P(x0, y0), P(x1, y1)
            if r:
                d.rounded_rectangle([a, b, c - 1, e - 1], radius=r * scale, fill=fill)
            else:
                d.rectangle([a, b, c - 1, e - 1], fill=fill)
        elif s[0] == "poly":
            d.polygon([P(x, y) for x, y in s[1]], fill=fill)
        elif s[0] == "arch":
            _, cx, cy, r, _c = s
            d.pieslice([P(cx - r, cy - r), P(cx + r, cy + r)], 180, 360, fill=fill)
        else:
            _, cx, cy, r, _c = s
            d.ellipse([P(cx - r, cy - r), P(cx + r, cy + r)], fill=fill)


def svg(shapes, box, size=None, background=""):
    x0, y0, x1, y1 = box
    parts = []
    for s in shapes:
        if s[0] == "rect":
            _, a, b, c, e, r, col = s
            rr = f' rx="{r:g}"' if r else ""
            parts.append(f'<rect x="{a:g}" y="{b:g}" width="{c - a:g}" height="{e - b:g}"{rr} fill="{col}"/>')
        elif s[0] == "arch":
            _, cx, cy, r, col = s
            parts.append(f'<path d="M{cx - r:g} {cy:g}a{r:g} {r:g} 0 0 1 {2 * r:g} 0z" fill="{col}"/>')
        elif s[0] == "poly":
            pts = " ".join(f"{x:g},{y:g}" for x, y in s[1])
            parts.append(f'<polygon points="{pts}" fill="{s[2]}"/>')
        else:
            _, cx, cy, r, col = s
            parts.append(f'<circle cx="{cx:g}" cy="{cy:g}" r="{r:g}" fill="{col}"/>')
    dims = f' width="{size}" height="{size}"' if size else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0:g} {y0:g} {x1 - x0:g} {y1 - y0:g}"{dims}>'
            f'{background}{"".join(parts)}</svg>\n')


def render(size, shapes, box, width_frac, background=None, rounded=None, colour=None, ss=8, centre_y=0.5):
    """Render shapes centred in a size x size image; the drawing's box spans width_frac of the width."""
    big = size * ss
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    if background:
        top, bottom = _rgb(background[0]), _rgb(background[1])
        d = ImageDraw.Draw(img)
        for y in range(big):
            t = y / (big - 1)
            d.line([(0, y), (big, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    x0, y0, x1, y1 = box
    scale = big * width_frac / (x1 - x0)
    ox = (big - (x1 - x0) * scale) / 2 - x0 * scale
    oy = big * centre_y - (y1 - y0) * scale / 2 - y0 * scale
    if background:  # soft ground shadow under the wheels
        sh = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ImageDraw.Draw(sh).ellipse([ox + 4 * scale, oy + 58 * scale, ox + 96 * scale, oy + 65 * scale],
                                   fill=(0, 0, 0, 110))
        img = Image.alpha_composite(img, sh)
    draw(img, shapes, scale, ox, oy, colour)
    if rounded:
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * rounded), fill=255)
        out = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        img = out
    return img.resize((size, size), Image.LANCZOS)


def tab_png(size):
    return render(size, TAB, TAB_BOX, 1.0, ss=16)


def write_ico(path, images):
    """ICO with PNG-compressed entries (one hand-made image per size)."""
    blobs = []
    for im in images:
        b = io.BytesIO()
        im.save(b, "PNG", optimize=True)
        blobs.append(b.getvalue())
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for im, blob in zip(images, blobs):
        w = im.width if im.width < 256 else 0
        entries += struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    with open(path, "wb") as f:
        f.write(head + entries + b"".join(blobs))


def tile_svg():
    """The home-screen tile as SVG (reference / design file, same layout as icon-512)."""
    bg = (f'<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{TILE_TOP}"/>'
          f'<stop offset="1" stop-color="{TILE_BOTTOM}"/></linearGradient></defs>'
          f'<rect x="-14" y="-17" width="128" height="128" rx="28" fill="url(#g)"/>'
          f'<ellipse cx="50" cy="61.5" rx="46" ry="3.5" fill="#000" fill-opacity=".43"/>')
    return svg(DETAIL, (-14, -17, 114, 111), background=bg)


def main():
    os.makedirs(OUT, exist_ok=True)
    tile = (TILE_TOP, TILE_BOTTOM)
    jobs = {
        "icon-192.png": render(192, DETAIL, DETAIL_BOX, 0.78, tile, rounded=0.22, centre_y=0.53),
        "icon-512.png": render(512, DETAIL, DETAIL_BOX, 0.78, tile, rounded=0.22, centre_y=0.53),
        # maskable: bus half-diagonal stays inside the 40 % safe radius
        "maskable-512.png": render(512, DETAIL, DETAIL_BOX, 0.68, tile, centre_y=0.52),
        # iOS: opaque full-bleed square (iOS rounds the corners itself)
        "apple-touch-icon.png": render(180, DETAIL, DETAIL_BOX, 0.76, tile, centre_y=0.53),
        # Android notification badge: monochrome silhouette (the system tints it)
        "badge-72.png": render(72, TAB, TAB_BOX, 1.0, ss=16, colour=lambda c: {
            YELLOW: "#FFFFFF", INK: "#FFFFFF", GLASS: "clear", HUB: "clear"}.get(c)),
    }
    for name, img in jobs.items():
        img.save(os.path.join(OUT, name), optimize=True)
    write_ico(os.path.join(OUT, "favicon.ico"), [tab_png(16), tab_png(32), tab_png(48)])
    with open(os.path.join(OUT, "favicon.svg"), "w") as f:
        f.write(svg(TAB, TAB_BOX))
    with open(os.path.join(OUT, "bus.svg"), "w") as f:
        f.write(svg(DETAIL, (-2, 0, 102, 64)))
    with open(os.path.join(OUT, "tile.svg"), "w") as f:
        f.write(tile_svg())
    print("icons written to", os.path.abspath(OUT), file=sys.stderr)


if __name__ == "__main__":
    main()
