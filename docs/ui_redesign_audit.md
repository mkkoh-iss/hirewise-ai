# HireWise UI Redesign Audit and System Spec

## Scope
- Surfaces covered: `admin`, `jobs`, `candidates`, `screenings`, `reviews`, `ux analytics`, `candidate portal`, `login`.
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
