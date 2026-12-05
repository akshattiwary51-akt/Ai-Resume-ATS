# Enhancement Roadmap (Phase 5 specification)

Only rows marked Done are implemented.

| Spec phase | State | Next steps |
|---|---|---|
| A. Audit | Done | — |
| B. Explainable scoring | Done | Check bands and weights against a set of real resumes |
| C. Resume optimizer | Done (Phase 6) | Try on real resumes; verify the live Groq path |
| D. Job tailoring | Done (Phase 6) | — |
| E. Version control | Done for optimizer versions | Link older analysis history |
| F. Career assistance | API stubs only | Ground questions in resume and JD; add UI; skill-gap view |
| G. Dashboard | Not started | Charts only from stored history |
| H. Persistence | Optimizer tables and migration only | Schema for `analyses`, pagination, search |
| I. Security | Partly done | Rate limiting, retention policy, ownership tests, HTML escaping in UI |
| J. Testing | Partly done | Authorization, encrypted PDF coverage review, persistence tests |
| K. CCA documents | Not started | Write after features settle, from actual results |
| L. README and deployment | Partly done | Screenshots, deployment guide, `secrets.toml.example` |

**Suggested order:** H and I (schema, rate limiting) → F → G → J → K, L.
