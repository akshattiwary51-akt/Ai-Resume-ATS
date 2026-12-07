# Resume Builder 2.0 audit (what v1 did, and what changed)

Findings from reading the v1 builder before changing it.

| Finding in v1 | Effect | Fix in 2.0 |
|---|---|---|
| Form state lived only in `st.session_state`; nothing was stored until "Save resume". | A refresh or crash lost all typing. | Autosaved drafts (`resume_drafts`), restored from `?draft=<id>`. |
| Fixed caps of 6 jobs, 6 projects, 4 schools. | Long careers could not be entered. | Dynamic entries with stable ids; limits are environment settings (default 100). |
| Entries identified by position (`b_job_title_0`). | Deleting or moving a job would mix up text. | Every entry and section has a stable id; widget keys use the id. |
| Dates were free text. | No validation, no sorting, "Present" was a string. | `DateValue` with precision, ongoing toggles, expected graduation; legacy text kept. |
| Versions stored only the flattened `ResumeDocument`. | A saved resume could not be re-opened as a form. | Versions also store the structured `builder` data; uploaded/optimized versions are converted on edit. |
| No editing of saved resumes. | Fixing a typo meant starting again. | Edit opens a draft; saving makes a new version with a parent link. |
| `pdf_export.py` imported WeasyPrint at module top. | On a machine without its native libraries (Windows without GTK) the whole backend failed to start. | Lazy loading; PDF reports itself unavailable, DOCX keeps working. |
| Unknown headings in uploaded resumes merged into the previous section, and organisation names were scored as skills. | Wrong ATS score. | Custom sections are excluded from the scoring text (`scoring_text()`). |
| Storage errors showed table names and status codes to the user. | Leaks internals. | Users see one setup message; detail goes to the server log. The old test that asserted the old text was replaced deliberately. |
| Migration numbering: `002_analyses.sql` already exists. | The new migration cannot be 002. | New file is `003_resume_builder_v2.sql`. |

Data was never rewritten: existing versions, analyses and the v1 `POST /api/v1/optimizer/build` endpoint are unchanged.
