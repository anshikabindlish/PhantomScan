# Frontend Design System

Applies to: `frontend/` — all components, pages, and global styles.

## Guiding principle

The UI must feel trustworthy to a radiologist. Dark, clinical, precise.
No decorative colour, no playful motion, no cartoonish elements.
The only Kiroween touch is structural: a ghost silhouette mark in the
logo, and a faint ghost-outline SVG border around tampered regions.
Both are understated enough that a clinician reads them as a design
detail, not a joke.

---

## Colour palette

All colours carry meaning. Using them for decoration is forbidden.

| Token | Hex | Use |
|---|---|---|
| `--bg-base` | `#0a0c0e` | Page background |
| `--bg-surface` | `#13161a` | Cards, panels |
| `--bg-elevated` | `#1c2026` | Tooltips, dropdowns |
| `--border` | `#2a2f38` | Dividers, panel edges |
| `--text-primary` | `#e8ecf0` | Body copy, labels |
| `--text-secondary` | `#8a9099` | Captions, metadata |
| `--text-inverse` | `#0a0c0e` | Text on coloured badges |
| `--sealed` | `#22c55e` | Sealed / cryptographically verified |
| `--sealed-bg` | `#052e16` | Badge background for Sealed |
| `--tampered` | `#ef4444` | Tampered / integrity failure |
| `--tampered-bg` | `#2d0a0a` | Badge background for Tampered |
| `--tampered-ghost` | `#ef444420` | Ghost-outline fill on tampered regions |
| `--tampered-ghost-stroke` | `#ef444460` | Ghost-outline stroke on tampered regions |
| `--unsigned` | `#f59e0b` | Unsigned / suspicious / unverified |
| `--unsigned-bg` | `#2d1a00` | Badge background for Unsigned |
| `--focus-ring` | `#60a5fa` | Keyboard focus indicator (blue, never status-coloured) |

Semantic rules:
- Green (`--sealed`) means the seal was verified. Use it only on `StatusBadge`,
  the slice bar, and the physics chart for clean slices.
- Red (`--tampered`) means a confirmed integrity failure. Use it on `StatusBadge`,
  the slice bar, the mask overlay in the 3D viewer, and tampered-region outlines.
- Amber (`--unsigned`) means unverified or suspicious. Use it on `StatusBadge`,
  the slice bar, and physics-chart dots for suspicious slices.
- Never use green, red, or amber for hover states, loading indicators, or
  anything unrelated to scan status.

---

## Typography

```
Font stack — UI:        Inter, ui-sans-serif, system-ui, sans-serif
Font stack — mono:      "JetBrains Mono", "Fira Code", ui-monospace, monospace
```

| Use | Font | Size | Weight |
|---|---|---|---|
| Page headings | Inter | 1.25 rem | 600 |
| Panel headings | Inter | 1 rem | 600 |
| Body / labels | Inter | 0.875 rem | 400 |
| Captions | Inter | 0.75 rem | 400 |
| Slice numbers | Monospace | 0.75 rem | 500 |
| Hash / hex strings | Monospace | 0.75 rem | 400 |

Tailwind classes to use: `font-sans` for Inter, `font-mono` for the monospace
stack. Configure both in `tailwind.config.ts`.

---

## Accessibility

Every status must have a visible text label alongside its colour indicator.
Colour alone is never sufficient to communicate meaning.

### StatusBadge rules
- Badge text is always one of: `Sealed`, `Tampered`, `Unsigned`.
- Badge always contains an SVG icon (checkmark, warning triangle, question mark)
  plus the text label — never colour alone.
- ARIA: `role="status"` and `aria-label="Status: Sealed"` (or Tampered /
  Unsigned).

### SliceBar rules
- Tampered ticks have `aria-label="Slice {k}: tampered"`.
- Suspicious ticks have `aria-label="Slice {k}: suspicious"`.
- Clickable ticks have `role="button"` and `tabIndex={0}`.
- The bar container has `role="list"` and `aria-label="Slice integrity bar"`.

### Keyboard focus
- Focus ring colour is `--focus-ring` (#60a5fa), never a status colour.
- All interactive elements (ticks, scan rows, retry buttons) must be keyboard-
  reachable with visible focus.

### Safety banner
- `role="banner"` or `<header>` semantics.
- `aria-live="polite"` is not needed — it is static content.
- Text is always `"Research demo. Not for clinical use."` — exact string,
  no variation.

---

## Components

All components live in `frontend/components/`, one component per file.
Use Tailwind utility classes throughout; no inline `style=` props except
for dynamic values that Tailwind cannot express (e.g. a `width` derived
from a slice index percentage).

### SafetyBanner
- Full-width bar fixed to the top of every page.
- Background `--bg-elevated`, text `--text-secondary`, centred.
- Text: `"Research demo. Not for clinical use."` in small caps or uppercase.
- Height: 2 rem. Z-index above all other content.

### StatusBadge
- Pill shape, coloured by status using the semantic tokens above.
- Contents: icon + space + text label.
- Three variants: `sealed`, `tampered`, `unsigned`.
- Never use a coloured dot alone.

### SliceBar
- A horizontal scrollable row of thin ticks, one per slice.
- Tick colours: red for tampered, amber for suspicious (tampered takes
  priority if a slice is in both lists), neutral (`--border`) for clean.
- Clicking a tick calls `onSelectSlice(k: number)`.
- Selected tick gets a white top border to indicate the active slice.
- Width of each tick scales to fill the bar; min-width 2 px.

### PhysicsChart
- A line chart (Recharts `LineChart`) of `slice_scores` indexed by slice k.
- Y-axis label: "Physics Score".
- Reference dots on suspicious slices use amber (`--unsigned`), radius 5.
- Gridlines use `--border`. Axes use `--text-secondary`.
- No background fill on the chart area — transparent on `--bg-surface`.

### VolumeViewer (Phase B)
- Full-panel VTK.js canvas, background `#000000` (pure black for CT).
- Tamper mask rendered as a semi-transparent red volume
  (opacity ~0.4, colour `--tampered`).
- Ghost outline: a thin SVG overlay traced from the mask boundary,
  stroke `--tampered-ghost-stroke`, fill `--tampered-ghost`.
  This is the Kiroween ghost motif — keep the stroke thin (1–2 px) and
  the fill near-transparent so it reads as a clinical contour, not a cartoon.
- Slice view panels (axial, coronal, sagittal) share the same black background.

### Logo / wordmark
- The PhantomScan wordmark uses Inter Bold.
- A small ghost silhouette SVG sits to the left of the text.
  The ghost is monochrome (`--text-secondary`) at 20 × 24 px.
  It must be simple — a rounded dome, two small feet, no eyes or expression.
  On tampered scans, the ghost turns `--tampered` as a subtle signal.

---

## Tailwind configuration

```ts
// tailwind.config.ts (additions)
theme: {
  extend: {
    fontFamily: {
      sans: ['Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
      mono: ['"JetBrains Mono"', '"Fira Code"', 'ui-monospace', 'monospace'],
    },
    colors: {
      'bg-base':              '#0a0c0e',
      'bg-surface':           '#13161a',
      'bg-elevated':          '#1c2026',
      'border-subtle':        '#2a2f38',
      'text-primary':         '#e8ecf0',
      'text-secondary':       '#8a9099',
      'sealed':               '#22c55e',
      'sealed-bg':            '#052e16',
      'tampered':             '#ef4444',
      'tampered-bg':          '#2d0a0a',
      'tampered-ghost':       '#ef444420',
      'tampered-ghost-stroke':'#ef444460',
      'unsigned':             '#f59e0b',
      'unsigned-bg':          '#2d1a00',
      'focus-ring':           '#60a5fa',
    },
  },
},
```

---

## Motion and interaction

- No entrance animations. No decorative transitions.
- Hover state: `opacity-80` or a 1 px border highlight on `--focus-ring`.
- Loading skeletons: a single `animate-pulse` on a `--bg-elevated`
  rectangle — no shimmer gradients.
- Transitions on hover/focus: `transition-opacity duration-150` only.
  Nothing longer than 200 ms, nothing that moves layout.

---

## Do-not patterns

| Pattern | Why |
|---|---|
| Using green/red/amber for non-status UI | Breaks the colour-meaning contract |
| Colour without a text label | Fails WCAG 1.4.1 (Use of Colour) |
| Cartoonish ghost imagery | Undermines clinical trust |
| Light backgrounds | Breaks the clinical dark-theme contract |
| Inline `style=` for colours | Bypasses the token system |
| Decorative animations | Distracting in a diagnostic context |
| `font-bold` on slice numbers | Monospace weight should stay at 500 |
