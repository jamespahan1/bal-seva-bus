"""The single source of Bal Seva's design tokens: three palettes (School Bus, Monsoon, Clear Glass), each with a
light and a dark mode, on one shared layout. Writes balseva/static/css/tokens.css.

    python scripts/build_tokens.py          # rewrite tokens.css
    python scripts/build_tokens.py --check  # exit 1 if tokens.css is out of date (tests run this)

Each palette gives a few base colours per mode; everything else (soft fills, lines, fields, wells, chart and
Bootstrap values) is derived the same way for every palette, so a component never needs to know which palette
is on. Palette-specific signatures are tokens too: the School Bus livery stripe and smoked sidebar, the Monsoon
water-level fills. tests/test_theme_contrast.py checks every palette x mode against WCAG AA.
"""
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "balseva" / "static" / "css" / "tokens.css"
PALETTES = ("bus", "monsoon", "clear")
DEFAULT = "bus"


def hx(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb(h):
    return "{}, {}, {}".format(*hx(h))


def a(h, alpha):
    return "rgba({}, {})".format(rgb(h), alpha)


def mix(h1, h2, t):
    """t of h1 over (1 - t) of h2, as hex."""
    c1, c2 = hx(h1), hx(h2)
    return "#" + "".join("{:02x}".format(round(x * t + y * (1 - t))) for x, y in zip(c1, c2))


def solid_over(rgba_str, bg):
    """An rgba() colour composited over an opaque hex background, as hex."""
    r, g, b, al = [float(x) for x in rgba_str[5:-1].split(",")]
    return mix("#{:02x}{:02x}{:02x}".format(round(r), round(g), round(b)), bg, al)


def arrow(h):
    return ("url(\"data:image/svg+xml,%3csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3e%3cpath fill='none' "
            f"stroke='%23{h.lstrip('#')}' stroke-linecap='round' stroke-linejoin='round' stroke-width='2' d='m2 5 6 6 6-6'/%3e%3c/svg%3e\")")


# ---------------------------------------------------------------- palettes
# Base colours per palette and mode. `solid` is the opaque colour the translucent card composites to on the plain
# ground; it backs opaque layers (sticky table heads, menus without blur support).
P = {
  ("bus", "light"): dict(
    name="School Bus", font='"Archivo", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif',
    bg="#eceef1", mesh=(a("#ffcd28", .50), a("#f6e3a6", .42), a("#d4d8df", .50), a("#f2f3f5", .90)),
    surface=a("#ffffff", .70), raised=a("#ffffff", .90), solid="#f8f8f7", overlay="#f7f7f5", overlay_dim="#f1f1ee",
    topbar=a("#f3f4f6", .70), topbar_scrolled=a("#f5f6f7", .94), tabbar=a("#fafaf9", .94),
    text="#17140d", text2="#4a4436", text3="#5e5747", disabled="#9a937f",
    primary="#f7b500", primary_top="#ffc629", primary_strong="#e6a600", on_primary="#1a1300",
    primary_text="#7a4800", focus="#9a5c00", selection=a("#f7b500", .35),
    side=a("#17140d", .92), side_text="#f6f0e0", side_text2="#cdc2a4", side_hover=a("#ffffff", .07),
    side_active="#f7b500", side_active_text="#1a1300", side_icon="#ffc21a", side_edge=a("#ffd23f", .16), side_line=a("#ffffff", .12),
    side_scheme="dark",
    success="#13703e", warning="#b23f08", danger="#b3261e", info="#0b6a80", neutral="#55503f",
    success_fill="#1e9e5a", warning_fill="#ea6a1a", danger_fill="#dc3a30", info_fill="#0e9ab8",
    violet="#5a3fd0",
    chart=("#2b2112", "#1e9e5a", "#d85a0c", "#7a5af5", "#0e9ab8"), chart_muted="#dcd8cc", chart_now="#f7b500", chart_style="flat",
    lead_bg="#f7b500", lead_text="#1a1300", lead_text2=a("#1a1300", .78), lead_track=a("#1a1300", .14), lead_fill="#1a1300",
    livery="inset 0 -3px 0 #f7b500", mark_bg="#f7b500", mark_fg="#1a1300", avatar1=("#fdeeb8", "#fdeeb8", "#6b4200"),
    meter_fill="var(--chart-1)", bar_gloss="none",
    auth_blobs=("#ffd84d", "#f7b500", "#c9ccd2"), blob_opacity=.5, theme_color="#eef0f2",
  ),
  ("bus", "dark"): dict(
    bg="#0e0d0a", mesh=(a("#6e5200", .40), a("#3d3110", .35), a("#26231c", .45), a("#0e0d0a", .95)),
    surface=a("#221f18", .78), raised=a("#2c281f", .96), solid="#1d1a14", overlay="#24201a", overlay_dim="#1f1c16",
    topbar=a("#100f0b", .72), topbar_scrolled=a("#13110d", .95), tabbar=a("#1f1c16", .97),
    text="#f4efe2", text2="#cfc6ae", text3="#aba28a", disabled="#6f6858",
    primary="#ffc21a", primary_top="#ffcf45", primary_strong="#f0b000", on_primary="#1a1300",
    primary_text="#ffd257", focus="#ffc21a", selection=a("#ffc21a", .30),
    side=a("#120f09", .80), side_text="#f4efe2", side_text2="#c3b89c", side_hover=a("#ffffff", .06),
    side_active="#ffc21a", side_active_text="#1a1300", side_icon="#ffc21a", side_edge=a("#ffd23f", .13), side_line=a("#ffffff", .10),
    side_scheme="dark",
    success="#62d394", warning="#ff9e66", danger="#ff8a7e", info="#5ccde6", neutral="#b8af99",
    success_fill="#24a05e", warning_fill="#f07a33", danger_fill="#ef5a4f", info_fill="#1fa9c7",
    violet="#b9a8ff",
    chart=("#c9981c", "#34bf78", "#f07a33", "#9a84ff", "#2fb6d3"), chart_muted="#3b362b", chart_now="#ffc21a", chart_style="flat",
    lead_bg="#ffc21a", lead_text="#1a1300", lead_text2=a("#1a1300", .78), lead_track=a("#1a1300", .16), lead_fill="#1a1300",
    livery="inset 0 -3px 0 #ffc21a", mark_bg="#ffc21a", mark_fg="#1a1300", avatar1=("#3d3112", "#3d3112", "#ffd257"),
    meter_fill="var(--chart-1)", bar_gloss="none",
    auth_blobs=("#8a6700", "#5c4500", "#2e2a22"), blob_opacity=.28, theme_color="#100f0b",
  ),
  ("monsoon", "light"): dict(
    name="Monsoon", font='"Figtree", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif',
    bg="#e4eced", mesh=(a("#9fc9c6", .60), a("#bdd6e4", .55), a("#d6e4e2", .50), a("#eceae3", .90)),
    surface=a("#ffffff", .62), raised=a("#ffffff", .90), solid="#f3f7f7", overlay="#f2f6f6", overlay_dim="#ecf2f2",
    topbar=a("#ecf4f4", .66), topbar_scrolled=a("#eff5f5", .94), tabbar=a("#f6f9f9", .94),
    text="#0c2a2f", text2="#38575d", text3="#4c6a70", disabled="#8aa0a4",
    primary="#0a6b67", primary_top="#0f7a75", primary_strong="#075955", on_primary="#ffffff",
    primary_text="#08605c", focus="#0a6b67", selection=a("#0a6b67", .20),
    side=a("#eef6f6", .60), side_text="#0c2a2f", side_text2="#38575d", side_hover=a("#0c2a2f", .05),
    side_active=a("#0a6b67", .12), side_active_text="#07524f", side_icon="#08605c", side_edge=a("#ffffff", .70), side_line=a("#0c2a2f", .10),
    side_scheme="light",
    success="#13703e", warning="#7d4b00", danger="#b0261b", info="#0b6385", neutral="#4b6266",
    success_fill="#1e9e5a", warning_fill="#d18a10", danger_fill="#dc3a30", info_fill="#2b8fd0",
    violet="#5a3fd0",
    chart=("#0a6b67", "#18904f", "#c46a1b", "#7a5af5", "#2b8fd0"), chart_muted="#c3d8d7", chart_now="#0a6b67", chart_style="tube",
    lead_bg="linear-gradient(to top, rgba(10, 107, 103, 0.12) 0 34%, rgba(255, 255, 255, 0.62) 34%)",
    lead_text="#0c2a2f", lead_text2="#2f4d52", lead_track=a("#0a6b67", .12), lead_fill="#0a6b67",
    livery="0 0 0 0 transparent", mark_bg="#0a6b67", mark_fg="#ffffff",
    meter_fill="linear-gradient(to top, var(--chart-1), color-mix(in srgb, var(--chart-1) 78%, white))",
    bar_gloss="inset 0 2px 0 rgba(255, 255, 255, 0.55)",
    auth_blobs=("#8cc4c0", "#b4d3e6", "#d7e6e3"), blob_opacity=.8, theme_color="#e8f0f0",
  ),
  ("monsoon", "dark"): dict(
    bg="#061214", mesh=(a("#0f4f50", .55), a("#0c2c40", .50), a("#0a1e22", .50), a("#061214", .95)),
    surface=a("#11292d", .74), raised=a("#163236", .96), solid="#10262a", overlay="#142d31", overlay_dim="#11272b",
    topbar=a("#071517", .70), topbar_scrolled=a("#091a1d", .95), tabbar=a("#12292d", .97),
    text="#e2eeef", text2="#a9c0c3", text3="#8ea9ad", disabled="#58716f",
    primary="#43c2b6", primary_top="#56cdc1", primary_strong="#34b0a4", on_primary="#03201d",
    primary_text="#6fd6cb", focus="#43c2b6", selection=a("#43c2b6", .30),
    side=a("#09191c", .62), side_text="#e2eeef", side_text2="#a9c0c3", side_hover=a("#ffffff", .05),
    side_active=a("#43c2b6", .16), side_active_text="#8fe3da", side_icon="#6fd6cb", side_edge=a("#ffffff", .07), side_line=a("#ffffff", .09),
    side_scheme="dark",
    success="#5fd394", warning="#f2b75a", danger="#ff8a7e", info="#6cc4f0", neutral="#a7bbbe",
    success_fill="#24a05e", warning_fill="#e0a030", danger_fill="#ef5a4f", info_fill="#3aa0dd",
    violet="#b9a8ff",
    chart=("#43c2b6", "#34bf78", "#f0a35e", "#9a84ff", "#4fb0e8"), chart_muted="#1f4145", chart_now="#43c2b6", chart_style="tube",
    lead_bg="linear-gradient(to top, rgba(67, 194, 182, 0.14) 0 34%, rgba(17, 41, 45, 0.74) 34%)",
    lead_text="#e2eeef", lead_text2="#a9c0c3", lead_track=a("#43c2b6", .18), lead_fill="#43c2b6",
    livery="0 0 0 0 transparent", mark_bg="#43c2b6", mark_fg="#03201d",
    meter_fill="linear-gradient(to top, var(--chart-1), color-mix(in srgb, var(--chart-1) 70%, white))",
    bar_gloss="inset 0 2px 0 rgba(255, 255, 255, 0.35)",
    auth_blobs=("#0f5a57", "#123c55", "#0c2a2e"), blob_opacity=.6, theme_color="#071517",
  ),
  ("clear", "light"): dict(
    name="Clear Glass", font='"Inter", -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", system-ui, sans-serif',
    bg="#eceef4", mesh=(a("#b4c8f5", .60), a("#d7cdf0", .50), a("#e1e6f0", .50), a("#f2f3f7", .90)),
    surface=a("#ffffff", .72), raised=a("#ffffff", .90), solid="#f8f9fc", overlay="#f6f7fa", overlay_dim="#f0f1f5",
    topbar=a("#f0f2f7", .68), topbar_scrolled=a("#f3f5f9", .94), tabbar=a("#fafbfd", .94),
    text="#101521", text2="#465064", text3="#555f73", disabled="#8f98aa",
    primary="#0a63d1", primary_top="#1871e0", primary_strong="#0852b0", on_primary="#ffffff",
    primary_text="#0957b8", focus="#0a63d1", selection=a("#0a63d1", .18),
    side=a("#f4f5fa", .62), side_text="#101521", side_text2="#465064", side_hover=a("#101521", .05),
    side_active=a("#0a63d1", .12), side_active_text="#0850aa", side_icon="#0957b8", side_edge=a("#ffffff", .70), side_line=a("#101521", .09),
    side_scheme="light",
    success="#15703f", warning="#8f5200", danger="#b42318", info="#076a82", neutral="#4a566d",
    success_fill="#16a35e", warning_fill="#e69614", danger_fill="#dc3a30", info_fill="#0e9ab8",
    violet="#5a3fd0",
    chart=("#0a63d1", "#13924f", "#c96a04", "#7a5af5", "#0e9ab8"), chart_muted="#cdd9ee", chart_now="#0a63d1", chart_style="flat",
    lead_bg=a("#ffffff", .72), lead_text="#101521", lead_text2="#465064", lead_track=a("#0a63d1", .14), lead_fill="#0a63d1",
    livery="0 0 0 0 transparent", mark_bg="#0a63d1", mark_fg="#ffffff",
    meter_fill="var(--chart-1)", bar_gloss="none",
    auth_blobs=("#b9d0ff", "#d9cdf8", "#cfe8f2"), blob_opacity=.8, theme_color="#eef0f5",
  ),
  ("clear", "dark"): dict(
    bg="#121419", mesh=(a("#284a8c", .40), a("#3a2d6e", .32), a("#1b1e26", .50), a("#121419", .95)),
    surface=a("#1e2129", .78), raised=a("#262a34", .96), solid="#1b1e25", overlay="#22252e", overlay_dim="#1d2028",
    topbar=a("#121419", .70), topbar_scrolled=a("#15171d", .95), tabbar=a("#20232b", .97),
    text="#ebeef5", text2="#b4bbc9", text3="#959fb1", disabled="#606a7c",
    primary="#2a6ddf", primary_top="#2a6ddf", primary_strong="#1f5fd0", on_primary="#ffffff",
    primary_text="#82b4ff", focus="#4d9bff", selection=a("#4d9bff", .32),
    side=a("#181a21", .64), side_text="#ebeef5", side_text2="#b4bbc9", side_hover=a("#ffffff", .05),
    side_active=a("#4d9bff", .17), side_active_text="#b0d0ff", side_icon="#82b4ff", side_edge=a("#ffffff", .07), side_line=a("#ffffff", .09),
    side_scheme="dark",
    success="#5fd394", warning="#f2b75a", danger="#ff8a7e", info="#5ccde6", neutral="#a9b2c4",
    success_fill="#24a05e", warning_fill="#e9a12e", danger_fill="#ef5a4f", info_fill="#1fa9c7",
    violet="#b9a8ff",
    chart=("#4d8ff7", "#34bf78", "#f0a83c", "#9a84ff", "#2fb6d3"), chart_muted="#323a4c", chart_now="#4d9bff", chart_style="flat",
    lead_bg=a("#1e2129", .78), lead_text="#ebeef5", lead_text2="#b4bbc9", lead_track=a("#4d9bff", .18), lead_fill="#4d9bff",
    livery="0 0 0 0 transparent", mark_bg="#2a6ddf", mark_fg="#ffffff",
    meter_fill="var(--chart-1)", bar_gloss="none",
    auth_blobs=("#2c5bb8", "#4a3c96", "#1b3f55"), blob_opacity=.45, theme_color="#121419",
  ),
}
# dark modes inherit the name and font of their palette
for _p in PALETTES:
    for _k in ("name", "font"):
        P[(_p, "dark")][_k] = P[(_p, "light")][_k]


def derive(c, mode):
    """All colour tokens for one palette and mode."""
    L = mode == "light"
    t = {}
    t["--font-ui"] = c["font"]
    # School Bus sets headings and figures in narrowed Archivo, like the lettering on a bus; the others do not.
    t["--display-stretch"] = "92%" if c["font"].startswith('"Archivo"') else "100%"
    t["--figure-stretch"] = "88%" if c["font"].startswith('"Archivo"') else "100%"
    t["--bg"] = c["bg"]
    for i, m in enumerate(c["mesh"], 1):
        t[f"--mesh-{i}"] = m
    t["--surface"] = c["surface"]
    t["--surface-frost"] = c["topbar"]
    t["--surface-raised"] = c["raised"]
    t["--surface-solid"] = c["solid"]
    t["--surface-frost-solid"] = c["side"]
    t["--topbar-bg"] = c["topbar"]
    t["--topbar-bg-scrolled"] = c["topbar_scrolled"]
    t["--tabbar-bg"] = c["tabbar"]
    t["--scrim-solid"] = a(c["text"] if L else "#000000", .32 if L else .62)
    t["--overlay-bg"] = c["overlay"]
    t["--overlay-dim-bg"] = c["overlay_dim"]
    t["--surface-sunken"] = a(c["text"], .05) if L else a("#000000", .26)
    t["--surface-hover"] = a(c["primary_text"], .06 if L else .08)
    t["--hairline"] = a(c["text"], .09 if L else .10)
    t["--border-glass"] = a("#ffffff", .80) if L else a("#ffffff", .08)
    t["--border-strong"] = a(c["text"], .16 if L else .22)
    t["--highlight"] = a("#ffffff", .92) if L else a("#ffffff", .06)
    t["--text"], t["--text-2"], t["--text-3"], t["--text-disabled"] = c["text"], c["text2"], c["text3"], c["disabled"]
    t["--text-rgb"] = rgb(c["text"])
    t["--primary"], t["--primary-strong"], t["--primary-text"] = c["primary"], c["primary_strong"], c["primary_text"]
    t["--on-primary"], t["--btn-primary-top"], t["--focus"] = c["on_primary"], c["primary_top"], c["focus"]
    t["--primary-rgb"], t["--primary-text-rgb"] = rgb(c["primary"]), rgb(c["primary_text"])
    t["--primary-soft"] = a(c["primary"], .16 if c["primary"] in ("#f7b500", "#ffc21a") else (.10 if L else .16))
    t["--primary-ring"] = a(c["focus"], .30 if L else .45)
    t["--primary-line"] = a(c["primary_text"], .24 if L else .32)
    t["--primary-dash"] = a(c["primary_text"], .40 if L else .45)
    for k in ("success", "warning", "danger", "info"):
        f = c[f"{k}_fill"]
        t[f"--{k}"] = c[k]
        t[f"--{k}-soft"] = a(f, .12 if L else .15)
        t[f"--{k}-line"] = a(f, .32 if L else .38)
    t["--success-btn"] = "#13703e" if L else "#1a7a45"   # solid green button with white text (approve)
    t["--danger-btn"] = "#b3261e"                         # solid red button with white text (reverse, delete)
    t["--neutral"] = c["neutral"]
    t["--neutral-soft"] = a(c["text"], .06 if L else .09)
    t["--neutral-line"] = a(c["text"], .13 if L else .18)
    for k in ("success", "warning", "danger", "info"):
        t[f"--{k}-fill"] = c[f"{k}_fill"]
    for k in ("success", "warning", "danger", "info"):
        t[f"--{k}-fill-rgb"] = rgb(c[f"{k}_fill"])
    for i, col in enumerate(c["chart"], 1):
        t[f"--chart-{i}"] = col
    t["--chart-muted"] = c["chart_muted"]
    t["--chart-now"] = c["chart_now"]
    t["--chart-style"] = c["chart_style"]
    t["--now-legend"] = "inline" if c["chart_now"] != c["chart"][0] else "none"  # a separate "This month" key
    t["--chart-grid"] = a(c["text"], .07 if L else .10)
    t["--chart-axis"] = c["text3"]
    t["--chart-tooltip-bg"] = a(c["solid"], .97)
    t["--chart-tooltip-border"] = a(c["text"], .10 if L else .16)
    t["--chart-arc-border"] = c["solid"]
    # Sidebar (smoked glass in School Bus, light frost in the others)
    t["--side-bg"] = c["side"]
    t["--side-solid"] = solid_over(c["side"], c["bg"])  # no-blur fallback / reduced transparency
    t["--side-text"], t["--side-text-2"] = c["side_text"], c["side_text2"]
    t["--side-hover"], t["--side-active-bg"], t["--side-active-text"] = c["side_hover"], c["side_active"], c["side_active_text"]
    t["--side-icon"], t["--side-edge"], t["--side-line"] = c["side_icon"], c["side_edge"], c["side_line"]
    t["--side-count-bg"] = a(c["warning_fill"], .22) if c["side_scheme"] == "dark" else a(c["warning_fill"], .16)
    t["--side-count-text"] = ("#ffb98c" if c["side_scheme"] == "dark" and c["warning_fill"] in ("#ea6a1a", "#f07a33")
                              else ("#f6c26b" if c["side_scheme"] == "dark" else c["warning"]))
    # Controls
    t["--control-bg"] = a("#ffffff", .72) if L else a("#ffffff", .06)
    t["--control-bg-hover"] = "#ffffff" if L else a("#ffffff", .12)
    t["--btn-ghost-bg"] = a("#ffffff", .80) if L else a("#ffffff", .07)
    t["--btn-ghost-hover-border"] = a(c["text"], .26 if L else .34)
    t["--field-bg"] = a("#ffffff", .86) if L else a("#000000", .28)
    t["--field-bg-focus"] = "#ffffff" if L else a("#000000", .40)
    t["--field-border"] = a(c["text"], .20) if L else a(c["text"], .46)
    t["--field-autofill-bg"] = mix(c["primary"], "#ffffff", .06) if L else mix(c["primary"], c["solid"], .10)
    t["--select-arrow"] = arrow(c["text3"])
    t["--seg-track"] = a(c["text"], .06) if L else a("#000000", .30)
    t["--seg-on-bg"] = "#ffffff" if L else mix("#ffffff", c["solid"], .10)
    t["--seg-on-shadow"] = (f"0 1px 3px {a(c['text'], .14)}, 0 0 0 .5px {a(c['text'], .06)}" if L
                            else f"0 1px 3px rgba(0, 0, 0, 0.35), 0 0 0 .5px {a('#ffffff', .10)}")
    t["--side-active-shadow"] = "none"
    t["--well-bg"] = a("#ffffff", .55) if L else a("#ffffff", .04)
    t["--well-bg-soft"] = a("#ffffff", .35) if L else a("#ffffff", .025)
    t["--tile-bg"] = a("#ffffff", .90) if L else a("#ffffff", .07)
    t["--table-head-bg"] = mix(c["text"], c["solid"], .035) if L else mix("#ffffff", c["solid"], .04)
    t["--table-group-bg"] = a(c["text"], .04)
    t["--zebra-bg"] = a(c["text"], .025)
    t["--total-rule"] = a(c["text"], .20 if L else .26)
    t["--kbd-bg"] = "#ffffff" if L else a("#ffffff", .10)
    t["--check-bg"] = "#ffffff" if L else a("#000000", .28)
    t["--media-bg"] = "#ffffff" if L else mix("#000000", c["solid"], .25)
    # Photo viewer ground (odometer lightbox): dark in both modes, like a viewfinder; tinted by the palette's ink
    t["--media-stage"] = mix("#000000", c["text"] if L else c["solid"], .35)
    t["--pip-ring"] = c["solid"]
    t["--grabber"] = a(c["text"], .22 if L else .30)
    t["--meter-track"] = a(c["text"], .08 if L else .11)
    t["--danger-hover-bg"] = a(c["danger_fill"], .18 if L else .26)
    t["--danger-hover-text"] = "#8f1c15" if L else "#ffb0a8"
    t["--violet"] = c["violet"]
    t["--violet-soft"] = a("#7a5af5", .12 if L else .16)
    t["--selection"] = c["selection"]
    t["--alert-bg"] = a("#ffffff", .70) if L else a("#ffffff", .05)
    for k in ("success", "danger", "warning", "info"):
        t[f"--alert-{k}-bg"] = a(c[f"{k}_fill"], .10)
    t["--empty-ic-bg"] = (f"linear-gradient(160deg, #ffffff, {mix(c['primary'], '#ffffff', .14)})" if L
                          else f"linear-gradient(160deg, {mix('#ffffff', c['solid'], .10)}, {c['solid']})")
    av = [("#e3edff", "#c9dafc", "#1d4fa8"), ("#e1f6ea", "#c5ecd6", "#0f6b3e"), ("#fff0d9", "#fde0b0", "#7f4600"), ("#ece6ff", "#d9cffd", "#4b33b5")] if L else \
         [("#27406e", "#1d335c", "#b5d0ff"), ("#1e4a37", "#17392b", "#a6ecc4"), ("#54401c", "#423115", "#fbd79b"), ("#3b3170", "#2f2759", "#d4c9ff")]
    if c.get("avatar1"):  # the palette's own flat tint for the default avatar (School Bus: warm yellow, no blue)
        av[0] = c["avatar1"]
    for i, (s1, s2, fg) in enumerate(av, 1):
        t[f"--avatar-{i}-bg"] = f"linear-gradient(160deg, {s1}, {s2})"
        t[f"--avatar-{i}-fg"] = fg
    t["--avatar-ring"] = a(c["primary_text"], .12 if L else .18)
    t["--wa-bg"], t["--wa-text"], t["--wa-line"] = ("#e3f7d9", "#10301b", a("#16a35e", .22)) if L else ("#1c3a2b", "#d9f5e3", a("#34c778", .30))
    t["--ai-answer-bg"] = a("#ffffff", .84) if L else a(c["solid"], .85)
    t["--auth-card-bg"] = a("#ffffff", .70) if L else a(c["solid"], .80)
    for i, col in enumerate(c["auth_blobs"], 1):
        t[f"--auth-blob-{i}"] = f"radial-gradient(circle at 35% 35%, {mix('#ffffff', col, .25)}, {col})"
    t["--auth-blob-opacity"] = str(c["blob_opacity"])
    # Signatures
    t["--lead-bg"], t["--lead-text"], t["--lead-text-2"] = c["lead_bg"], c["lead_text"], c["lead_text2"]
    t["--lead-track"], t["--lead-fill"] = c["lead_track"], c["lead_fill"]
    t["--livery"] = c["livery"]
    t["--mark-bg"], t["--mark-fg"] = c["mark_bg"], c["mark_fg"]
    t["--meter-fill"], t["--bar-gloss"] = c["meter_fill"], c["bar_gloss"]
    t["--theme-color"] = c["theme_color"]
    # Depth
    if L:
        s = c["text"]
        t["--shadow-1"] = f"0 1px 2px {a(s, .05)}, 0 6px 20px -10px {a(s, .16)}"
        t["--shadow-2"] = f"0 2px 6px {a(s, .06)}, 0 18px 40px -14px {a(s, .24)}"
        t["--shadow-3"] = f"0 4px 12px {a(s, .08)}, 0 36px 80px -20px {a(s, .36)}"
        t["--scrim"] = a(s, .24)
    else:
        t["--shadow-1"] = "0 1px 2px rgba(0, 0, 0, 0.30), 0 6px 20px -10px rgba(0, 0, 0, 0.55)"
        t["--shadow-2"] = "0 2px 6px rgba(0, 0, 0, 0.32), 0 18px 40px -14px rgba(0, 0, 0, 0.65)"
        t["--shadow-3"] = "0 4px 12px rgba(0, 0, 0, 0.36), 0 36px 80px -20px rgba(0, 0, 0, 0.75)"
        t["--scrim"] = "rgba(0, 0, 0, 0.55)"
    return t


SHARED = """\
  /* ---------- Type ---------- */
  --font-mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  --font-sans: var(--font-ui);   /* i18n.css puts the Devanagari / Bengali faces in front */
  --fs-xs: 11.5px; --fs-sm: 12.5px; --fs-base: 14px; --fs-md: 15px; --fs-lg: 18px;
  --fs-h1: 28px; --fs-hero: 32px;
  --tracking-tight: -0.018em;
  --tracking-display: -0.025em;

  /* ---------- Shape, motion ---------- */
  --radius-xs: 8px; --radius-sm: 10px; --radius: 14px; --radius-lg: 16px; --radius-xl: 22px; --radius-pill: 999px;
  --blur: 20px;          /* backdrop blur: only on small fixed layers (sidebar, top bar, tab bar, menus, toasts) */
  --saturate: 160%;
  --ease: cubic-bezier(.23, 1, .32, 1);          /* ease-out (quint) */
  --ease-in-out: cubic-bezier(.77, 0, .175, 1);
  --dur-fast: 140ms; --dur: 200ms; --dur-slow: 320ms;

  /* ---------- Layout ---------- */
  --sidebar: 280px; --sidebar-mini: 76px; --topbar-h: 64px; --tabbar-h: 66px;
"""

BOOTSTRAP = """\
/* =====================================================================
   Bootstrap 5.3 bridge: Bootstrap components pick these up directly.
   ===================================================================== */
:root, [data-bs-theme] {
  --bs-font-sans-serif: var(--font-sans);
  --bs-font-monospace: var(--font-mono);
  --bs-body-font-size: var(--fs-base);
  --bs-body-color: var(--text);
  --bs-body-color-rgb: var(--text-rgb);
  --bs-body-bg: var(--bg);
  --bs-emphasis-color: var(--text);
  --bs-secondary-color: var(--text-2);
  --bs-tertiary-color: var(--text-3);
  --bs-secondary-bg: var(--surface-sunken);
  --bs-tertiary-bg: var(--surface-solid);
  --bs-border-color: var(--hairline);
  --bs-border-color-translucent: var(--hairline);
  --bs-border-radius: var(--radius-sm);
  --bs-border-radius-sm: var(--radius-xs);
  --bs-border-radius-lg: var(--radius);
  --bs-border-radius-xl: var(--radius-lg);
  --bs-border-radius-pill: var(--radius-pill);
  --bs-box-shadow: var(--shadow-1);
  --bs-box-shadow-lg: var(--shadow-3);
  --bs-link-color: var(--primary-text);
  --bs-link-color-rgb: var(--primary-text-rgb);
  --bs-link-hover-color: var(--text);
  --bs-link-hover-color-rgb: var(--text-rgb);
  --bs-focus-ring-color: var(--primary-ring);
  --bs-primary: var(--primary);         --bs-primary-rgb: var(--primary-rgb);
  --bs-success: var(--success-fill);    --bs-success-rgb: var(--success-fill-rgb);
  --bs-warning: var(--warning-fill);    --bs-warning-rgb: var(--warning-fill-rgb);
  --bs-danger: var(--danger-fill);      --bs-danger-rgb: var(--danger-fill-rgb);
  --bs-info: var(--info-fill);          --bs-info-rgb: var(--info-fill-rgb);
  --bs-primary-text-emphasis: var(--primary-text);
  --bs-success-text-emphasis: var(--success);
  --bs-warning-text-emphasis: var(--warning);
  --bs-danger-text-emphasis: var(--danger);
  --bs-info-text-emphasis: var(--info);
  --bs-primary-bg-subtle: var(--primary-soft);
  --bs-success-bg-subtle: var(--success-soft);
  --bs-warning-bg-subtle: var(--warning-soft);
  --bs-danger-bg-subtle: var(--danger-soft);
  --bs-info-bg-subtle: var(--info-soft);
  --bs-success-border-subtle: var(--success-line);
  --bs-warning-border-subtle: var(--warning-line);
  --bs-danger-border-subtle: var(--danger-line);
  --bs-info-border-subtle: var(--info-line);
  --bs-primary-border-subtle: var(--primary-line);
  --bs-form-select-bg-img: var(--select-arrow);
}
"""

FONTS = """\
/* UI faces, self-hosted (SIL OFL; variable weight, from Google Fonts). A face is only downloaded when its palette
   is on; the -ext file carries the rupee sign. Inter stays for Clear Glass. */
@font-face { font-family: "Archivo"; font-weight: 400 800; font-display: swap; src: url("../fonts/archivo-latin.woff2") format("woff2"); unicode-range: U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD; }
@font-face { font-family: "Archivo"; font-weight: 400 800; font-display: swap; src: url("../fonts/archivo-latin-ext.woff2") format("woff2"); unicode-range: U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF; }
@font-face { font-family: "Figtree"; font-weight: 400 800; font-display: swap; src: url("../fonts/figtree-latin.woff2") format("woff2"); unicode-range: U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD; }
@font-face { font-family: "Figtree"; font-weight: 400 800; font-display: swap; src: url("../fonts/figtree-latin-ext.woff2") format("woff2"); unicode-range: U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF; }
@font-face { font-family: "Inter"; font-weight: 400; font-display: swap; src: url("../fonts/inter-latin-400-normal.woff2") format("woff2"); }
@font-face { font-family: "Inter"; font-weight: 500; font-display: swap; src: url("../fonts/inter-latin-500-normal.woff2") format("woff2"); }
@font-face { font-family: "Inter"; font-weight: 600; font-display: swap; src: url("../fonts/inter-latin-600-normal.woff2") format("woff2"); }
@font-face { font-family: "Inter"; font-weight: 700; font-display: swap; src: url("../fonts/inter-latin-700-normal.woff2") format("woff2"); }
"""

HEADER = """\
/* =====================================================================
   Bal Seva design tokens. GENERATED by scripts/build_tokens.py: edit that file, then run it.

   One shared layout, three palettes, each light and dark:
     School Bus (default) · Monsoon · Clear Glass
   <html data-palette="bus|monsoon|clear" data-theme="light|dark"> is set before first paint by
   templates/_theme_head.html (saved per user, and in localStorage). Without JS: School Bus, and
   prefers-color-scheme picks light or dark.
   Dark values live in @media screen, so printing is always light.
   tests/test_theme_contrast.py checks every palette x mode against WCAG AA.
   ===================================================================== */
"""


def block(selector, tokens, indent="  ", extra=""):
    lines = [f"{selector} {{"]
    if extra:
        lines.append(extra.rstrip("\n"))
    for k, v in tokens.items():
        lines.append(f"{indent}{k}: {v};")
    lines.append("}" if indent == "  " else "  }")
    return "\n".join(lines)


def render():
    out = [HEADER, FONTS]
    light = {p: derive(P[(p, "light")], "light") for p in PALETTES}
    dark = {p: derive(P[(p, "dark")], "dark") for p in PALETTES}
    out.append(block(":root", {**light[DEFAULT]}, extra="  color-scheme: light;\n" + SHARED +
                     f"\n  /* ---------- Colour: {P[(DEFAULT, 'light')]['name']}, light ---------- */"))
    for p in PALETTES:
        if p != DEFAULT:
            out.append(f"\n/* {P[(p, 'light')]['name']}, light */")
            out.append(block(f':root[data-palette="{p}"]', light[p]))
    out.append("\n" + BOOTSTRAP)
    out.append("/* Dark: screen only, so printing is always light. */\n@media screen {")
    sel = {p: (':root[data-theme="dark"]' if p == DEFAULT else f':root[data-palette="{p}"][data-theme="dark"]') for p in PALETTES}
    for p in PALETTES:
        out.append(f"  /* {P[(p, 'dark')]['name']}, dark */")
        out.append(block("  " + sel[p], dark[p], indent="    ", extra="    color-scheme: dark;"))
    out.append("}")
    out.append(f"/* No JS yet / no saved choice: the default palette follows the system setting. */\n"
               f"@media screen and (prefers-color-scheme: dark) {{")
    out.append(block("  :root:not([data-theme])", dark[DEFAULT], indent="    ", extra="    color-scheme: dark;"))
    out.append("}\n")
    return "\n".join(out)


def theme_colors():
    return {p: {"light": P[(p, "light")]["theme_color"], "dark": P[(p, "dark")]["theme_color"]} for p in PALETTES}


if __name__ == "__main__":
    css = render()
    if "--check" in sys.argv:
        sys.exit(0 if OUT.read_text() == css else 1)
    OUT.write_text(css)
    print(f"wrote {OUT} ({len(css.splitlines())} lines)")
