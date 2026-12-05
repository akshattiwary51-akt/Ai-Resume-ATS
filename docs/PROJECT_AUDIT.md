# Project Audit (Phase 5, Phase A)

Audited from the GitHub repository at commit `a3c7875`. Git history shows work labelled
Phases 1–3 only; nothing labelled Phase 4 was found.

**Baseline before any change:** `python -m pytest tests` → 164 passed (Python 3.11, no API
keys; spaCy and Sentence Transformer models not installed).
**After this stage:** 194 passed under the same conditions. No live Groq, Supabase or
model-backed run was performed.

## Feature status (state at audit)

| Status | Features |
|---|---|
| Implemented | PDF/DOCX/TXT parsing without OCR, typed parse errors, section detection, skill taxonomy and evidence validation, analyse / history / delete / PDF endpoints, Supabase JWT verification |
| Partial | ATS scoring (count-based, no explanations), JD matching, parsing without an LLM, bullet rewrite / cover letter / interview prep (API only, no UI), recommendations (generated but never displayed) |
| Missing | Resume optimizer with approval, job tailoring, versioning and comparison, dashboard, skill-gap and learning plan, rate limiting, database schema or migrations, CCA documents |

## Bugs found, and what happened

| # | Finding | Status |
|---|---|---|
| 1 | Without Groq, experience, education and projects were always empty, lowering scores | Fixed |
| 2 | Offline rewrite invented "improving system reliability and performance by 25%" | Fixed |
| 3 | LLM rewrite prompt asked for quantified results the user never gave | Fixed (new numbers are rejected; other invented claims can still slip through) |
| 4 | Offline cover letter claimed a "track record of architecting scalable systems" | Fixed |
| 5 | Phone numbers were read as ZIP codes, flagging high privacy risk | Fixed |
| 6 | "R&D", "We go fast" counted as the skills R and Go; C++ and C# were missed; "Node.js" also counted as JavaScript | Fixed for the cases tested |
| 7 | JD "keywords" included words like "We", "Required", "Preferred" | Fixed |
| 8 | "Skills: Python, SQL" on one line lost its content; "Experience with …" was read as a heading | Fixed |
| 9 | Empty or near-empty resumes received points (15/15 ATS compatibility) | Fixed |
| 10 | Two different job-match formulas | Fixed (one engine) |
| 11 | JD results never reached the recommendations | Fixed |
| 12 | UI read `suggestions` (never sent), so recommendations were invisible | Fixed |
| 13 | History saved `keyword_match` as 0 and used a past role as the target job title | Fixed |
| 14 | UI offered `.doc` (rejected by the API) and hid `.txt` | Fixed |
| 15 | UI could not analyse anything without Supabase, despite the documented guest mode | Fixed |
| 16 | PDF endpoint crashed in its own error handler | Fixed |
| 17 | `requirements.txt` listed `PyPDF2`, the code imports `pypdf` | Fixed |
| 18 | Landing page said no external calls are made and data never leaves the system | Fixed |

## Security

| Finding | Status |
|---|---|
| PDF templates did not escape user data; WeasyPrint could be pointed at local files or URLs | Fixed |
| `DEV_MODE` defaulted to true, allowing unauthenticated access on a configured server | Fixed |
| Resume summary text and file names written to logs | Fixed in the analysis path |
| Internal exception text returned to clients | Fixed in the routes and token errors |
| Whole upload read before the size check | Fixed (bounded read; the server still receives the request body) |
| Service-role key used for all database access; ownership rests on `user_id` filters, and row-level security cannot be verified from the repository | Open |
| No rate limiting, retention policy or account data deletion | Open |
| Some UI components render backend strings with `unsafe_allow_html` | Open |

## Duplication

Removed: second skill list in the parser, second match formula, unused `SCORE_WEIGHTS`,
hard-coded interpretation thresholds. Remaining: `utils/matching.SKILL_ALIASES` overlaps the
taxonomy; two "strengths" generators; legacy component maxima repeated in the PDF templates
and UI so that old saved analyses still render.

## Performance (observed in code, not measured)

- Parsing and model work run synchronously inside async routes and block the event loop.
- The skill taxonomy is matched line by line, pattern by pattern.
- History is fetched whole (no pagination); one history PDF loads all of a user's records.

## Incomplete integrations

- No UI for bullet rewrite, cover letter or interview prep.
- No Supabase table definition in the repository.
- README refers to `secrets.toml.example`, which does not exist.
