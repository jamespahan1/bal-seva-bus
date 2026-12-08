> **Superseded (December 2026).** The app now uses the glass redesign: one layout, three palettes (School Bus,
> Monsoon, Clear Glass), light and dark. See `DESIGN.md` and `docs/THEMES.md`. This folder is the old Porcelain
> reference and is not used by the app.

# Bal Seva: Porcelain Light design system

The owner chose this direction: Apple-like light mode with white frosted glass over a soft blue-grey mesh, deep navy text, a blue primary, and green, amber and red semantic colours.

Open `index.html` in a browser to see the system reference and links to every screen. There is no build step.

| File | Purpose |
|---|---|
| `tokens.css` | All design tokens as CSS custom properties, plus the Bootstrap 5.3 `--bs-*` mapping |
| `porcelain.css` | Component layer. Drop-in replacement for `balseva/static/css/app.css` that keeps the same class names |
| `js/chart-theme.js` | Chart.js 4 defaults read from the tokens, plus `BS_CHART.inr()` and `inrShort()` for ₹ formatting |
| `js/shell.js` | **Mockup only.** Injects the sidebar and top bar so each screen file holds only its content |
| `screens/*.html` | Admin dashboard, students, collect fee, cash flow, approval sheet, login, driver record collection, driver fuel photo review |
| `screenshots/porcelain-*.png` | Desktop screens at 1440×900, phone screens at 390×844 |
| `fonts/`, `vendor/` | Inter fallback font, Bootstrap, Bootstrap Icons and Chart.js, copied from the app |

## Applying it to the app
1. Copy `tokens.css` and `porcelain.css` to `static/css/`, then swap the `app.css` link in `base.html` for `tokens.css` followed by `porcelain.css`.
2. In `base.html`, set `data-bs-theme="light"` and change `theme-color` to `#e9eef5`.
3. Copy `js/chart-theme.js` to `static/js/`, include it after Chart.js, and remove the inline `Chart.defaults` lines in `dashboard.html`.
4. New classes are optional upgrades: `.seg`, `.sheet`/`.scrim`, `.toast-x`, `.table-dense`, `.page-head`, `.kpi-grid`, `.list-x`, `.delta`, `.btn-success-x`, `.btn-plain`.

## Performance and accessibility
- `backdrop-filter` runs on only four layers: the sidebar, the top bar, the phone tab bar, and floating sheets, toasts and menus. Cards are translucent white with no blur.
- An `@supports not (backdrop-filter)` block falls back to solid surfaces.
- Text tokens pass WCAG AA in the worst case, a glass card over the bluest part of the mesh: `--text` 15.0:1, `--text-2` 7.4:1, `--text-3` 5.7:1, links 5.4:1, and semantic pill text at least 4.7:1.
- Motion is turned off under `prefers-reduced-motion`. Print styles hide the app chrome so statements print cleanly to A4.
