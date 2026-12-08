# Glass redesign (item 7): report

Deployed commit **afaea9d** (m1-core, live at balsevatransport.online; the palette migration `d9a3f7c2b1e4` ran on
Postgres at start-up). All screenshots use demo data only (`flask seed-demo`, invented names).

## What shipped

- **One layout, three palettes**, each light and dark, picked per user in **Settings → Appearance** (also in the user
  menu and on the driver phone home), applied instantly with no reload and no flash:
  **School Bus** (default: chrome yellow and smoked glass, Archivo), **Monsoon** (teal, water-level fills, Figtree),
  **Clear Glass** (neutral, blue, Inter). One token source: `scripts/build_tokens.py` → `tokens.css`.
- **Grouped sidebar** (`balseva/nav.py`): Dashboard; Students & routes; Fees & payments; Accounts & expenses; Drivers &
  buses; Messages; Reports; Settings. Accordion (one open), the current page's section opens itself, current page
  highlighted (`aria-current`), arrow keys move through it. Collapsed: icons with a flyout on hover, click or arrow
  key. The phone drawer uses the same groups. Every page of the old menu is still reachable (`tests/test_nav.py`).
- **Driver tab bar bug fixed**: it now shows only below 992 px.
- Dashboard re-composed (four primary figures with the palette's lead card, a strip for the rest, waiting-for-approval
  list with Review, chart with the current month highlighted and expected months as outlines, recent payments by date
  with a mode filter); top-bar search with the `/` key; driver home with one lead card.
- Glass: real blur only on small fixed layers (desktop sidebar, top bar, flyout, menus, toasts, login card); phone
  drawer and phone menus are solid (measured). Solid fallbacks for no backdrop-filter and reduced transparency;
  reduced motion honoured; only transform/opacity animate.
- English / Hindi / Bangla: all new text translated (1,205 strings, 100%).
- Docs: `DESIGN.md` (+ `.impeccable/design.json`), `docs/THEMES.md`, `docs/PERFORMANCE.md` (new section).

## Checks

- Full test suite passes (contrast test now covers all six palette × mode combinations; new nav and palette tests).
- `scripts/ui_crawl.py` (Playwright, Chrome): 160 admin + 33 driver pages per combination at 1440 px and 390 px:
  **0 findings** (5xx, horizontal scroll, low contrast, clipped text) for all six palette × mode combinations (en)
  and for en/hi/bn on School Bus light and dark.
- Impeccable finish review: first round "fix" (8 items), all resolved after one correction round; final verdict
  **ship**.

## Performance (scripts/perf_frames.py; desktop 1800 × 1050 at 2x; phone 412 × 915 at 2.625, CPU 4x)

| Interaction | Before (447ee29) | After, School Bus light |
|---|---|---|
| Scroll, desktop (4 pages) | 0 to 3 dropped | 0 to 1 dropped |
| Sidebar collapse/open, desktop | 0 dropped | 0 dropped |
| Account menu / Assistant panel, desktop | 0 dropped | 0 to 1 dropped |
| Page change, desktop (click to load) | 21 to 59 ms | 40 to 53 ms |
| Scroll, phone (4 pages) | 0 dropped | 0 dropped |
| Drawer open/close, phone | 0 dropped | 0 dropped |
| Account menu, phone (3 runs) | 3 to 4 dropped | 2 dropped |
| Server time per page | 4 to 41 ms | 4 to 40 ms |

Other palettes (bus dark, monsoon light, clear dark) are within 0 to 2 dropped frames everywhere; full table in
`docs/PERFORMANCE.md`.

## Screenshots

- Before: `docs/screenshots/redesign/before/` (dashboard, students, collect fee, report, sidebar, collapsed sidebar,
  driver phone home, driver on desktop showing the old tab-bar bug; light and dark).
- Directions offered: `docs/screenshots/redesign/directions/` (a = Monsoon, b = School Bus, c = Clear Glass).
- After: `docs/screenshots/redesign/after/`:
  dashboard in all six combinations (`{bus,monsoon,clear}-{light,dark}-dashboard.jpg`), Settings → Appearance
  (`bus-{light,dark}-appearance.jpg`), sidebar with a sub-menu open (`bus-*-sidebar-open.jpg`), collapsed flyout
  (`bus-*-sidebar-flyout.jpg`), students, collect fee, collection statement, driver phone home
  (`bus-*-driver-home.jpg`), driver on desktop without the tab bar (`bus-*-driver-desktop.jpg`), Hindi dashboard.
- Live: `docs/screenshots/redesign/live/` (login page, light and dark, desktop and phone; not signed in, since the live
  site holds real data).

## Left / notes

- Live check covers the public login page only; signed-in pages were checked on the demo database, not live.
- The owner's account starts on School Bus + System; each user can switch in Settings → Appearance.
- `design/` (the old Porcelain mockups) is kept for reference and marked superseded.
- The Archivo font now carries its width axis (about 90 KB on first load, cached for a year).
