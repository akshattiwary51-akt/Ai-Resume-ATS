# AI Resume Optimizer

## Architecture

| File (`backend/services/optimizer/`) | Role |
|---|---|
| `document.py` | Editable resume model and validated operations |
| `rules.py` | Deterministic wording rules |
| `suggestions.py` | Suggestions, summary builder, regenerate |
| `fact_guard.py` | Fact-preservation checks |
| `llm.py` | Optional Groq provider: Pydantic output, timeout, retry with backoff |
| `analysis.py` | Requirement matching, recommendations, comparison |
| `service.py`, `store.py` | Workflow and persistence |
| `export.py` | PDF and DOCX |

`backend/api/optimizer_routes.py` only validates input and maps errors.

## Endpoints (`/api/v1/optimizer`, all authenticated)

| Method and path | Purpose |
|---|---|
| `GET /status` | AI availability, actions, templates |
| `POST /analyze` | Upload a resume; creates the original version |
| `POST /suggestions` | Generate suggestions for a version |
| `POST /regenerate` | Another proposal for one suggestion |
| `POST /preview` | Result of the given decisions; saves nothing |
| `POST /apply` | Create a new version (once per session) |
| `POST /revert` | Return the parent version |
| `GET /versions`, `GET/DELETE /versions/{id}` | Version library |
| `GET /versions/{id}/export?format=pdf\|docx&template=classic\|compact` | Download |
| `GET /compare?base=&other=` | Compare two versions |
| `DELETE /data` | Delete all of your optimizer data |

Errors: 401 sign-in, 404 not yours or not found, 409 stale or already applied,
422 invalid or needs confirmation, 503 storage unavailable.

## Modes

| Mode | Changes |
|---|---|
| Conservative | Grammar, spelling, spacing, capitalisation, personal-detail removal |
| Balanced | Plus stronger openings, filler removal, standard skill names, summary |
| Keyword-focused | Plus the job description's wording for skills already shown; relevant skills first |

## Safety rules
1. No decision means no change. Only Accept and Edit create operations.
2. Generated text adding a number, technology, name or larger claim is discarded.
3. Other new words in AI text are marked and need confirmation.
4. Your own edit that adds a number, technology or claim needs confirmation.
5. Missing job skills are reported with learning advice, never written in.
6. Resume and job text go to the model as JSON data it is told not to obey.
7. AI is off unless you tick it. Resume lines are then sent to Groq (up to 12 per request).

## Example (balanced, no AI)

| Original | Proposed |
|---|---|
| `- helped with testing REST APIs using python and postgres` | `- Contributed to testing REST APIs using Python and PostgreSQL.` |

"Worked on a backend application." does **not** become "implemented API endpoints": that
claims work the resume never mentions. The optimizer asks what you did instead.

## Testing
`python -m pytest tests -v` (no network or keys needed).

## Limitations
- The fact check compares words and numbers, not meaning. Read every suggestion.
- Offline rules make small edits; they do not rewrite sentences from scratch.
- "Technical", "specificity" and "achievement" actions mostly ask questions unless AI is on.
- A summary longer than one line is left alone.
- Added bullets are supported by the operation layer but not offered by the UI.
- The live Groq path is tested only with a fake client.
- Links hidden behind PDF text are listed as separate lines under your contact details.
- Exports use the layout of the extracted text. Complex columns or tables are not recreated,
  and lines wrapped by PDF extraction may stay split.
- Short resumes can gain or lose parseability points just from word count.
- No rate limiting.
