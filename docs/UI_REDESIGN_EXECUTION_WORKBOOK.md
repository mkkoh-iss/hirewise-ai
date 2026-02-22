# UI Redesign Execution Workbook

This workbook turns the redesign strategy into execution checkpoints with artifacts and owners.

## Phase 1: Journey Audit
- Required artifact: journey maps per role/device
- Required artifact: entry point inventory
- Required artifact: friction heatmap
- Data sources: telemetry, support tickets, interview notes, session replays

## Phase 2: Prioritized Backlog
- Required artifact: ranked issue backlog using impact/frequency/effort/risk/confidence
- Required artifact: success metric per backlog item
- Template: `docs/UI_BACKLOG_ITEM_TEMPLATE.md`

## Phase 3: IA and Page Taxonomy
- Required artifact: sitemap and nav model
- Required artifact: page purpose definitions
- Template: `docs/UI_PAGE_DEFINITION_TEMPLATE.md`

## Phase 4: Navigation and Vocabulary
- Required artifact: shared glossary
- Required artifact: global + local nav rules
- Required artifact: breadcrumb policy

## Phase 5: Interaction and Workflow Consistency
- Required artifact: interaction pattern guide
- Required artifact: before/after flow diagrams for top tasks

## Phase 6: Visual and Layout Hierarchy
- Required artifact: component usage guidance
- Required artifact: do/don't examples for CTA, feedback, empty/error states

## Phase 7: Density and Progressive Disclosure
- Required artifact: responsive layout token rules
- Required artifact: default vs advanced content policy

## Phase 8: Validation and Rollout
- Required artifact: experiment plan with success thresholds
- Required artifact: rollout and rollback checklist
- Required artifact: dashboard links for funnel/path/friction metrics

## Phase 9: Governance and Standards
- Required artifact: updated UI guidelines
- Required artifact: accessibility checklist integrated into PR review

## Current in-repo implementation status
- Telemetry ingestion endpoint: `POST /api/ui/events`
- Analytics endpoints:
  - `GET /api/admin/ui-analytics/funnels`
  - `GET /api/admin/ui-analytics/paths`
- Admin analytics UI: `GET /ui/admin/ux`
- Variant rollout controls:
  - `UI_REDESIGN_ENABLED`
  - `UI_REDESIGN_SHADOW_ENABLED`
  - `UI_REDESIGN_COHORT_PERCENT`

