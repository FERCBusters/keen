---
name: Keen (Key Evidence ENgine)
description: Evidence-first ISMS workspace in soft tinted glass, themed by a single accent palette
colors:
  accent: "#004987"
  accent-deep: "#003768"
  accent-wash: "#e4f2ff"
  accent-rgb: "0,73,135"
  accent-contrast: "#fff"
  link-hover: "#002c57"
  canvas: "#f1f6fc"
  ink: "#1f1f2a"
  muted: "#5e5e75"
  chart-tint: "var(--keen-accent-rgb)"
  flow-hint: "#6a5fae"
  dark-ink: "#edf0f6"
  dark-canvas: "#141820"
  dark-panel: "#202631"
  dark-panel-2: "#29313e"
  dark-border: "#465061"
typography:
  body:
    fontFamily: "ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Ubuntu, Cantarell, Noto Sans, Arial"
    fontSize: "1rem"
    fontWeight: 400
  kpi-value:
    fontFamily: "ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Ubuntu, Cantarell, Noto Sans, Arial"
    fontSize: "22px"
    fontWeight: 700
    letterSpacing: "-0.2px"
  label:
    fontFamily: "ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Ubuntu, Cantarell, Noto Sans, Arial"
    fontSize: "12px"
    fontWeight: 400
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', monospace"
    fontSize: "12.5px"
rounded:
  pill: "999px"
  card: "18px"
  media: "14px"
  nav-link: "10px"
  toggle: "8px"
spacing:
  container-tight: "max-width 1400px"
  kpi-padding: "14px 16px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-contrast}"
    rounded: "0.375rem"
    size: "Bootstrap .btn (0.375rem 0.75rem)"
  button-primary-hover:
    backgroundColor: "{colors.accent-deep}"
    textColor: "{colors.accent-contrast}"
  button-outline-primary:
    textColor: "{colors.accent-deep}"
    backgroundColor: "transparent"
    rounded: "0.375rem"
  card:
    backgroundColor: "#fff"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
  card-header:
    backgroundColor: "linear gradient rgba(0,73,135,0.10) → rgba(0,73,135,0.02)"
    textColor: "{colors.ink}"
  kpi:
    backgroundColor: "rgba(255,255,255,0.78)"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
    padding: "{spacing.kpi-padding}"
  badge-soft:
    backgroundColor: "rgba(0,73,135,0.10)"
    textColor: "{colors.accent-deep}"
    rounded: "Bootstrap .badge"
  badge-chip:
    backgroundColor: "rgba(31,31,42,0.04)"
    textColor: "{colors.ink}"
  tag-pill:
    backgroundColor: "rgba(0,73,135,0.14)"
    textColor: "{colors.accent-deep}"
    rounded: "{rounded.pill}"
    padding: "3px 10px"
---

# Design System: Keen (Key Evidence ENgine)

## Overview

**Creative North Star: "The Tinted Glass Console"**

Keen's interface is a calm, airy, quietly confident stack of soft panels in a single accent colour.

- The page canvas is a flat tinted wash (`#f1f6fc` under the default palette).
- On it sit glassy, gently lifted cards with large rounded corners (18px) and accent-tinted translucent borders.
- One accent is the system's single voice: **Archival Ink** `#004987` in the shipped default. It tints card headers, badges, table rules, graph links and the fixed navbar alike, always as a wash or rgba tint, never as heavy decoration.
- Depth comes from translucency (white surfaces at 0.70–0.95 opacity) and diffuse low shadows, not from crisp layer boundaries.

**Themes.** The accent palette is swapped wholesale by `data-theme` on `<html>`: ink (default), ocean, forest, sunset, rose, slate and teal. Each has a `-dark` variant, persisted as one account preference. Components never hard-code accent hex values. They reference `--keen-accent*` variables, with Bootstrap's `--bs-primary` bound to the same variables. A theme change therefore re-colours the entire console without layout changes.

**Type and density.** Typography is the platform's own voice: a system sans stack and Bootstrap's hierarchy. Numbers, identifiers and evidence text use a compact monospace face. Density is mild, with generous card padding but compact table type (12px helper labels, 12.5px mono).

**Provenance.** Most of this system lives in the adjacent **mosp-design-system** repository.

- Its `src/css/00-…css` through `90-…css` files are bundled by `scripts/build.mjs` into `dist/styles.css`.
- That file is vendored into Keen as `/vendor/mosp-design-system/styles.css`, and imported from `services/ui/public/styles.css`.
- Shared behaviour, such as the navbar, sorting, toasts and date formatting, ships in `dist/app.js`.

Keen's own `styles.css` adds page-specific refinements on top, and never redefines shared tokens. New visuals that are generic across FERCBusters apps belong in mosp-design-system. Anything Keen-specific belongs in Keen's `styles.css`.

**Key characteristics:**

- One accent voice, applied as rgba washes and tints over near-white translucent surfaces.
- Soft, large radii: 18px for cards, KPIs and the tabs rail, 14px for media, 10–12px for controls, and 999px for pills and chips.
- Depth by translucency plus a diffuse ambient shadow (`0 10px 30px rgba(20,20,40,0.06)`).
- System sans typography, with mono for identifiers, JSON and event payloads.
- Full themability through `--keen-accent*` variables, with seven palettes and dark variants.
- A Bootstrap 5 base (components, grid, utility classes), with tables as the primary data surface.

## Colors

The palette is one accent hue plus dark ink neutrals, on a tinted off-white canvas. Every other role is derived by alpha-tinting the accent or the ink.

### Primary

- **Archival Ink** (`#004987`, accent, rgb `0,73,135`): the system's single colour voice. It is used for the navbar background, primary buttons, card-header gradients, badge and chip washes, table header rules, graph links and brushes, and focus rings. It is solid only on the navbar and primary buttons, and everywhere else at 0.06–0.24 alpha over white.
- **Ink Wash** (`#e4f2ff`, accent-100): the selected-tab and active-state tint (for example, the light tabs background).

### Neutral

- **Page Canvas** (`#f1f6fc`, `--bs-body-bg`): the flat, theme-bound tinted body background.
- **Ink** (`#1f1f2a`, `--keen-ink`): body text, chart-agnostic darks and chip text.
- **Ink Muted** (`#5e5e75`, `--keen-muted`): helper labels, KPI labels and small muted text (12px).
- **Deep Accent** (`#003768`, accent-700) and **Link Hover** (`#002c57`): links, and pressed and hover states.
- **White surfaces**: cards, KPI blocks and comment threads, at 0.70–0.92 opacity for the glass feel.

### Other palette themes

Each `data-theme` replaces the accent family and canvas tint in one move:

| Theme | Accent |
|---|---|
| ocean | `#2563eb` |
| forest | `#16a34a` |
| sunset | `#f97316` |
| rose | `#db2777` |
| slate | `#475569` |
| teal | `#0f766e` |
| purple | `#7e57c2` |

Each has matching `-700`, `-100`, `-rgb`, hover and canvas values. Each uses white-on-accent contrast, except sunset, whose contrast colour is `#111827`.

### Dark appearance

`data-bs-theme="dark"` keeps the accent hue but replaces the light surfaces:

- canvas `#141820`, panels `#202631`, tertiary `#29313e`, border `#465061`,
- ink `#edf0f6`, muted `#b7bfce`,
- accent-100 becomes a `color-mix` of accent and panel.

Cards, modals, dropdowns, tables, inputs and KPIs are remapped centrally in `90-taxonomy-and-utilities.css`.

### Named Rules

**The One Voice Rule.** A single accent owns the identity. Never introduce a second decorative hue. Role semantics outside the accent (risk score pills, and Bootstrap success, warning and danger states) are the only sanctioned exceptions.

**The Wash-Not-Solid Rule.** The accent colour is solid only on the navbar and primary buttons. Every other use of the accent is an rgba tint over white, or the wash.

## Typography

**Body font:** the system sans stack (`ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Ubuntu, Cantarell, Noto Sans, Arial`). No webfont is loaded. Bootstrap 5 supplies the scale.

**Label and mono font:** a compact mono stack (`ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace`) at 12.5px for the `.mono` utility. It is used for IDs, tokens, JSON and event payloads.

**Character:** platform-native and unassertive. Hierarchy, not personality, does the work.

### Hierarchy

- **Emphasis (KPI value)** (700, 22px, -0.2px): metric numbers on KPI blocks.
- **Title** (600–700, 1rem+): page headings via Bootstrap headings, and card titles. Sticky table headers are 700, in slightly reduced ink.
- **Body** (400, 1rem): the default. Table cells and wrap-dense text run vertically, top-aligned.
- **Label** (400, 12px, `--keen-muted`): helper and KPI labels (`.kpi .label`, `.small-muted`).
- **Nav** (Bootstrap defaults, 0.8–0.95rem, white on accent): navbar brand and links.
- **Data labels (SVG)** (600–700, 10–16px): D3 node, axis and legend labels, via the `.viz-axis` and `.viz-legend` classes.

**The Document-Ink Rule.** Authored rich text (policy documents, minutes, audit findings) reads as one ink. Headings carry hierarchy through size, weight and italic alone (`var(--bs-body-color)`), never through per-level colours. Colour inside document content means semantic status, and nothing else.

### Named Rules

**The System-Stack Rule.** No webfonts. Faces come from the platform. Express hierarchy through weight and size, not through type purchases.

## Layout

Pages use the Bootstrap 5 grid and utilities, on mostly static HTML pages. There is no SPA framework: each page is its own HTML with a module script.

- The standard container uses `.container-tight` (max-width 1400px) for dense working surfaces.
- The fixed-top navbar (`.navbar-keen`) has a JS-measured height (`--ui-nav-height`), used by body padding and sticky table headers. Pages pin content beneath it.
- Spacing follows Bootstrap rhythm. KPI blocks pad `14px 16px`.

**Sticky affordances** are a first-class pattern:

- a sticky `<thead>` under the navbar,
- `.keen-sticky-topblock` (blurred 8px backdrop, bottom hairline) for pinned filter rows, and
- `body.keen-sticky-disabled`, which opts a page out.

**Responsive behaviour** follows Bootstrap breakpoints. Below 1400px, the navbar groups stack into the collapsed bar. Below 992px, tables switch from sticky headers to horizontal scroll wrappers.

## Elevation & Depth

Gently lifted and ambient. Depth is the glass model:

- translucent white surfaces (0.70–0.95) over the tinted canvas,
- defined by accent-tinted translucent borders,
- with diffuse, low-opacity shadows (near-black cool-neutral anchors, opacity 0.04–0.22) giving soft presence rather than structure.

Nothing flies high. The one intentional exception is the fixed accent navbar, with its visible glow.

### Shadow Vocabulary

- **Surface presence** (`0 10px 30px rgba(20, 20, 40, 0.06)`): resting cards.
- **Primary action / KPI** (`0 10px 22px rgba(20, 20, 40, 0.05)`): KPI blocks.
- **Navbar glow** (`0 6px 18px rgba(var(--keen-accent-rgb), 0.22)`): the fixed navbar, accent-tinted.
- **Media lift** (`0 8px 18px rgba(20, 20, 40, 0.06)`): evidence images and PDF cards.
- **Toolbar float** (`0 6px 18px rgba(15, 23, 42, 0.12)`): the graph zoom control pill.
- **Hover rise** (`translateY(-2px)` + `0 0.65rem 1.5rem rgba(15, 23, 42, 0.1)`): home explorer entry and node cards.

### Named Rules

**The Ambient-Only Rule.** Shadows signal that a surface exists above the canvas, not that it is more important. Strong accent shadows are reserved for the navbar. Everything else barely lifts.

## Shapes

Soft and generous.

| Element | Radius |
|---|---|
| Cards and KPI blocks | 18px |
| Media frames, graph cards, comment posts | 12–14px |
| Admin rails and their nav links | 14–18px |
| Nav links | 10px |
| Small toggles | 8–10px |
| Pills and chips (tags, tab buttons, score pills, zoom buttons) | 999px |

**Distinctive geometry.**

- Translucency as material: a surface is white at partial alpha.
- Accent borders are always 1px alpha-tinted lines (0.16–0.55).
- Dashed, accent-tinted guides mark tree child-edges.
- Circular dot markers sit inside tag pills.

Borders carry the definition. Backgrounds rarely change for state. Instead they deepen by a small alpha step on hover and selection (0.06 → 0.08 → 0.16 → 0.22 → 0.4/0.65).

**The Side-Marker Rule.** A semantic category marker on a panel or list row (documentation callouts, story-node kind markers, framework section rows) is a single 4px to 5px marker on one side of a rounded panel.

- Always write it with `border-inline-start`, never `border-left` or `border-right`, so the idiom follows reading direction.
- Its colour belongs to the token's semantic state: the theme accent, Bootstrap status colours, or per-entity hue variables such as `--section-hue` and `--framework-hue`. Never use a free decorative tint.

## Components

Rounded soft blocks on Bootstrap 5 primitives. All shared component styling is owned by mosp-design-system, and themed via `--keen-accent*`.

### Buttons

- **Shape:** the Bootstrap 5 default radius (0.375rem), tinted with the theme.
- **Primary:** solid accent `--keen-accent` with `--keen-accent-contrast` text. Hover and active drop to `--keen-accent-700`. The focus ring uses the accent rgb.
- **Outline primary:** accent-700 text and a 55% alpha accent border. Hover fills with solid accent. Disabled keeps the outline at lower alpha, with no fill.
- **On-accent (navbar):** white ghost controls, with a 0.16 alpha white hover pill and light borders on inputs and buttons.
- **Hover and focus:** standard Bootstrap transitions. There is no custom motion language beyond a 120ms ease, used by pills and hover-rise cards.

### Chips and badges

- **badge-soft:** accent wash background (0.10), accent-deep text, a 1px 0.24 alpha accent border, weight 600.
- **badge-chip:** a near-invisible ink wash (0.04) and a hairline ink border.
- **badge-source:** a deterministic per-source tint via `--src-rgb`, with a tinted background and text in the raw rgb of the source hue. It is not theme-bound, since sources keep their identity across themes.
- **tag:** a 999px pill, accent wash 0.14, accent-deep text, and an optional `.dot` colour marker. Semantic taxonomy pills can be recoloured per capability via `--cap-color`, with `color-mix` relationships. The selected state deepens to a 0.22 background.
- **score-pill:** semantic risk colours (green `#198754`, yellow `#ffc107` with dark text, red `#dc3545`). This is the sanctioned exception to the One Voice Rule.

### Cards and containers

- **Corner style:** 18px, matched by Bootstrap card-part variables.
- **Background:** white (or `--bs-secondary-bg` in dark) over the tinted canvas.
- **Shadow strategy:** ambient-only surface shadow.
- **Border:** 1px accent at 0.20 alpha.
- **Header:** a vertical accent gradient (0.10 → 0.02) over a 0.18 alpha accent bottom rule.
- **KPI:** translucent white (0.78), 18px radius, a 12px muted label and a 22px/700 value.
- **Containers of controls** (admin rails, comment threads, the taxonomy browser): the same family, at 12–16px radius, with translucent white backs.

### Inputs and fields

- **Style:** light glass, white at about 0.92–0.95 alpha over the canvas (with a 0.35 alpha white border when on the navbar).
- **Focus:** the Bootstrap focus ring, with the theme's accent rgb shadow.
- **Multi-select:** a wrapped checkbox list inside a 12px glass panel (`.keen-multiselect-wrap`), with 10px hover pills on options.

### Navigation

**Navbar.** A fixed-top accent navbar (`.navbar-keen`):

- white text, with 10px-radius hover and active pills at 0.16 and 0.18 white alpha,
- a brand icon (28px, on a white background rounded to 9px),
- a framework selector, a search box and a notification bell, and
- three density states (compact, tight, overflow) that progressively compress type down to 0.74rem, before ellipsising the brand.

**In-page secondary navigation** uses either:

- the admin tab rail (18px glass back, 14px items, and a 0.16 alpha active accent wash with accent-700 text), or
- the lightweight pill tabs (999px, accent-100 active).

**Anchor-underline links** come in subtle ink (`.link-subtle`, 0.75 alpha ink, underlined on hover).

### Folder tree

The folder panel beside Policies & processes is the design system's folder tree (`mountFolderTree`, `.mosp-folder-*`), shared with MIDENA's diagram folders. It is an ARIA tree inside a card.

- Rows have an 8px radius, the accent folder icon, a light count badge and a chevron toggle.
- Child folders hang off a dashed 0.35 alpha accent guide.
- The selected row takes the `--bs-primary-bg-subtle` wash at weight 600. Keyboard focus takes the accent focus ring. A drop target takes a solid accent border over a 0.12 accent wash.
- Names are edited in place in a small input.
- From the xl breakpoint, the panel stays in view beside the table.

### Tables

Tables are the primary data surface.

- Headers are sticky, at weight 700, pinned below the navbar with an accent-tinted inset rule and a body-bg backing.
- Tables use `border-collapse: separate`.
- On desktop, `.table-responsive` stops clipping its scroll, so stickiness follows the page. Below 992px it switches back to horizontal scroll and static headers.
- Sortable headers earn ↑/↓ glyph pseudo-elements.
- Row loading uses a veiled `rgba(248,250,252,0.65)` strip.

### Evidence media (signature)

- Evidence thumbnails crop to 14px-rounded frames with the media-lift shadow (`object-fit: cover`, max-height 220px).
- PDF thumbnails switch to `contain` on a 0.02 black wash, so documents are never cropped.
- Print and export strip shadows, and prefer full readable images.

Evidence PDFs are export-grade, first-class content. Print headers and footers, page numbers and link suppression are part of the system.

### Visualisations (signature)

- D3 chart containers share the 18px radius and 0.22 accent border of cards.
- Node tiles follow a two-ink system: accent-tinted fills for source nodes, and ink-dark fills for control nodes.
- Labels on dark tiles are white, 11px/600, with a stroke halo. Labels on light canvases are dark, with a background-coloured halo.
- Graph links are 28–30% alpha accent strokes. Brushes and zoom controls use the accent family. Every swatch exposed for tinting reads from the theme variables.
- Flow-chart hint strokes and the animated sugar trail use `--keen-flow-hint` (`#6a5fae` in the light appearance, `#a99ede` in dark). This is the Mitigator mascot's lavender, resolved as a theme-bound token so it stays ≥3:1 against both appearances.

## Do's and Don'ts

### Do:

- **Do** theme everything through `--keen-accent*` variables (and `--bs-primary`). Never hard-code an accent hex in app CSS.
- **Do** apply the accent as an alpha wash (0.06–0.24) for surfaces, borders and tints. Reserve solid accent for the navbar and primary buttons.
- **Do** use the established radius scale: 999px pills, 18px cards, 14px media, 10–12px small controls.
- **Do** keep tables sticky-headered on desktop, with page-driven scrolling and the body-bg header backing.
- **Do** use `.mono` for identifiers, tokens and payload text.
- **Do** write semantic side markers with `border-inline-start`, at 4–5px on one side of a rounded panel, coloured from the token's semantic state.
- **Do** state dark-variant concerns alongside any new shared component theming in mosp-design-system.
- **Do** use a `<select multiple>` wherever a form takes several choices. The design system's `enhanceMultiSelects()`, called once by `initNavbar`, presents each as the same picker: a search box, a short scrollable list of tick boxes, and the chosen entries as chips.
  - Fill the options and read `selectedOptions` as usual.
  - Give each choice a value of its own with `data-picker-extra` on the select and `data-extra` on its options.
  - Call `enhancePickers(root)` for selects built after the page loaded.
  - Call `refreshPicker(select)` from `/app.js` after setting `option.selected` on options already listed.
  - Fill controls and clauses with `fillCatalogueSelect` from `pages/catalogue-options.js`.
  - Filters that build a query keep the pill dialog (`filter-pill-multiselect.js`).

### Don't:

- **Don't** introduce a second decorative accent. Semantic status colours (risk pills, Bootstrap states) are the only exceptions.
- **Don't** add webfonts or replace the system type stacks.
- **Don't** use structural or coloured shadows. Shadows stay within the ambient vocabulary in Elevation & Depth.
- **Don't** put Keen-generic components into `services/ui/public/styles.css`. Shared things belong in mosp-design-system, and Keen-specific overrides stay scoped to Keen's selectors.
- **Don't** clone per-source or per-capability colours into fixed CSS. They are per-entity tints, applied via CSS variables (`--src-rgb`, `--cap-color`).
- **Don't** colour rich-text headings per level. Hierarchy comes from size, weight and italic, in one ink.
- **Don't** rely on backbone JS rebuilds of Bootstrap components. Pages are static HTML, Bootstrap and the MOSP `app.js` helpers.
