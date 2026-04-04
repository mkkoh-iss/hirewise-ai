# UI Contract Manifest

This document freezes UI behavior contracts that must remain stable during redesign work.

## Route Contracts (Stable)

### Entry routes
- `GET /ui`
- `GET /ui/admin`
- `GET /ui/admin/screenings`
- `GET /ui/admin/screenings/{screening_id}`
- `GET /ui/admin/reviews`
- `GET /ui/admin/jobs`
- `GET /ui/admin/candidates`
- `GET /ui/admin/ux`
- `GET /ui/admin/settings`
- `GET /ui/login`
- `GET /ui/candidate/jobs`
- `GET /ui/candidate/applications`

### Mutating form actions
- `POST /ui/jobs`
- `POST /ui/jobs/generate`
- `POST /ui/jobs/edit`
- `POST /ui/jobs/archive`
- `POST /ui/jobs/delete`
- `POST /ui/candidates`
- `POST /ui/candidates/upload`
- `POST /ui/candidates/generate-resume`
- `POST /ui/candidates/generate`
- `POST /ui/candidates/edit`
- `POST /ui/candidates/archive`
- `POST /ui/candidates/delete`
- `POST /ui/candidates/purge`
- `POST /ui/matches`
- `POST /ui/screenings/candidate-batch`
- `POST /ui/screenings/archive`
- `POST /ui/screenings/delete`
- `POST /ui/top-candidates`
- `POST /ui/reviews/assign`
- `POST /ui/reviews/finalize`
- `POST /ui/reviews/approve-level-1`
- `POST /ui/reviews/approve-level-2`
- `POST /ui/reviews/override`
- `POST /ui/reviews/report-bias`
- `POST /ui/reviews/false-negative-feedback`
- `POST /ui/reviews/requirement-label`
- `POST /ui/reviews/resolve`
- `POST /ui/candidate/apply`
- `POST /ui/candidate/upload`
- `POST /ui/candidate/auto-review`
- `POST /ui/candidate/auto-review/decision`
- `POST /ui/candidate/auto-review/decision-per-job`
- `POST /ui/candidate/applications/appeal`

### Destructive form actions (must require confirmation attributes)
- `POST /ui/jobs/delete`
- `POST /ui/candidates/purge`
- `POST /ui/screenings/delete`

## Query and Hidden Field Contracts
- Pagination and cursor state fields must remain available in admin screening/review workspace forms:
  - `job_page`, `job_page_size`
  - `candidate_page`, `candidate_page_size`
  - `screening_page`, `screening_page_size`, `screening_cursor`, `screening_cursor_stack`
  - `review_page`, `review_page_size`, `review_cursor`, `review_cursor_stack`
  - `ui_page_mode`
- Candidate filter state fields must remain stable:
  - `status`, `mode`, `job_id`, `date_from`, `date_to`, `sort_order`
- Jobs/candidates filter fields must remain stable:
  - `job_query`, `job_skill`, `job_date_from`, `job_date_to`, `job_sort_order`
  - `candidate_query`, `candidate_skill`, `candidate_source`, `candidate_date_from`, `candidate_date_to`, `candidate_sort_order`

## DOM and Selector Contracts

### Navigation and shell
- `#main-content`
- `.skip-link`
- `.admin-nav`
- `.breadcrumbs`
- `a[aria-current="page"]` on active nav links
- `[data-command-trigger]`
- `[data-command-palette]`
- `data-step-id` on nav, command-palette, and primary workflow actions

### Admin screening workspace
- `#screening-list-root`
- `#screening-list`
- `.screening-row`
- `data-screening-id`
- `[data-screening-detail-button]`
- `#screening-status`
- `#screening-result`
- `#screening-deliberation-feed`
- `#screening-status-text`
- `#screening-stage-text`
- `#screening-processing-text`
- `#screening-target-text`
- `#screening-elapsed-text`
- `#screening-updated-text`
- `#screening-error`
- `#screening-prev-link`
- `#screening-next-link`

### Command palette and loading
- `[data-command-search]`
- `[data-command-list]`
- `[data-command-item]`
- `[data-command-empty]`
- `#loading-overlay`
- `#loading-overlay-message`

### Empty-state and feedback
- `[data-empty-state-id]`
- `.empty-state`

### Destructive confirmation
- `form[data-destructive-confirm="true"]` for delete/purge flows
- `data-destructive-confirm-title`
- `data-destructive-confirm-message`
- `[data-destructive-confirm-modal]`
- `[data-destructive-confirm-submit]`
- `[data-destructive-confirm-cancel]`

### Policy and telemetry
- `data-ui-surface`
- `data-ui-role`
- `data-ui-variant`
- `data-ui-telemetry-enabled`

## Security Contracts
- All mutating UI forms include `csrf_token` and are CSRF validated.
- Role-scoped UI routes remain enforced by existing auth middleware.

## Non-goals
- No route-level breaking changes.
- No form action/path renames.
- No pagination query contract changes.
