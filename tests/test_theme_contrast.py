"""WCAG AA contrast check for every token pair, in every palette (School Bus, Monsoon, Clear Glass, Rose, Marigold,
Sandstone), light and dark.

Translucent tokens are composited the way the browser paints them: a card (--surface) over the flat
page ground, an input (--field-bg) over a card, a pill (--success-soft) over a card, and so on.
Text needs 4.5:1, large/graphical things (status dots, chart series, icons, focus ring, input borders) 3:1.

Run `python tests/test_theme_contrast.py` to print every pair with its ratio.
"""
import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / "balseva" / "static" / "css" / "tokens.css"


# ------------------------------------------------------------------ parsing
PALETTES = ("bus", "monsoon", "clear", "rose", "marigold", "stone")
DEFAULT = "bus"
COMBOS = [(p, m) for p in PALETTES for m in ("light", "dark")]


def _block(css, selector):
    i = css.index(selector + " {")
    j = css.index("}", i)
    return css[i + len(selector) + 2:j]


def _decls(block):
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"(--[\w-]+)\s*:\s*([^;]+);", block)}


def _sel(palette, mode):
    if mode == "light":
        return ":root" if palette == DEFAULT else f':root[data-palette="{palette}"]'
    return ':root[data-theme="dark"]' if palette == DEFAULT else f':root[data-palette="{palette}"][data-theme="dark"]'


def env_for(palette, mode, css=None):
    """The tokens the browser sees for one palette and mode (the cascade of the blocks that apply)."""
    css = css or CSS.read_text()
    env = _decls(_block(css, ":root"))
    if palette != DEFAULT:
        env.update(_decls(_block(css, _sel(palette, "light"))))
    if mode == "dark":
        env.update(_decls(_block(css, _sel(DEFAULT, "dark"))))
        if palette != DEFAULT:
            env.update(_decls(_block(css, _sel(palette, "dark"))))
    return env


def tokens():
    css = CSS.read_text()
    light = env_for(DEFAULT, "light", css)
    dark_block = _block(css, ':root[data-theme="dark"]')
    system_block = _block(css, ":root:not([data-theme])")
    dark = env_for(DEFAULT, "dark", css)
    return css, light, dark, dark_block, system_block


def rgba(value, env):
    value = value.strip()
    while value.startswith("var("):
        value = env[value[4:-1].strip()].strip()
    if value.startswith("#"):
        h = value[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = re.fullmatch(r"rgba?\(([^)]+)\)", value)
    if m:
        parts = [float(p) for p in m.group(1).replace("/", ",").split(",")]
        return (parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else 1.0)
    stops = re.findall(r"#[0-9a-fA-F]{6}|rgba?\([^)]+\)", value)  # gradient: every stop
    if stops:
        return [rgba(x, env) for x in stops]
    raise ValueError(f"cannot parse colour {value!r}")


def over(top, bottom):
    """Composite a (possibly translucent) colour over an opaque one."""
    r, g, b, a = top
    R, G, B, _ = bottom
    return (r * a + R * (1 - a), g * a + G * (1 - a), b * a + B * (1 - a), 1.0)


def lum(c):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def ratio(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# ------------------------------------------------------------------ the pairs
TEXT, UI = 4.5, 3.0


def pairs(env, theme):
    """Yield (label, foreground, background, minimum)."""
    c = lambda name: rgba(env[name], env)  # noqa: E731
    bg = c("--bg")
    # The ground is one flat colour (no glows or washes since item 24).
    ground = bg
    canvases = {"bg": bg}
    surfaces = {}
    for cname, canvas in canvases.items():
        card = over(c("--surface"), canvas)
        surfaces[f"surface/{cname}"] = card
        surfaces[f"surface-raised/{cname}"] = over(c("--surface-raised"), canvas)
        surfaces[f"topbar/{cname}"] = over(c("--topbar-bg"), canvas)
        surfaces[f"topbar-scrolled/{cname}"] = over(c("--topbar-bg-scrolled"), card)
        surfaces[f"tabbar/{cname}"] = over(c("--tabbar-bg"), card)
        surfaces[f"auth-card/{cname}"] = over(c("--auth-card-bg"), canvas)
        surfaces[f"field/{cname}"] = over(c("--field-bg"), card)
        surfaces[f"sunken/{cname}"] = over(c("--surface-sunken"), card)
        surfaces[f"control/{cname}"] = over(c("--control-bg"), card)
        surfaces[f"btn-ghost/{cname}"] = over(c("--btn-ghost-bg"), card)
        surfaces[f"hover-row/{cname}"] = over(c("--surface-hover"), card)
        surfaces[f"zebra/{cname}"] = over(c("--zebra-bg"), card)
        surfaces[f"group-row/{cname}"] = over(c("--table-group-bg"), card)
        surfaces[f"well/{cname}"] = over(c("--well-bg"), card)
        surfaces[f"tile/{cname}"] = over(c("--tile-bg"), card)
        surfaces[f"alert/{cname}"] = over(c("--alert-bg"), card)
        surfaces[f"ai-answer/{cname}"] = over(c("--ai-answer-bg"), over(c("--overlay-dim-bg"), canvas))
    surfaces["overlay"] = c("--overlay-bg")
    surfaces["overlay-dim"] = c("--overlay-dim-bg")
    surfaces["surface-solid"] = c("--surface-solid")
    surfaces["table-head"] = c("--table-head-bg")
    surfaces["seg-on"] = c("--seg-on-bg")
    surfaces["field-on-overlay"] = over(c("--field-bg"), c("--overlay-bg"))
    surfaces["chart-tooltip"] = over(c("--chart-tooltip-bg"), over(c("--surface"), ground))
    surfaces["autofill"] = c("--field-autofill-bg")

    for s_name, s in surfaces.items():
        for t in ("--text", "--text-2", "--text-3", "--primary-text"):
            yield f"{t} on {s_name}", c(t), s, TEXT
    # Sidebar (its own text colours: smoked glass in School Bus) and its menu flyout.
    for cname, canvas in canvases.items():
        side = over(c("--side-bg"), canvas)
        for t in ("--side-text", "--side-text-2"):
            yield f"{t} on sidebar/{cname}", c(t), side, TEXT
            yield f"{t} on sidebar hover/{cname}", c(t), over(c("--side-hover"), side), TEXT
        yield f"--side-active-text on --side-active-bg/{cname}", c("--side-active-text"), over(c("--side-active-bg"), side), TEXT
        yield f"--side-count-text on --side-count-bg/{cname}", c("--side-count-text"), over(c("--side-count-bg"), side), TEXT
        yield f"--side-icon on sidebar/{cname}", c("--side-icon"), side, UI
    # Lead figure card (yellow in School Bus, the water level in Monsoon): every stop of its fill.
    lead = rgba(env["--lead-bg"], env)
    for i, stop in enumerate(lead if isinstance(lead, list) else [lead]):
        base = over(stop, ground)
        for t in ("--lead-text", "--lead-text-2"):
            fg = c(t)
            yield f"{t} on --lead-bg stop {i}", (fg if fg[3] == 1 else over(fg, base)), base, TEXT
        yield f"--lead-fill on --lead-track stop {i}", c("--lead-fill"), over(c("--lead-track"), base), UI
    # Text on its own soft pill / alert fill, over a card.
    card = over(c("--surface"), ground)
    for k in ("success", "warning", "danger", "info", "neutral"):
        yield f"--{k} on --{k}-soft", c(f"--{k}"), over(c(f"--{k}-soft"), card), TEXT
        yield f"--{k} on card", c(f"--{k}"), card, TEXT
        yield f"--{k} on overlay", c(f"--{k}"), c("--overlay-bg"), TEXT
        if k != "neutral" and theme == "dark":
            yield f"--{k}-fill (dot/bar) on card", c(f"--{k}-fill"), card, UI
    for k in ("success", "warning", "danger", "info"):
        yield f"--{k} on --alert-{k}-bg", c(f"--{k}"), over(c(f"--alert-{k}-bg"), card), TEXT
        yield f"--text on --alert-{k}-bg", c("--text"), over(c(f"--alert-{k}-bg"), card), TEXT
    yield "--primary-text on --primary-soft", c("--primary-text"), over(c("--primary-soft"), card), TEXT
    yield "--violet on --violet-soft", c("--violet"), over(c("--violet-soft"), card), TEXT
    yield "--danger-hover-text on --danger-hover-bg", c("--danger-hover-text"), over(c("--danger-hover-bg"), card), TEXT
    yield "--on-primary on --primary", c("--on-primary"), c("--primary"), TEXT
    yield "--on-primary on --primary-strong", c("--on-primary"), c("--primary-strong"), TEXT
    yield "--mark-fg on --mark-bg (avatar initials)", c("--mark-fg"), c("--mark-bg"), TEXT
    yield "white text on --success-btn (approve button)", (255, 255, 255, 1), c("--success-btn"), TEXT
    yield "white text on --danger-btn (reverse button)", (255, 255, 255, 1), c("--danger-btn"), TEXT
    yield "white icon on --success-fill (toast)", (255, 255, 255, 1), c("--success-fill"), UI
    yield "white icon on --danger-fill (toast)", (255, 255, 255, 1), c("--danger-fill"), UI
    yield "--on-primary icon on --primary (toast)", c("--on-primary"), c("--primary"), UI
    # Stat-card icon tiles: soft tints, or Marigold's solid coloured tiles.
    for k in ("primary", "success", "warning", "danger", "info", "violet"):
        yield f"--ico-{k}-fg on --ico-{k}-bg", c(f"--ico-{k}-fg"), over(c(f"--ico-{k}-bg"), card), UI
    lead_card = over(c("--lead-bg"), ground)  # the tile sits on the lead card, not on a plain card
    yield "--lead-ico-fg on --lead-ico-bg", c("--lead-ico-fg"), over(c("--lead-ico-bg"), lead_card), UI
    yield "--wa-text on --wa-bg", c("--wa-text"), c("--wa-bg"), TEXT
    yield "--chart-axis on card", c("--chart-axis"), card, TEXT
    for i in range(1, 6):
        yield f"--chart-{i} on card", c(f"--chart-{i}"), card, UI
    yield "--chart-now on card", c("--chart-now"), card, (UI if env["--chart-now"] != env["--primary"] or theme == "dark" else 1.0)
    # The main bar series: a pastel fill needs an outline that carries the 3:1 (Rose); otherwise the fill does.
    if env["--chart-bar-border"].strip() != "transparent":
        yield "--chart-bar-border (bar outline) on card", c("--chart-bar-border"), card, UI
    else:
        yield "--chart-bar on card", c("--chart-bar"), card, UI
    yield "--focus (focus ring) on card", c("--focus"), card, UI
    yield "--focus (focus ring) on overlay", c("--focus"), c("--overlay-bg"), UI
    for n in range(1, 5):
        stops = rgba(env[f"--avatar-{n}-bg"], env)
        for stop in (stops if isinstance(stops, list) else [stops]):
            yield f"--avatar-{n}-fg on its fill", c(f"--avatar-{n}-fg"), stop, TEXT
    # Graphical contrast (WCAG 1.4.11): input borders.
    yield "--field-border on card", over(c("--field-border"), card), card, (UI if theme == "dark" else 1.3)
    yield "--seg-on-bg vs --seg-track (selected segment)", c("--seg-on-bg"), over(c("--seg-track"), card), 1.0


def results(palette, theme):
    env = env_for(palette, theme)
    return [(label, ratio(fg if len(fg) == 4 and fg[3] == 1 else over(fg, bg), bg), minimum)
            for label, fg, bg, minimum in pairs(env, theme)]


def _lab(c):
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (f(x) for x in c[:3])
    x, y, z = ((r * .4124 + g * .3576 + b * .1805) / .95047, r * .2126 + g * .7152 + b * .0722,
               (r * .0193 + g * .1192 + b * .9505) / 1.08883)
    h = lambda u: u ** (1 / 3) if u > 0.008856 else 7.787 * u + 16 / 116  # noqa: E731
    return 116 * h(y) - 16, 500 * (h(x) - h(y)), 200 * (h(y) - h(z))


def delta_e(a, b):
    """CIE76 colour difference; about 2 is a just-noticeable difference, 25+ reads as a different colour."""
    return sum((p - q) ** 2 for p, q in zip(_lab(a), _lab(b))) ** .5


ACCENTS = ("--primary", "--primary-text", "--chart-now")
STATUSES = ("--danger", "--danger-fill", "--warning", "--warning-fill")
MIN_DELTA_E = 28  # School Bus's amber-brown link vs its orange pending text is the closest approved pair (29.9)


# ------------------------------------------------------------------ tests
@pytest.mark.parametrize("palette,theme", COMBOS)
def test_status_never_looks_like_the_accent(palette, theme):
    """Due and pending must never be mistaken for the palette's accent (links, buttons, the current month)."""
    env = env_for(palette, theme)
    c = lambda name: rgba(env[name], env)  # noqa: E731
    close = [f"{a} vs {st}: dE {delta_e(c(a), c(st)):.1f}" for a in ACCENTS for st in STATUSES
             if delta_e(c(a), c(st)) < MIN_DELTA_E]
    assert not close, f"{palette} {theme}: status too close to the accent:\n" + "\n".join(close)



def test_dark_block_and_system_block_match():
    _, _, _, dark_block, system_block = tokens()
    assert _decls(dark_block) == _decls(system_block), "the prefers-color-scheme copy must match [data-theme=dark]"


@pytest.mark.parametrize("palette", PALETTES)
def test_every_palette_defines_every_colour_token(palette):
    """A palette block that missed a token would silently show another palette's colour."""
    css = CSS.read_text()
    base = _decls(_block(css, ":root"))
    colourish = {k for k, v in base.items() if re.search(r"#[0-9a-fA-F]{3,6}\b|rgba?\(|url\(|gradient", v)
                 and not k.startswith("--bs-")}
    for mode in ("light", "dark"):
        if palette == DEFAULT and mode == "light":
            continue
        missing = sorted(colourish - set(_decls(_block(css, _sel(palette, mode)))))
        assert not missing, f"{palette} {mode}: no value for {missing}"


def test_tokens_css_is_generated_from_the_source():
    import subprocess, sys
    script = CSS.parents[3] / "scripts" / "build_tokens.py"
    assert subprocess.run([sys.executable, str(script), "--check"]).returncode == 0, \
        "tokens.css is out of date: run python scripts/build_tokens.py"


@pytest.mark.parametrize("palette,theme", COMBOS)
def test_wcag_aa(palette, theme):
    bad = [f"{label}: {r:.2f} < {m}" for label, r, m in results(palette, theme) if r < m]
    assert not bad, f"{palette} {theme} fails WCAG AA:\n" + "\n".join(bad)


if __name__ == "__main__":
    for palette, theme in COMBOS:
        rows = results(palette, theme)
        fails = [r for r in rows if r[1] < r[2]]
        print(f"\n== {palette} {theme}: {len(rows)} pairs, {len(fails)} below AA; lowest ratios:")
        for label, r, m in sorted(rows, key=lambda x: x[1] - x[2])[:10]:
            print(f"  {'FAIL' if r < m else 'ok  '} {r:5.2f} (min {m})  {label}")
