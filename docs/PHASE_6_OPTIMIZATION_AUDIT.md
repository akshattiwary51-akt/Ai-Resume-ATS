# Phase 6 Audit: Resume Optimization

Starting point: GitHub commit `a3c7875` plus the (unpushed) Phase 5 stage 1 patch.
Baseline: 194 tests passing, offline.

## What already existed

| Capability | Where | Decision |
|---|---|---|
| Bullet rewrite (Groq with offline fallback) | `ai_enhancer.rewrite_bullet_point` | Kept for `/rewrite-bullet`; its opener rules moved to `optimizer/rules.py` and shared |
| Cover letter, interview prep | `ai_enhancer` | Unchanged, out of scope |
| Parsing, section detection | `resume_parser`, `section_detector` | Reused; heading classification exposed as `classify_line` |
| Skill taxonomy and evidence | `skill_taxonomy`, `skill_validator` | Reused |
| ATS and job scoring | `scoring_engine` | Reused unchanged as the only source of scores |
| Groq client | `groq_parser._get_client` | Reused behind `optimizer/llm.py` |
| PDF reports | `report_generator`, `pdf_export` | URL blocker reused; resume export needed its own layout |

## Missing before this phase
Whole-resume suggestions, modes, approval, safe edit operations, versions, comparison,
resume export, UI for any of it, and storage.

## Architectural limits found
- The parsed resume loses heading text and repeated sections, so it cannot be edited and
  written back. The optimizer uses its own line-addressable document.
- No database schema is in the repository.

## Problems found and fixed
- Skill Evidence scoring still used the LLM's skill list when Groq was configured.
  (The Phase 5 summary wrongly said scores were independent of the model.)
- A lowercase e-mail line was merged into the name line.
- "Dockerized" was not recognised as Docker.

## Integration requirements
Run `supabase/migrations/001_resume_optimizer.sql` before using the optimizer with Supabase.

## Testing strategy
Offline unit and API tests with a temporary SQLite store and a fake LLM client; PDF and DOCX
output re-read after generation; one manual browser walkthrough.
