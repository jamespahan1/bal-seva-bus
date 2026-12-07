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
- No `backdrop-filter` on large or long-lived layers (sidebar, topbar, tab bar, sheets, side panels). At Retina
  resolution a blur is re-rendered on every scroll frame. Use the blur-free tokens in tokens.css instead
  (`--surface-frost-solid`, `--topbar-bg`, `--topbar-bg-scrolled`, `--tabbar-bg`, `--overlay-bg`, `--overlay-dim-bg`).
  Small, short-lived layers (dropdown menus, toasts, photo captions, the login card) may keep a blur.
- Never use `background-attachment: fixed`: it repaints the page on every scroll frame. The mesh background is
  painted once on the fixed `body::before` layer.
- Animate only `transform` and `opacity`. Do not transition `width`, `height`, `margin`, `box-shadow` or
  `top/left`; they re-lay out or repaint every frame. The desktop sidebar collapses instantly for this reason.
- No scroll or resize listeners: use an IntersectionObserver (see the topbar `.scrolled` marker in app.js) or a
  ResizeObserver.
- Charts: `chart-theme.js` turns Chart.js animation off; do not turn it back on per chart.
- `prefers-reduced-motion` is honoured globally in porcelain.css.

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

See the results below.
