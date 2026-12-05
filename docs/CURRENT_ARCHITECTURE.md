# Current Architecture

`docs/ARCHITECTURE.md` is the earlier design document; this file describes the code as it is.

```mermaid
flowchart LR
  UI[Streamlit] -->|HTTP + bearer token| API[FastAPI routes]
  UI -->|sign in| SB[(Supabase)]
  API --> P[resume_parser]
  API --> AN[resume_analyzer]
  AN --> GP[groq_parser: LLM or deterministic fields]
  AN --> SD[section_detector]
  AN --> SV[skill_validator + taxonomy]
  AN --> SE[scoring_engine]
  AN --> FB[feedback and recommendations]
  API --> DB[supabase_db] --> SB
  API --> PDF[report_generator + WeasyPrint]
  API --> AI[ai_enhancer]
```

| Module | Responsibility |
|---|---|
| `core/scoring_config.py` | Weights, thresholds, score bands, scoring version |
| `services/scoring_engine.py` | Every score and JD requirement parsing |
| `services/ats_scorer.py` | Adapter for older call signatures, skill validation, location privacy check |
| `services/jd_matcher.py` | Semantic similarity (shown for information, not scored) |
| `utils/dates.py` | Employment date ranges, overlaps counted once |

The scoring engine never reads LLM output, so a Groq key changes parsed fields and wording
help but not scores.

## API changes in this stage

- `POST /api/v1/analyze-resume` accepts `job_title`; JD limited to 20,000 characters.
- New response fields: `scoring_version`, `score_band`, `score_breakdown`, `job_match`,
  `weight_coverage`, `disclaimer`, `not_assessed`, `privacy_warnings`.
- `component_scores.keywords`, `keyword_match` and `jd_comparison.match_percentage` can be `null`.
- `component_scores` is kept for compatibility and derived from the new components.

## Database

No schema change. The extra scoring detail is stored inside the existing `analysis_result` JSON.
