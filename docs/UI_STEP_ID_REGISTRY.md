# UI Step ID Registry

This registry locks telemetry `step_id` values so IA or copy updates do not break historical analytics continuity.

## Canonical Action Step IDs

| Action Path | Canonical `step_id` |
| --- | --- |
| `/ui/matches` | `screening_queue` |
| `/ui/screenings/candidate-batch` | `screening_candidate_batch` |
| `/ui/screenings/archive` | `screening_archive` |
| `/ui/screenings/delete` | `screening_delete` |
| `/ui/reviews/assign` | `review_assign` |
| `/ui/reviews/resolve` | `review_resolve` |
| `/ui/reviews/approve-level-1` | `review_approve_level_1` |
| `/ui/reviews/approve-level-2` | `review_approve_level_2` |
| `/ui/reviews/override` | `review_override` |
| `/ui/reviews/finalize` | `review_finalize` |
| `/ui/reviews/report-bias` | `review_report_bias` |
| `/ui/reviews/requirement-label` | `review_requirement_label` |
| `/ui/reviews/false-negative-feedback` | `review_false_negative_feedback` |
| `/ui/jobs` | `jobs_create` |
| `/ui/jobs/generate` | `jobs_generate` |
| `/ui/jobs/edit` | `jobs_edit` |
| `/ui/jobs/archive` | `jobs_archive` |
| `/ui/jobs/delete` | `jobs_delete` |
| `/ui/candidates` | `candidates_create` |
| `/ui/candidates/generate-resume` | `candidates_generate_resume` |
| `/ui/candidates/generate` | `candidates_generate` |
| `/ui/candidates/upload` | `candidates_upload` |
| `/ui/candidates/edit` | `candidates_edit` |
| `/ui/candidates/archive` | `candidates_archive` |
| `/ui/candidates/delete` | `candidates_archive_by_id` |
| `/ui/candidates/purge` | `candidates_purge` |
| `/ui/candidate/apply` | `candidate_apply` |
| `/ui/candidate/upload` | `candidate_upload_resume` |
| `/ui/candidate/auto-review` | `candidate_auto_review` |
| `/ui/candidate/auto-review/decision` | `candidate_auto_review_decision` |
| `/ui/candidate/auto-review/decision-per-job` | `candidate_auto_review_decision_per_job` |
| `/ui/candidate/applications/appeal` | `candidate_application_appeal` |
| `/ui/top-candidates` | `top_candidates_run` |

## Navigation and Palette Step IDs

- Navigation links must keep `data-step-id="nav_<surface>"`.
- Breadcrumb links must keep `data-step-id="breadcrumb_<surface>"`.
- Command palette links must keep `data-step-id="palette_<destination>"`.
- Command palette lifecycle IDs are fixed:
  - `command_palette_toggle`
  - `command_palette_search`
  - `command_palette_close`

## Event Compatibility Rules

- Existing event names under `UI_TELEMETRY_ALLOWED_EVENTS` remain unchanged.
- IA label updates must only update copy and route labels, not `step_id` contracts.
- If a step is replaced, add a compatibility alias in telemetry mapping before removing the old step.
