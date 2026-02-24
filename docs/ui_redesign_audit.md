# HireWise UI Redesign Audit and System Spec

## Scope
- Surfaces covered: `admin`, `jobs`, `candidates`, `screenings`, `reviews`, `constitution`, `ux analytics`, `candidate portal`, `login`.
- Devices covered via telemetry segmentation: `desktop`, `tablet`, `mobile`.
- Roles covered via telemetry segmentation: `ADMIN`, `CANDIDATE`, `ANONYMOUS`.
- Journey states tracked: onboarding, core task completion, edge states, failure and recovery states.

## Entry Points Captured
- Landing pages (`/ui`, `/ui/login`).
- Deep links (`deep_link_open` + querystring signals).
- Search/command entry (`search_submit` from command palette).
- Route-specific entry inventory (`route_totals` + normalized entry-point labels).
- Empty-state entry context (`empty_state_viewed` telemetry).

## Quantitative Friction Signals
- Funnel conversion and drop-off by configured step chain.
- Path analysis for top event sequences.
- Friction totals: rage clicks, backtracks, repeat actions, abandon hints, form errors.
- Median `time_to_first_action` for cognitive-load proxy.
- Route-level friction hotspots (`signal_total`, `signal_rate`, `primary_signal`).
- Repeated-step ranking using `step_id` frequencies.

## Prioritization Rubric
- Dimensions: `impact`, `frequency`, `effort`, `risk`, `confidence`.
- Priority score = weighted impact/frequency/confidence minus effort/risk.
- Backlog artifacts include:
  - Problem statement
  - Root cause category
  - Proposed change
  - Measurable success metric
  - Evidence snapshot

## Qualitative Inputs Integration
- Support and stakeholder themes can be mapped to backlog rows by `item_id`.
- Session replay tags can map to `route` + `primary_signal`.
- Survey findings can map to `step_label` from repeated-step report.

## Shell and Interaction Primitives
- Stable shell added to all pages:
  - Skip link
  - Sticky header with global quick-jump trigger
  - Footer with contextual navigation
  - Command palette (Ctrl/Cmd+K) for destination search
- Link and button hierarchy standardized:
  - Primary (default button)
  - Secondary (`button-secondary`)
  - Quiet (`btn--quiet`)
  - Destructive (`button-danger`)
  - Small (`button-small`)
- Full state coverage:
  - Hover
  - Active
  - Focus-visible
  - Disabled/aria-disabled
  - Loading overlay states

## Tokenized Color System
- Brand: `--color-brand-100..700`
- Neutrals: `--color-neutral-0..900`
- Semantic colors:
  - Success (`--color-success-*`)
  - Warning (`--color-warning-*`)
  - Error (`--color-error-*`)
  - Info (`--color-info-*`)
- Interaction and accessibility:
  - Focus ring (`--focus-ring`)
  - Borders and surface elevation tokens
  - Legacy aliases retained for compatibility (`--accent`, `--border`, `--muted`, etc.)

## Operational Outcome
- The UI now supports evidence-led, measurable iteration:
  - Immediate friction visibility
  - Ranked remediation backlog
  - Reusable shell/navigation primitives
  - Accessible visual consistency across role surfaces
