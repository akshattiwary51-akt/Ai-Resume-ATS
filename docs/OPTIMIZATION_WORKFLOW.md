# Optimization Workflow

```mermaid
flowchart TD
  A[Upload or choose a version] --> B[Target role and job description]
  B --> C[Choose mode] --> D[Generate suggestions]
  D --> E[Accept, reject, edit or regenerate each]
  E --> F[Preview and compare]
  F --> E
  F --> G[Create new version] --> H[Export PDF or DOCX]
```

## Operations
`replace_line`, `remove_line`, `add_line`, `add_summary`. Each names its section and line and
records the original text. All are validated before any is applied: section exists, original
still matches, no duplicate target, new text is one line of at most 600 characters and not a
heading. If one fails, none is applied.

A session can be applied once. If saving the new version fails, the session is released so
you can retry.

## Suggestion fields
`id`, `section`, `original`, `proposed`, `reason`, `evidence`, `related_requirement`,
`review_status` (`ready` or `needs_confirmation`), `source` (`rules` or `ai`), `questions`.

## Requirement statuses
`supported`, `mentioned_without_evidence`, `partially_supported`, `missing`, `cannot_assess`.
