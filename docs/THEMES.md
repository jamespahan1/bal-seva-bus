# Palettes and light / dark

The app has one layout and one set of components (`static/css/glass.css`) and three colour palettes, each with a
light and a dark mode. Each user picks both in **Settings → Appearance** (also in the user menu, and on the driver
home screen on phones):

| Palette | Look | Signature |
|---|---|---|
| **School Bus** (default) | Chrome yellow and smoked glass, Archivo type | Dark smoked-glass sidebar in both modes, a yellow livery stripe under the top bar, yellow primary buttons with black text, the lead dashboard figure on a yellow card, the current month's bar in yellow |
| **Monsoon** | Cool rain-grey glass with a deep teal, Figtree type | Money fills like a water level: the lead card and the chart bars have a glass-tube gradient with a bright meniscus line |
| **Clear Glass** | Neutral glass with a blue accent, Inter type | The familiar Mac / iPhone look |

Status colours mean the same everywhere: green paid, orange (School Bus) or amber (the others) pending, red due.
In School Bus, pending is orange so it is never confused with the brand yellow.

## How it works

- **Choice:** palette (`users.palette`: bus / monsoon / clear, `POST /prefs/palette`) and theme (`users.theme`:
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
- **Signatures are tokens too** (`--livery`, `--side-bg`, `--lead-bg`, `--meter-fill`, `--bar-gloss`,
  `--chart-style`, `--chart-now`), so `glass.css` never checks which palette is on.
- **Dark values** live inside `@media screen`, so printing is always light. Receipt and report PDFs are drawn by
  ReportLab and never follow the palette or theme.
- **Charts:** `chart-theme.js` reads the chart tokens and, when the palette or theme changes, recolours the charts
  already on the page. `BS_CHART.bar(color)` gives Monsoon's tube gradient and a flat colour elsewhere; colours given
  as functions (e.g. the current month's bar) are re-evaluated.

## Rules for new code

- Never hard-code a colour in CSS, templates or inline styles: use a token, or add one to `build_tokens.py`
  (`derive()` for a derived value, or the palette table for a base colour in all six palette × mode entries).
- Dark-only CSS rules go inside `@media screen { :root[data-theme="dark"] … }`.
- `tests/test_theme_contrast.py` checks every text/background pair in every palette and mode against WCAG AA
  (4.5:1 text, 3:1 graphics), composited over the brightest part of the background, including the sidebar, the
  lead card and the focus ring. `python tests/test_theme_contrast.py` prints the table. `tests/test_theme.py` checks
  the head script is on every kind of page, the browser-bar colours match the tokens and print stays light.
- `scripts/ui_crawl.py` opens every admin and driver page in Chrome and reports 5xx, horizontal scroll, low contrast
  and clipped text (demo data only).
- The performance rules in `PERFORMANCE.md` apply to every palette: blur only on small fixed layers, no fixed or
  animated backgrounds. Switching palette or theme turns transitions off for one frame (`.theme-switching`).
