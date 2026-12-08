# Product

<!-- impeccable:product-schema 1 -->

> Written from the owner's brief (relayed by the coordinator, December 2026) and the repository docs. The
> interview step ran as a worker without a direct line to the owner; facts marked *(inferred)* come from code and
> docs and were not confirmed in an interview.

## Platform

web

## Users

- **Office staff (superadmin, admin, accountant)** of a school bus operator in India, at a desk on a Mac or
  Windows laptop (the owner works on a Retina Mac at about 1800 px wide). Daily jobs: collect fees at the counter,
  approve driver collections, check dues, record fuel and expenses, look at accounts and reports, message parents
  on WhatsApp.
- **Drivers** on mid-range Android phones, outdoors and on the move, often in bright daylight or at dawn and dusk.
  Jobs: see the students on their bus and their pending fees, record a collection, upload fuel and repair bills.
  Their connection drops; entries queue offline.
- Users read English, Hindi or Bangla.

## Product Purpose

Bal Seva runs the school bus business: students, routes and stops, monthly fees, receipts, driver collections with
office approval, fuel and maintenance costs, double-entry accounts, reports and parent messaging. It replaced a
single-page app. Success is the office finishing the day's money work quickly and correctly, and the owner trusting
the numbers at a glance.

## Positioning

One operator's own tool, built around how this fleet actually runs: dues counted only up to the current month,
driver-collected cash that the office approves, fuel mileage per bus, and receipts in the parent's language. *(inferred)*

## Operating Context

- Server-rendered Flask + Jinja pages with HTMX, Bootstrap 5, Chart.js, Bootstrap Icons, vendored. PWA for drivers
  (installable, offline queue, push).
- Receipts and statements are PDFs (ReportLab) and Excel exports; printing is always light.
- Live at balsevatransport.online on a 1 vCPU server.

## Capabilities and Constraints

- Roles: superadmin, admin, accountant, driver (`balseva/permissions.py`). Some menu items depend on role and settings.
- Light / Dark / System theme saved per user, applied before first paint (docs/THEMES.md).
- English / Hindi / Bangla (docs/I18N.md). Every visible string is translated; tests fail on unmarked text.
- Performance budget: "butter smooth 60 fps" on the owner's Mac at 2x and on a mid-range phone (docs/PERFORMANCE.md).
  Large live blurs caused lag before.

## Brand Commitments

- Name: Bal Seva. Bus mark icon (`static/icons/`).
- The owner asked for: a professional **glass** look (not gimmicky), **light and dark** modes, a sidebar that is
  **not congested**, with **main menus that branch into sub-menus**.

## Evidence on Hand

- Demo data only (`flask seed-demo`, invented names). Never show real children's names in screenshots.

## Product Principles

1. The day's money work comes first: collect, approve, check dues, in as few steps as possible.
2. Numbers must be trustworthy at a glance: amounts, status colours and dates are never ambiguous.
3. Works the same in three languages and both themes.
4. Smooth on modest hardware; no effect is worth dropped frames.
5. Drivers get a phone tool, not a shrunken office.

## Accessibility & Inclusion

WCAG AA contrast in both themes (tested), keyboard and screen reader use of the navigation, reduced motion honoured,
Indic scripts need extra line height.
