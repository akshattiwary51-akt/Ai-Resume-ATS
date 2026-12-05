# Career Tools (remaining Phase 4 items)

Screen: **Career Tools**. Pick a saved resume version or upload one (uploads are saved).

| Tool | How it works |
|---|---|
| Role suggestions | Offline skill overlap with the lists in `backend/data/role_profiles.json` |
| Cover letter | Existing `/api/v1/generate-cover-letter`: Groq if configured, else a template |
| Interview prep | Existing `/api/v1/interview-prep`: templates only |

New endpoint: `GET /api/v1/optimizer/versions/{id}/profile`.
The cover letter response now has `source` (`ai` or `deterministic`) and `warnings`.

## Limits
- Ten roles with hand-written skill lists, not market data. Edit the JSON to change them.
- Skills match by name: PostgreSQL does not count as SQL.
- Shown skills count 1, listed-only 0.5; roles need at least two matches.
- With a Groq key set on the server, cover letter details are sent to Groq without a tick box.
- Cover letter warnings cover new numbers and technologies only, not other claims.
- The template quotes your resume line as written, including any typos.
- The live Groq path was tested only with a fake response.
