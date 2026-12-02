# LakeDive Bench UI kit

Shared primitives and tokens for `web/bench`. Pages compose these instead of hand-rolling
Tailwind color classes, so dark and light themes stay correct.

## Tokens (Tailwind utilities, defined in `src/index.css`)

| Role | Utilities |
|---|---|
| Page background | `bg-canvas` |
| Card / panel | `bg-surface` (or the `.ld-card` class: surface + hairline border + 12px radius + top highlight) |
| Nested / hover surfaces | `bg-surface-2`, `bg-raised`, `bg-raised-2` |
| Borders | `border-line`, `border-line-strong`, `divide-line` |
| Text | `text-fg` (primary), `text-fg-2` (body), `text-muted` (secondary), `text-faint` (meta) |
| Accent (LakeDive cyan, the only accent) | `bg-accent`, `hover:bg-accent-hover`, `text-on-accent`, `text-accent-text` for links |
| Semantics | `good` (faster / smaller), `bad` (slower / larger), `warn` (plan changes, caution), `info` |

Opacity modifiers work on every token (`bg-accent/10`, `border-bad/25`).
Never use raw palette classes (`slate-800`, `sky-400`, hex colors) in components.
Charts read colors from `useChartTheme()` in `chartTheme.ts`.

## Typography

- Inter for UI, JetBrains Mono only for SQL, plans, ids and hashes.
- Figures use `tabular-nums` (right-aligned table cells get it automatically). Do not put it on
  text containing hyphenated names: Inter's tnum widens hyphens.
- Labels are sentence case. No `uppercase` or wide tracking.
- Weights: 600 for headings and key numbers, 500 for labels and controls, 400 for body.

## Components

| File | Exports |
|---|---|
| `controls.tsx` | `Button`, `buttonClass`, `Chip`, `chipClass`, `Badge`, `SegmentedControl`, `Select`, `SearchInput`, `Checkbox`, `PageHeader`, `Toolbar`, `SortHeader`, `tableHeadClass`, `fieldClass`, `MonoId`, `shortId` |
| `Delta.tsx` | `Delta` (ratio as signed percent, arrow, tone), `DeltaBar` (diverging bar), `Percentile` |
| `Sparkline.tsx` | `Sparkline` (SVG trend line) |
| `states.tsx` | `Skeleton`, `SkeletonRows`, `EmptyState`, `ErrorState` |
| `theme.tsx` | `ThemeProvider`, `useTheme`, `ThemeToggle` (System / Dark / Light, saved in `localStorage['ld-theme']`) |
| `chartTheme.ts` | `useChartTheme()` for Recharts grid, axis, tooltip and series colors |
| `Arrow.tsx` | `Arrow`, an inline icon for "from → to" |

## Patterns

- Wide tables: render a `<table>` from `md:` up and a stacked card list below `md:`.
- Loading uses `SkeletonRows` / `Skeleton` shaped like the content, errors use `ErrorState`,
  empty results use `EmptyState` with a hint on how to change the filters.
- Motion: 150 ms color/opacity transitions; everything respects `prefers-reduced-motion`.
- Focus: rely on the global `:focus-visible` ring; never remove outlines.
