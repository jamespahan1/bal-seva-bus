---
version: 1
slug: "balseva-templates-base-html"
primary_target: "balseva/templates/base.html"
related_targets: ["balseva/templates/dashboard.html","balseva/templates/driver/home.html"]
---

# Surface brief: Bal Seva app shell (admin panel + driver phone)

Scope: every signed-in admin and driver page, login, error and offline pages. Mode: Operate.
Audience and job: office staff collecting fees, approving driver entries and checking dues at a desk (Retina Mac,
~1800 px); drivers on mid-range Android phones outdoors. Constraint: 60 fps; blur only on small fixed layers.
Chosen by the owner on 2026-12-08 from three comps (A Monsoon, B Livery, C Clear): B.

## Direction contract

THESIS: The app wears the school bus's livery: chrome yellow and smoked window glass. It refuses the category
default of a white SaaS shell with a blue accent and a pastel mesh.

OWN-WORLD: Chrome-yellow (#f7b500 light, #ffc21a dark) carries primary actions, the selected menu item, the lead
figure and the current month; black text on yellow. The sidebar is dark smoked glass (window tint) in both themes,
the top bar is frosted glass with a 3 px yellow livery stripe along its bottom edge. Ground: flat cool grey (light) /
near-black warm (dark); no glows or washes (item 24, the No Spotlight Rule). Cards are near-solid panes with a
hairline edge, no blur, no shine. Text links and receipt numbers in dark amber-brown on light, yellow on dark. Status: green paid, orange
pending (never yellow), red due. Archivo, narrowed (wdth 90) for figures and headings.

STORY: Staff see what came in, what is due and what waits for them, then act: collect, approve, review.
Drivers see their pending total and record a collection in one tap.

FIRST VIEWPORT: Smoked sidebar left (288 px; 8 grouped sections, current one open, current page in a yellow pill);
frosted top bar with breadcrumb, search, session chip, assistant, theme, avatar, yellow stripe beneath. Content:
greeting + primary yellow "Collect fee" top right; KPI row led by a yellow "Collected this month" card with a
progress meter; chart (dark bars, current month yellow) beside the approvals list; recent payments table.

FORM: assigned list position 2 of 7 grounded candidates (Impeccable's pick, chosen by the owner); seed:ef4c898e8e2e1491.
Signature interaction: the sidebar accordion (one section open, chevron turns, sub-menu slides open with
transform/opacity) and the collapsed rail's flyout panel of smoked glass. Motion grammar: 160-220 ms ease-out,
transform and opacity only, none under reduced motion.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
