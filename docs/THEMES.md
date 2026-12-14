# Palettes and light / dark

The app has one layout and one set of components (`static/css/glass.css`) and six colour palettes, each with a
light and a dark mode. Each user picks both in **Settings → Appearance** (also in the user menu, and on the driver
home screen on phones):

| Palette | Look | Signature |
|---|---|---|
| **School Bus** (default) | Chrome yellow and smoked glass, Archivo type | Dark smoked-glass sidebar in both modes, a yellow livery stripe under the top bar, yellow primary buttons with black text, the lead dashboard figure on a yellow card, the current month's bar in yellow |
| **Monsoon** | Cool rain-grey with a deep teal, Figtree type | The lead card is a soft teal pane; teal meters and chart bars |
| **Clear Glass** | Neutral grey with a blue accent, Inter type | The familiar Mac / iPhone look |
| **Rose** (`rose`) | Bright white panes on a very light grey, berry-rose accent, Manrope type | Light (500) figures, striped meters like small sparkline bars, pastel chart bars with a rose outline and the current month in deep berry |
| **Marigold** (`marigold`) | Warm off-white, marigold-orange accent, Onest type | Soft orange tint on the current page, solid coloured icon tiles on stat cards (dashboard included), warm-grey chart bars with the current month in orange; due is crimson |
| **Sandstone** (`stone`) | Charcoal panes on warm stone, khaki accent, sage and sand secondaries, Hanken Grotesk type | Dark is its natural look (stone ground lighter than the charcoal cards); light keeps a charcoal sidebar and a charcoal lead card. Khaki pills and buttons with charcoal text, thin chart bars (off-white in dark) |

**Clean and sober (item 24).** No palette has decorative light: no glows or colour washes on the ground, no
spotlight blobs on the login page, no white shine edges on cards and buttons, no glossy gradients on buttons, bars or
meters. Grounds are flat; cards are a solid or near-solid surface with a hairline edge and at most a soft neutral
shadow. See *The No Spotlight Rule* in `DESIGN.md`.

Status colours mean the same everywhere: green paid, orange or amber pending, red due, and no status looks like the
accent. In School Bus and Sandstone pending is orange (never the yellow or khaki accent); in Marigold pending is
golden yellow (never the orange accent); in Rose, due leans orange-red and in Marigold it is crimson (never the accent). `tests/test_theme_contrast.py`
checks the distance (ΔE 28 or more) for every palette and mode.

## How it works

- **Choice:** palette (`users.palette`: bus / monsoon / clear / rose / marigold / stone, at most 8 characters,
  `POST /prefs/palette`) and theme (`users.theme`:
  light / dark / system, `POST /prefs/theme`) are saved on the user and in `localStorage`, so they follow the user
  to other devices and the login and offline pages match. Defaults: School Bus and System.
- **No flash:** `templates/_theme_head.html` is included at the top of `<head>` on every page (base, login, offline,
  404, 500). Its inline script sets `<html data-palette data-theme data-bs-theme>`, `color-scheme` and
  `<meta name="theme-color">` (browser and PWA title bar, one colour per palette and mode) before any stylesheet
  loads. With "System" it follows the OS setting live. Switching applies at once, without a page reload.
- **One token source:** `scripts/build_tokens.py` holds every palette's base colours and derives the rest (soft
  fills, lines, fields, wells, chart, sidebar and Bootstrap values) the same way for each palette. It writes
  `static/css/tokens.css`; never edit that file by hand. Run `python scripts/build_tokens.py` after a change
  (`tests/test_theme_contrast.py` fails if tokens.css is out of date).
- **Signatures are tokens too** (`--livery`, `--side-bg`, `--lead-bg`, `--meter-fill`, `--lead-meter`,
  `--figure-weight`, `--ico-*-bg` / `--ico-*-fg`, `--chart-now`), so `glass.css` never checks which palette is on.
- **Fonts:** each palette's face is self-hosted (`static/fonts`, SIL OFL, variable weight, latin + latin-ext) and
  only downloaded when that palette is on; `_theme_head.html` preloads it before first paint.
- **Dark values** live inside `@media screen`, so printing is always light. Receipt and report PDFs are drawn by
  ReportLab and never follow the palette or theme.
- **Charts:** `chart-theme.js` reads the chart tokens and, when the palette or theme changes, recolours the charts
  already on the page. Bars are flat colours in every palette; `BS_CHART.bar(color)` passes a colour or a function
  of the bar (e.g. the current month's bar) through, and functions are re-evaluated on a switch.

## Rules for new code

- Never hard-code a colour in CSS, templates or inline styles: use a token, or add one to `build_tokens.py`
  (`derive()` for a derived value, or the palette table for a base colour in all twelve palette × mode entries).
- The login scene (item 25) reads `--scene-*` (sky, hills, ground, trees, walls, roofs, windows, road), `--bus-*`
  and `--kid-*`, all derived in `derive()`: day colours in light mode, night colours in dark. The bus is the same
  yellow in every palette.
- Dark-only CSS rules go inside `@media screen { :root[data-theme="dark"] … }`.
- `tests/test_theme_contrast.py` checks every text/background pair in every palette and mode against WCAG AA
  (4.5:1 text, 3:1 graphics), composited over the flat ground, including the sidebar, the lead card, the stat icon
  tiles and the focus ring. `python tests/test_theme_contrast.py` prints the table. `tests/test_theme.py` checks
  the head script is on every kind of page, the browser-bar colours match the tokens and print stays light.
- `scripts/ui_crawl.py` opens every admin and driver page in Chrome and reports 5xx, horizontal scroll, low contrast
  and clipped text (demo data only).
- The performance rules in `PERFORMANCE.md` apply to every palette: blur only on the top bar, tab bar, menus and
  toasts, no fixed or animated backgrounds, no decorative light. Switching palette or theme turns transitions off for one frame (`.theme-switching`).
