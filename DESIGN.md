---
name: Bal Seva
description: The office and driver tool of a school bus operator. One glass layout, three palettes, light and dark.
colors:
  bus-chrome-yellow: "#f7b500"
  bus-chrome-yellow-night: "#ffc21a"
  bus-on-yellow: "#1a1300"
  bus-amber-ink: "#7a4800"
  bus-road-ink: "#17140d"
  bus-cool-ground: "#eceef1"
  bus-smoked-glass: "rgba(23, 20, 13, 0.92)"
  bus-night-ground: "#0e0d0a"
  monsoon-deep-teal: "#0a6b67"
  monsoon-lagoon: "#43c2b6"
  monsoon-ink: "#0c2a2f"
  monsoon-rain-ground: "#e4eced"
  monsoon-night-ground: "#061214"
  clear-system-blue: "#0a63d1"
  clear-night-blue: "#4d9bff"
  clear-ink: "#101521"
  clear-ground: "#eceef4"
  clear-night-ground: "#121419"
  pane-white: "rgba(255, 255, 255, 0.70)"
  paid-green: "#13703e"
  paid-green-fill: "#1e9e5a"
  pending-orange: "#b23f08"
  pending-orange-fill: "#ea6a1a"
  pending-amber: "#8f5200"
  due-red: "#b3261e"
  due-red-fill: "#dc3a30"
  info-teal: "#0b6a80"
typography:
  display:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, system-ui, sans-serif"
    fontSize: "28px"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-0.025em"
  figure:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, system-ui, sans-serif"
    fontSize: "28px"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.025em"
    fontFeature: "tnum"
  headline:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, system-ui, sans-serif"
    fontSize: "18px"
    fontWeight: 700
    letterSpacing: "-0.018em"
  title:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, system-ui, sans-serif"
    fontSize: "15.5px"
    fontWeight: 650
    letterSpacing: "-0.012em"
  body:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "tnum"
  label:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 600
  mono:
    fontFamily: "ui-monospace, SF Mono, Menlo, Consolas, monospace"
    fontSize: "12.5px"
rounded:
  xs: "8px"
  sm: "10px"
  control: "11px"
  md: "14px"
  lg: "16px"
  xl: "22px"
  pill: "999px"
spacing:
  phone-gutter: "16px"
  grid-gap: "16px"
  content-gap: "18px"
  card-pad: "20px"
  page-pad: "clamp(20px, 2.2vw, 40px)"
  sidebar: "280px"
  sidebar-rail: "76px"
  topbar: "64px"
components:
  button-primary:
    backgroundColor: "{colors.bus-chrome-yellow}"
    textColor: "{colors.bus-on-yellow}"
    rounded: "{rounded.control}"
    padding: "8px 15px"
    height: "38px"
    typography: "{typography.body}"
  button-ghost:
    backgroundColor: "rgba(255, 255, 255, 0.80)"
    textColor: "{colors.bus-road-ink}"
    rounded: "{rounded.control}"
    padding: "8px 15px"
    height: "38px"
  input:
    backgroundColor: "rgba(255, 255, 255, 0.86)"
    textColor: "{colors.bus-road-ink}"
    rounded: "{rounded.control}"
    height: "40px"
  card:
    backgroundColor: "{colors.pane-white}"
    rounded: "{rounded.lg}"
    padding: "{spacing.card-pad}"
  stat-lead:
    backgroundColor: "{colors.bus-chrome-yellow}"
    textColor: "{colors.bus-on-yellow}"
    rounded: "{rounded.lg}"
    padding: "17px 20px 16px"
  nav-item-active:
    backgroundColor: "{colors.bus-chrome-yellow}"
    textColor: "{colors.bus-on-yellow}"
    rounded: "{rounded.sm}"
    height: "40px"
  badge-paid:
    backgroundColor: "rgba(30, 158, 90, 0.12)"
    textColor: "{colors.paid-green}"
    rounded: "{rounded.pill}"
    height: "23px"
    padding: "0 9px"
---

# Design System: Bal Seva

## Overview

**Creative North Star: "The School Bus Livery"**

Bal Seva wears the bus. The default palette, School Bus, paints the app in chrome yellow and smoked window glass. Yellow marks what you act on. The sidebar is a dark tinted window in both modes. A thin yellow stripe runs under the top bar, like the band on the side of a bus.

Two more palettes share the same layout and the same parts. Monsoon is cool rain-grey glass with a deep teal; money fills like a water level. Clear Glass is neutral glass with a system blue, the familiar Mac and iPhone look. A user picks a palette and a mode (light, dark or system). Only colour tokens, the UI face and a few signature tokens change. Type scale, spacing, radii, motion and component anatomy never change.

The glass is calm and cheap to draw. Cards are translucent panes with a bright top edge and no blur. Real blur sits only on small fixed layers. Density is office-grade: 14px body, tabular figures, tables you can scan. The system rejects the category default of a white SaaS shell with a blue accent and a pastel mesh; Clear Glass is that look on purpose, as the plain option, never the default.

**Key Characteristics:**
- One layout, three palettes, each light and dark. Six token sets, one component sheet.
- Chrome yellow with black text for primary action in School Bus.
- Translucent panes over a painted mesh ground; blur only on small fixed layers.
- Figures first: large, tabular, narrowed in School Bus.
- Status colours mean one thing in every palette: green paid, orange or amber pending, red due.
- WCAG AA in every palette and mode, checked by a test.

## Colors

Each palette sets a few base colours per mode in `scripts/build_tokens.py`. Everything else (soft fills, lines, fields, wells, chart and Bootstrap values) is derived the same way for every palette. `balseva/static/css/tokens.css` is the generated, normative output. The hex values above are the base colours.

### Primary
- **Chrome Yellow** (bus-chrome-yellow; bus-chrome-yellow-night in dark): School Bus primary. Primary buttons, the selected sidebar item, the lead dashboard card, the current month's chart bar, the livery stripe, the avatars and the status tile on the offline and error pages. Always with near-black text (bus-on-yellow).
- **Amber Ink** (bus-amber-ink): School Bus link and receipt-number colour on light. Yellow itself is never text on a light ground. In dark, links use a pale yellow (`--primary-text`).
- **Deep Teal** (monsoon-deep-teal; monsoon-lagoon in dark): Monsoon primary, with white text on light. Fills the lead card's water level, meters and chart bars.
- **System Blue** (clear-system-blue; clear-night-blue as focus and accent in dark): Clear Glass primary, with white text.

### Secondary
- **Smoked Glass** (bus-smoked-glass): the School Bus sidebar and collapsed-rail flyout, in both modes. Monsoon and Clear Glass use a light frost sidebar instead (`--side-bg`), dark frost in dark mode.

### Tertiary
- **Status set.** Paid green (paid-green text, paid-green-fill for dots and bars). Pending: orange in School Bus (pending-orange, pending-orange-fill), amber in Monsoon and Clear Glass (pending-amber and its fill). Due red (due-red, due-red-fill). Info teal for "upcoming". Each status has a text colour, a `-fill`, a `-soft` background and a `-line` border token.

### Neutral
- **Grounds**: bus-cool-ground, monsoon-rain-ground and clear-ground in light; bus-night-ground, monsoon-night-ground and clear-night-ground in dark. Each ground carries a four-stop radial mesh (`--mesh-1..4`): one warm yellow field top-left in School Bus, rain teal and blue in Monsoon, soft blue and lilac in Clear Glass.
- **Inks**: bus-road-ink, monsoon-ink, clear-ink for text; `--text-2` and `--text-3` for secondary and tertiary text.
- **Panes**: pane-white (70% white in School Bus light; 62% in Monsoon, 72% in Clear Glass). Dark panes are the ground tinted at 74 to 78%.
- **Photo stage**: `--media-stage`, a near-black tinted by the palette's ink (light) or ground (dark), behind photos in a viewer (the odometer lightbox) in every mode, so a dark dial photo is never framed in white. `--media-bg` stays for thumbnails.
- **Lines**: `--hairline` (text at 9 to 10%) for dividers; `--border-glass` (white at 80% light, 8% dark) for pane edges; `--border-strong` for ghost buttons and fields.

### Named Rules
**The Livery Rule.** In School Bus, yellow marks only what you act on or what matters now: primary actions, the current page, the lead figure, the current month. Text on yellow is near-black. Pending is orange, never yellow, so status never reads as brand.

**The Palette-Blind Component Rule.** Components read tokens only. Each palette's signature is a token too (`--livery`, `--side-bg`, `--lead-bg`, `--meter-fill`, `--bar-gloss`, `--chart-style`, `--chart-now`). No CSS rule checks which palette is on.

**The One Meaning Rule.** Green is paid, orange or amber is pending, red is due, in every palette and mode. Brand colour never stands in for a status.

**The AA Per Palette Rule.** Every text and background pair passes WCAG AA in all six palette and mode sets: 4.5:1 for text, 3:1 for status dots, chart series, icons, the focus ring and field borders. Pairs are measured over the brightest part of the mesh. `tests/test_theme_contrast.py` enforces it.

## Typography

**Display Font:** Archivo in School Bus, Figtree in Monsoon, Inter in Clear Glass (with -apple-system, Segoe UI, system-ui)
**Body Font:** the same face as display; one face per palette
**Label/Mono Font:** ui-monospace stack, for receipt numbers only
**Indic faces:** Noto Sans Devanagari and Noto Sans Bengali sit in front of the UI face (`--font-sans`), limited by unicode-range

**Character:** One sans per palette, carried by weight and size, not by pairing. School Bus narrows Archivo for headings (92% width) and figures (88%), like bus lettering. The other palettes keep normal width.

### Hierarchy
- **Display** (700, 28px, 1.15, -0.025em): page titles. 24px on phones. The driver home greeting uses 30px.
- **Figure** (700, 28px; 30px on the dashboard's top row, 24 to 23px on phones; tabular): KPI values, amount heroes, the big money input. The rupee sign is 0.62em, 600, in `--text-2`.
- **Headline** (700, 18px): sheet and dialog titles.
- **Title** (650, 15.5px, -0.012em): card headers. The top bar page name is 16px, 650.
- **Body** (400, 14px, 1.45, tabular figures on): everything else. Secondary lines are 13 to 13.5px in `--text-2` or `--text-3`.
- **Label** (600, 12.5px, sentence case, `--text-3`): table headers, form labels (13px), chart axes (12px).
- **Mono** (12.5px): receipt numbers in tables.

### Named Rules
**The Figures First Rule.** Money is the largest thing in its card. Every number is tabular. Amounts align right in tables.

**The Matra Room Rule.** Hindi and Bangla get line-height 1.6 for body and 1.4 for headings. Letter-spacing and uppercase are off for them. Pills, chips and buttons grow with the text instead of a fixed height (`i18n.css`).

## Layout

A fixed app shell. On desktop: a sticky sidebar (280px) on the left, collapsible to a 76px icon rail, and a sticky top bar (64px). Content sits in a centred column up to 1600px wide with `clamp(20px, 2.2vw, 40px)` side padding, 28px top and 56px bottom.

Content is a single-column grid with an 18px gap. KPI rows are four equal columns with a 16px gap; two columns below 1200px and on phones (10px gap). The dashboard adds a strip of four secondary figures in one pane, split by hairlines, not four more cards. Charts sit beside lists in a wide-plus-narrow pair.

Card padding is 20px (16px on phones). Table cells are 11px by 16px; dense tables 7px by 16px.

Below 992px the sidebar becomes an off-canvas drawer, `min(300px, 86vw)`, over a scrim. Content padding drops to 16px. Drivers get a floating tab bar (66px tall, 10px from the edges, 22px radius) on phones only. Fields are 16px on phones so iOS does not zoom.

The layout breakpoints are Bootstrap's: 768px, 992px and 1200px.

## Elevation & Depth

Depth comes from translucency over a painted ground, plus soft, diffuse shadows. The mesh is painted once on a fixed `body::before` layer. Panes are translucent with a 1px white top highlight (`inset 0 1px 0 var(--highlight)`) and a glass edge. In light mode, shadows are tinted with the palette's ink; in dark mode they are black.

### Shadow Vocabulary
- **Rest** (`--shadow-1`: `0 1px 2px` ink 5%, `0 6px 20px -10px` ink 16%): cards, empty-state icons, thumbnails.
- **Float** (`--shadow-2`: `0 2px 6px` ink 6%, `0 18px 40px -14px` ink 24%): toasts, the phone tab bar, the offline banner.
- **Overlay** (`--shadow-3`: `0 4px 12px` ink 8%, `0 36px 80px -20px` ink 36%): menus, the flyout, sheets, the login card, the phone drawer.

### Named Rules
**The Small Fixed Layer Rule.** Backdrop blur (20px, saturate 160%) goes only on small fixed layers that nothing large scrolls through. On desktop: the sidebar, the top bar, the collapsed-rail flyout, dropdown menus, toasts and the login card. On phones: the top bar and the tab bar. Never on cards, tables or anything that scrolls.

**The Solid Slider Rule.** Large sliding layers are solid. The phone drawer uses `--side-solid`, the phone account menu uses `--overlay-bg`, the Assistant panel uses `--overlay-dim-bg`. A blur under the phone drawer doubled its raster time on a throttled phone.

**The Solid Fallback Rule.** Every blurred layer has a solid token behind it. It is used when `backdrop-filter` is missing and under `prefers-reduced-transparency`. Under reduced transparency, cards turn solid too.

**The Scrolled Bar Rule.** The top bar is frosted at rest and turns near-opaque (`--topbar-bg-scrolled`) once content scrolls under it. An IntersectionObserver sets this, never a scroll listener.

## Shapes

Soft, consistent corners. Radii come from one scale shared by every palette: 8px for small items (sub-menu links, menu items), 10px for icon buttons, nav rows and the search box, 11px for buttons and fields, 14px for menus, alerts and wells, 16px for cards and toasts, 22px for sheets and the tab bar, 24px for the login card and the top of phone sheets. Pills (999px) are for status badges, chips, the user button and quick-amount chips. Avatars are circles.

Borders are 1px. Hairlines divide; glass edges outline panes. A dashed 1.5px border in `--primary-dash` marks a photo drop zone. The School Bus livery stripe is a 3px inset bottom shadow on the top bar, not a border.

## Components

### Buttons
Tactile and quiet. They press in and never bounce.
- **Shape:** 11px radius; 38px tall (small 30px, 9px radius; large 52px, 14px radius).
- **Primary** (`.btn-brand`): a gentle top-to-bottom gradient from `--btn-primary-top` to `--primary`, a 1px `--primary-strong` edge, a white inner highlight. Text is `--on-primary`: near-black in School Bus, white in Monsoon and Clear Glass. 600 weight, 14px, padding 8px 15px.
- **Hover / Focus:** brightness 1.05. Active: flat `--primary-strong` and scale 0.97. Focus is a 2px `--focus` outline, 2px offset.
- **Ghost** (`.btn-ghost`): `--btn-ghost-bg` with a `--border-strong` edge and the top highlight. Used for every secondary action.
- **Plain, danger ghost, solid success:** plain is text in `--primary-text`; danger ghost uses the danger soft fill and line; solid green (`--success-btn`, white text) is for approve.

### Chips and badges
- **Status badge:** a 23px pill, 12px 650 text, a 6px dot in the text colour, the status soft fill and line.
- **Chip:** a 32px pill on `--control-bg` with a hairline. Used for the session chip and quick amounts. A selected quick amount takes the primary soft fill.

### Cards / Containers
- **Corner Style:** 16px.
- **Background:** `--surface`, translucent, no blur.
- **Shadow Strategy:** Rest shadow plus the inner top highlight.
- **Border:** 1px `--border-glass`.
- **Internal Padding:** header 16px 20px 12px, body 4px 20px 20px, footer 11px 20px on a soft well.

### Lead stat card
The signature card (`.stat.lead-card`; not `.lead`, which is a Bootstrap class): the first KPI on a dashboard and the driver's pending total. School Bus: solid chrome yellow with near-black text and a black meter. Monsoon: a water level, a teal fill up to 34% of the pane with clear glass above. Clear Glass: a plain pane with a blue meter. All three come from `--lead-bg`, `--lead-text`, `--lead-track` and `--lead-fill`.

### Inputs / Fields
- **Style:** 40px tall, 11px radius, `--field-bg` (white 86% light, black 28% dark), 1px `--field-border`.
- **Focus:** border turns `--focus`, plus a 3px `--primary-ring` halo. Background goes solid.
- **Error / Disabled:** error border `--danger-fill` with a 3px danger soft halo and a message in `--danger`. Disabled and read-only use `--surface-sunken`.
- **Segmented control:** an 11px track in `--seg-track`; the selected segment is a raised white (dark: lifted) pill with `--seg-on-shadow`.

### Navigation
- **Sidebar:** grouped sections. Each section is a 40px row: icon, label, count, chevron. One section is open at a time. The current page's section opens on load. The sub-menu hangs from a 1px guide line, with 34px links at 13.5px.
- **States:** hover `--side-hover`. The current page is a filled pill in `--side-active-bg` (yellow with black text in School Bus; a soft tint in the others). Counts are warning pills; they hide when their section is open.
- **Collapsed rail:** icons only. A section opens a flyout of its links: a small fixed panel in `--side-solid`, 14px radius, Overlay shadow, growing from its trigger.
- **Top bar:** breadcrumb and page name, search with a `/` key hint, session chip, assistant, theme and user menu. School Bus adds the livery stripe.
- **Phone:** the sidebar becomes a solid drawer. Drivers get the floating tab bar; the active tab icon sits in a primary pill.

### Palette swatch
A tiny drawing of the app (sidebar, top bar, lead card) in each palette's own colours. Used on Settings, Appearance as full cards, and as 44px swatches in the user menu (text only on phones). The selected card gets a 1px `--focus` ring and a filled check.

### Charts
Chart.js reads the chart tokens (`--chart-1..5`, `--chart-now`, `--chart-grid`, `--chart-axis`). Bars have 6px corners. School Bus bars are dark ink with the current month in yellow. Monsoon bars are glass tubes: a gradient lightening to the top and a bright 2px meniscus line. Upcoming months are hollow outlines. Charts never animate in. They recolour in place when the palette or mode changes.

### Motion
Ease-out quint (`cubic-bezier(.23, 1, .32, 1)`) at 140ms for hover and press, 200ms for menus, the accordion and the flyout, 320ms for sheets, toasts and the drawer. Only transform and opacity move. The desktop sidebar collapses instantly. Reduced motion cuts all of it to 1ms. Switching palette or mode turns transitions off for one frame.

## Do's and Don'ts

### Do:
- **Do** take every colour from a token. To add one, edit `scripts/build_tokens.py`: add a derived value in `derive()`, or a base colour to all six palette and mode entries in `P`. Then run `.venv/bin/python scripts/build_tokens.py`. Never edit `tokens.css` by hand; `tests/test_theme_contrast.py` fails when it is stale.
- **Do** run `tests/test_theme_contrast.py` after any colour change. It must pass in all six sets.
- **Do** make a new palette signature a token, so `glass.css` stays palette-blind.
- **Do** put dark-only CSS inside `@media screen { :root[data-theme="dark"] ... }`, so print stays light.
- **Do** keep blur on small fixed layers, with a solid token behind each one.
- **Do** animate only transform and opacity, 140 to 320ms, ease-out.
- **Do** use `--primary-text` for links and text accents; `--primary` is for fills.
- **Do** test long Hindi and Bangla labels in pills, buttons and nav rows.

### Don't:
- **Don't** put a backdrop blur on cards, tables, scrolling content, the phone drawer, the phone account menu or the Assistant panel.
- **Don't** use `background-attachment: fixed` or animate the background.
- **Don't** transition width, height, margin, top/left or box-shadow.
- **Don't** use yellow for pending or warnings in School Bus. Pending is orange.
- **Don't** set text in chrome yellow on a light ground, or white text on yellow.
- **Don't** check the palette in component CSS (no `[data-palette]` selectors outside tokens.css).
- **Don't** hard-code a colour in templates or inline styles.
- **Don't** add letter-spacing or uppercase to text that may be Hindi or Bangla.
