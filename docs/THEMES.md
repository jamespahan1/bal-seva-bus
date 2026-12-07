# Light and dark themes

The app has a light theme (Porcelain Light) and a dark one (Porcelain Dark): the same design on deep navy-graphite,
with a lighter surface for each elevation step (canvas, card, menu, sheet), the blue accent tuned for dark, and
green / amber / red still meaning paid / pending / due.

## How it works

- **Choice:** Light / Dark / System (the default) in the user menu, and on the driver home screen on phones.
  It is saved on the user (`users.theme`, `POST /prefs/theme`) and in `localStorage`, so it follows the user to
  other devices and the login and offline pages match too.
- **No flash:** `templates/_theme_head.html` is included at the top of `<head>` on every page (base, login, offline,
  404, 500). Its inline script sets `<html data-theme data-bs-theme>`, `color-scheme` and `<meta name="theme-color">`
  (browser and PWA title bar) before any stylesheet loads. With "System" it follows the OS setting live.
- **Tokens only:** every colour in `porcelain.css` and `app.css` is a token from `tokens.css`. The dark theme only
  redefines tokens, in `:root[data-theme="dark"]` and in an identical `prefers-color-scheme` copy for pages without
  JS. Both are inside `@media screen`, so printing is always light. Receipt and report PDFs are drawn by ReportLab
  and never follow the theme.
- **Charts:** `chart-theme.js` reads the chart tokens and, when the theme changes, recolours the charts already on
  the page (any dataset colour that was a token becomes the same token in the new theme).

## Rules for new code

- Never hard-code a colour (`#fff`, `white`, `rgba(255, …)`) in CSS, templates or inline styles: use a token, or add
  one to both the light `:root` block and the two dark blocks in `tokens.css`.
- Dark-only CSS rules go inside `@media screen { :root[data-theme="dark"] … }`.
- `tests/test_theme_contrast.py` checks every text/background pair in both themes against WCAG AA (4.5:1 text,
  3:1 graphics in dark), composited over the brightest part of the background. `python tests/test_theme_contrast.py`
  prints the table. `tests/test_theme.py` checks the head script is on every kind of page and that print stays light.
- The performance rules in `PERFORMANCE.md` apply to both themes: no large blurs, no fixed or animated backgrounds.
  Switching theme turns transitions off for one frame (`.theme-switching`), so it is a single repaint.
