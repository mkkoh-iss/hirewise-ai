# UI Design System Guidelines

## Purpose
This guide defines UI implementation standards for consistency, accessibility, and long-term maintainability in the server-rendered HireWise interface.

## Token Categories
- Colors: semantic + brand + neutral palette.
- Typography: `--font-sans`, `--font-serif`, `--font-mono` plus size scale.
- Typography detail: `--font-weight-*`, `--line-height-*`.
- Spacing: `--space-1` through `--space-8`.
- Shape: radius tokens (`--radius-sm` to `--radius-xl`).
- Borders: `--border-width-1`, `--border-width-2`.
- Motion: `--motion-fast`, `--motion-base`, `--motion-slow`, `--ease-standard`.
- Elevation: `--shadow-sm`, `--shadow-md`, `--shadow-lg`.
- Layering: `--z-base`, `--z-sticky`, `--z-overlay`, `--z-modal`.
- Layout: `--layout-max` for page/shell width consistency.

## Component Rules

### Buttons
- Primary: default `button` / `.btn`.
- Secondary: `.button-secondary` / `.btn--secondary`.
- Quiet: `.btn--quiet` for low-emphasis actions.
- Destructive: `.button-danger` / `.btn--destructive`.
- Small: `.button-small` / `.btn--sm`.
- Active selection states should use semantic controls (`button[aria-pressed]`) rather than clickable container rows.

### Forms
- Labels are always visible and explicit.
- Use helper text (`.field-hint`) for ambiguous input semantics.
- Validation messages should be specific and include recovery guidance.
- Group related controls with `.form-grid` / `.field-group`.

### Feedback states
- Success: `.notice--success`
- Error: `.notice--error`
- Warning: `.notice--warning`
- Loading: `#loading-overlay`
- Empty state: `.empty-state` with `data-empty-state-id`, clear explanation, and at least one next action.

## Accessibility Standards (WCAG 2.2 AA)
- Keyboard operability for all primary workflows.
- Focus visibility for links, controls, and custom interactive elements.
- Heading and landmark hierarchy is required.
- Color is never the sole signal of status.
- Respect reduced-motion preference via `@media (prefers-reduced-motion: reduce)`.
- Browser-level accessibility gate runs axe with tags `wcag2a`, `wcag2aa`, `wcag21aa`, `wcag22aa`.
- CI blocks on `serious` and `critical` violations by default.
- axe source is loaded from vendored file `tests/e2e/vendor/axe.min.js` (axe-core 4.10.3).
- Vendored axe checksum (SHA-256): `880970c081707360e64f34cea25ff91892f5bc95675b0776925b9709dd8a68bb`.
- Temporary exceptions must be listed in `tests/e2e/axe_exceptions.json` with `owner`, `reason`, and `expires_on`.
- Expired exceptions are treated as CI failures.

## Responsive Standards
- Desktop-first layout with mobile-specific adaptations.
- Preserve action discoverability across breakpoints.
- Prevent horizontal overflow for filters, pagination, command palette, and cards.

## Implementation Notes
- Prefer shared static modules over large inline scripts.
- Prefer shared template includes/partials over copy-pasted page structures.
- Keep class naming and component semantics stable to minimize UI drift.
- Assign stable `data-step-id` values for recurring actions so telemetry step funnels stay comparable across UI revisions.

## Compatibility and Deprecation Map
- Keep these aliases during migration to avoid breakage while templates converge:
  - `.button-secondary` and `.btn--secondary`
  - `.button-danger` and `.btn--destructive`
  - `.button-small` and `.btn--sm`
- Avoid introducing new one-off aliases; add a canonical variant if a new state is truly shared.
