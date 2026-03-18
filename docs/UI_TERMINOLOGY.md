# UI Terminology Standards

Canonical terms for the HireWise-AI interface. All UI-facing copy must follow these conventions. When the `redesign` variant is active, labels are updated to match this standard.

## Term Reference

| Use              | Avoid                  | Context                                    |
|------------------|------------------------|--------------------------------------------|
| Queue            | List, Table            | Collection views (e.g., "Screening Queue") |
| Generate         | Auto-create            | AI-powered creation (GPT-5)                |
| Create           | Add, New               | Manual user-initiated creation              |
| Save Changes     | Update, Modify, Submit | Persisting edits to an existing entity      |
| Status           | State                  | Lifecycle position (e.g., Job Status)       |
| Stage            | Phase, Step            | Pipeline position (e.g., Screening Stage)   |
| Workspace        | —                      | Shell header only; never for sections       |
| Archive          | Delete, Remove         | Soft-delete operations                      |
| Review           | Approve/Reject         | Evaluation workflow (noun)                  |
| Screening        | Evaluation, Assessment | AI-powered candidate analysis               |
| Candidate Portal | Candidate View         | External-facing candidate interface          |

## Naming Rules

1. **Buttons**: Use imperative verb + noun (e.g., "Create Candidate", "Generate Resume", "Save Changes").
2. **Page titles**: Use singular nouns for detail pages, plural for queues (e.g., "Jobs" queue, "Job Detail").
3. **Empty states**: Start with "No {entity} yet" followed by a next-step action.
4. **Error messages**: Start with what happened, then what to do (e.g., "Upload failed. Try a smaller file.").
5. **Status labels**: Use past participle for completed states (e.g., "Completed", "Archived", "Failed").

## Migration

In the `redesign` variant, labels are updated via `{% if ui_variant == "redesign" %}` blocks. The `control` variant preserves legacy labels until the redesign is fully shipped.
