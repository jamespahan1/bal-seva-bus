# Performance

How the app is kept smooth (60 fps) and fast, what was measured, and the rules to keep it that way.

## Rules for new code

**Server**
- Never call `student_balance()` in a loop. Use `balances_for(students)` (services/fees.py): it loads charges,
  payments, fee terms, enrolments and stop fees for all the students in a fixed number of queries.
- When a template walks a relationship for every row (`p.student`, `e.lines`, `p.allocations`), add a
  `selectinload(...)` to the query. Lazy loads cost one round trip each; on the 1 vCPU server with Postgres that
  was 0.25 ms or more per query, and some pages made over 2,500.
- `base.html` runs on every page (sidebar counts): keep its context processor to a few cheap queries.

**Browser**
- `backdrop-filter` only where content passes under a layer: on desktop the top bar, dropdown menus and toasts; on
  phones only the top bar and the tab bar. The sidebar, the collapsed-menu flyout and the login card are solid
  (item 24: with a flat ground there is nothing for their blur to show). Never on cards, tables or anything that scrolls, and never on large
  sliding layers: the phone drawer, the phone account menu and the Assistant side panel are solid (measured: a blur
  under the 300 px drawer doubled its raster time on a 4x-throttled phone). Every blurred layer has a solid fallback
  (`--side-solid`, `--surface-solid`) for browsers without backdrop-filter and for `prefers-reduced-transparency`.
- Never use `background-attachment: fixed`: it repaints the page on every scroll frame. The ground is a flat
  `body` colour (the fixed mesh layer was removed in item 24, one less full-screen layer to composite).
- Animate only `transform` and `opacity`. Do not transition `width`, `height`, `margin`, `box-shadow` or
  `top/left`; they re-lay out or repaint every frame. The desktop sidebar collapses instantly for this reason.
- No scroll or resize listeners: use an IntersectionObserver (see the topbar `.scrolled` marker in app.js) or a
  ResizeObserver.
- Charts: `chart-theme.js` turns Chart.js animation off; do not turn it back on per chart.
- `prefers-reduced-motion` and `prefers-reduced-transparency` are honoured globally in glass.css.

**Navigation**
- Static files referenced with `asset('...')` get `?v=<version>` and are cached for a year (`immutable`).
  Always use `asset()` for CSS, JS and vendor files, never a bare `url_for('static', ...)`.
- `base.html` has Speculation Rules: in Chrome, Edge and Android, a link is fetched when hovered for about 200 ms or
  touched, so the click opens at once. Add `data-no-prefetch` to a link if opening it has side effects or is
  expensive (downloads, exports and `/files/` are already excluded). GET views must never change data.
- The service worker uses navigation preload, so page requests are not delayed by worker start-up.

## How it was measured

Playwright driving Google Chrome with Chrome traces (PipelineReporter frames, paint, raster, GPU and long tasks),
on two profiles:
- desktop: 1800 x 1050 CSS px at device scale 2 (Retina), like the owner's Mac
- phone: 412 x 915 at device scale 2.625, touch, CPU throttled 4x (a mid-range Android)

Interactions: scrolling the whole page down and up, collapsing and opening the sidebar (off-canvas on the phone),
opening the account menu and the Assistant side panel, and changing pages by clicking sidebar links. Server time
was measured as the time to first byte of each logged-in page (median of 5). A software-raster run (GPU off) was
used to make paint and raster costs visible on a fast Mac; it stands in for weaker GPUs.

## Results (December 2026, commit b2a5d8b and the topbar follow-up)

Live site, real data (97 students, 679 payments), 1 vCPU server.

**Server time per page** (inside the container, median of 8, no network). The "before" column is browser time to
first byte from India, about 40 ms of which is network.

| Page | Before | After | Queries before → after |
|---|---|---|---|
| Dashboard | 712 ms | 215 ms | 2,597 → 106 |
| Students | 472 ms | 175 ms | 1,262 → 36 |
| Payments | 103 ms | 29 ms | 192 → 13 |
| Collect fee | 48 ms | 8 ms | 102 → 13 |
| Collection statement | 206 ms | 60 ms | 386 → 28 |
| Accounts & reports | 186 ms | 34 ms | 756 → 65 |
| Driver home | 204 ms | 45 ms | 498 → 25 |
| Driver students | 199 ms | 43 ms | 495 → 22 |

**Changing pages** (click on a sidebar link to page loaded, desktop, live). Before: 320 to 1,000 ms. After, with
the hover prefetch: 87 to 144 ms (the page is already there when the click lands).

**Frames** (desktop 1800 px at 2x on a GPU Mac; trace counts of frames the compositor dropped):

| Interaction | Before | After |
|---|---|---|
| Collapse/expand sidebar (payments) | 24 dropped, 215 ms paint+raster | 2 dropped, 24 ms |
| Collapse/expand sidebar (other pages) | 55 to 309 ms paint+raster | 7 to 22 ms |
| Scroll whole page | 0 to 7 dropped | 0 to 3 dropped |
| Open/close Assistant panel, account menu | 0 to 4 dropped | 0 to 2 dropped |

With the GPU off (software raster, a stand-in for weak GPUs) opening the Assistant panel needed 192 to 232 ms of
raster work before and 50 to 68 ms after; collapsing the sidebar 305 to 435 ms before and 50 to 93 ms after.

**Look**: every view compared pixel by pixel differs by 0.2 to 0.8 (out of 255) on average (before/after pictures in
`screenshots/performance/`, demo data). The only visible change: once content scrolls under the topbar, the bar
turns near-opaque instead of frosted. The topbar now also sits 1 px above the viewport, which removes a
one-pixel seam of scrolled content that showed above it on phones with a fractional device scale (2.625).

## Dark mode re-check (December 2026)

The dark theme (docs/THEMES.md) only swaps CSS tokens: no new blurs, no new fixed or animated layers. Same
measurement as above, local demo data, desktop 1800 x 1050 at 2x and phone at 2.625x with 4x CPU throttling, before
(commit 6ac6b86, light) and after (light and dark):

| Interaction | Before (light) | After, light | After, dark |
|---|---|---|---|
| Scroll whole page, desktop (6 pages) | 0 to 2 dropped | 0 to 2 dropped | 0 to 3 dropped |
| Collapse/expand sidebar, desktop | 0 dropped | 0 dropped | 0 dropped |
| Open account menu / Assistant panel | 0 dropped | 0 dropped | 0 to 1 dropped |
| Scroll, phone (admin and driver) | 0 to 5 dropped | 0 to 5 dropped | 0 to 4 dropped |
| Page change, desktop (click to load) | 54 to 125 ms | 50 to 112 ms | 54 to 124 ms |

Switching theme is one repaint: `.theme-switching` turns transitions off for a frame, and charts are recoloured with
`chart.update('none')`.

## Glass redesign (December 2026)

The redesign (three palettes, docs/THEMES.md; grouped sidebar) measured with `scripts/perf_frames.py`: the same
profiles as above (desktop 1800 x 1050 at 2x; phone 412 x 915 at 2.625 with the CPU throttled 4x), local demo data,
the same machine. Before: commit 447ee29 (Porcelain). After: this branch, School Bus light (the default) unless noted.
Dropped frames are rAF gaps over 25 ms during the interaction.

| Interaction | Before | After, School Bus light | After, other palettes (bus dark, monsoon light, clear dark) |
|---|---|---|---|
| Scroll whole page, desktop (dashboard, students, payments, collection statement) | 0 to 3 dropped | 0 to 1 dropped | 0 to 2 dropped |
| Collapse/expand sidebar, desktop | 0 dropped, 75 ms paint+raster | 0 dropped, 86 ms | 0 dropped, 84 to 98 ms |
| Open a menu section (accordion), desktop | (new) | 0 dropped, 24 ms | 0 dropped, 23 to 25 ms |
| Account menu / Assistant panel, desktop | 0 dropped | 0 to 1 dropped | 0 to 2 dropped |
| Page change, desktop (click to load, with hover prefetch) | 21 to 59 ms | 40 to 53 ms | 27 to 60 ms |
| Scroll whole page, phone (4 pages) | 0 dropped | 0 dropped | 0 to 1 dropped |
| Drawer open/close, phone | 0 dropped, 131 ms paint+raster | 0 dropped, 177 ms | 0 to 1 dropped, 162 to 170 ms |
| Account menu, phone (3 runs each) | 3 to 4 dropped, worst 83 to 117 ms | 2 dropped, worst 117 to 133 ms | 2 to 3 dropped |
| Assistant panel, phone | 0 dropped | 0 dropped | 0 dropped |

Server time per page (local, median of 5, demo data) is unchanged: dashboard 41 → 40 ms, students 22 → 19 ms,
payments 14 → 14 ms, collect fee 4 → 4 ms, collection statement 11 → 12 ms, accounts 14 → 14 ms. The menu is built
from `balseva/nav.py` with no extra queries.

## Clean look and three new palettes (item 24, December 2026)

No decorative light: the fixed `body::before` mesh layer, the login blobs, shine edges and glossy gradients are gone,
and the sidebar, flyout and login card lost their blur (they are solid now). Measured with `scripts/perf_frames.py`,
same profiles as above, local demo data, the same machine. Before: origin/m1-core (97feb24), School Bus light.
After: this branch in School Bus light, Rose light, Marigold dark and Sandstone dark. Dropped frames are rAF gaps over
25 ms.

| Interaction | Before, School Bus light | After, School Bus light | After, Rose light / Marigold dark / Sandstone dark |
|---|---|---|---|
| Scroll whole page, desktop (dashboard, students, payments, collection statement) | 0 to 1 dropped | 0 to 4 dropped | 0 to 3 dropped |
| Collapse/expand sidebar, desktop | 0 dropped, 94 ms paint+raster | 0 dropped, 97 ms | 0 dropped, 95 to 107 ms |
| Open a menu section, desktop | 0 dropped, 25 ms | 0 dropped, 30 ms | 0 dropped, 27 to 29 ms |
| Account menu, desktop | 1 dropped, 77 ms | 0 dropped, 47 ms | 0 dropped, 43 to 50 ms |
| Assistant panel, desktop | 1 dropped, 53 ms | 0 dropped, 58 ms | 0 dropped, 58 to 62 ms |
| Page change, desktop (click to load) | 40 to 60 ms | 40 to 63 ms | 32 to 88 ms (one cold first load) |
| Scroll whole page, phone (4 pages) | 0 to 1 dropped | 0 to 1 dropped | 0 to 1 dropped |
| Drawer open/close, phone | 0 dropped, 184 ms | 1 dropped, 193 ms | 0 dropped, 155 to 180 ms |
| Account menu, phone | 4 dropped, worst 67 ms | 3 dropped, worst 67 ms | 2 to 3 dropped, worst 83 to 117 ms |
| Assistant panel, phone | 0 dropped, 247 ms | 0 dropped, 255 ms | 0 dropped, 219 to 229 ms |

The measuring scripts now save the palette and theme on the demo login and check the page shows them
(`perf_frames.py`, `ui_crawl.py`): before, a palette saved on the login silently overrode the requested one.
All within the targets above. Each new palette downloads one more font file (24 to 35 KB, latin; the -ext file only
when a rupee sign or accented letter is on the page), and only when that palette is on.
