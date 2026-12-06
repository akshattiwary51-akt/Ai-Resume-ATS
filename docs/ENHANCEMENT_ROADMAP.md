# Enhancement Roadmap (Phase 5 specification)

Only rows marked Done are implemented.

| Spec phase | State | Next steps |
|---|---|---|
| A. Audit | Done | — |
| B. Explainable scoring | Done | Check bands and weights against a set of real resumes |
| C. Resume optimizer | Done (Phase 6) | Try on real resumes; verify the live Groq path |
| D. Job tailoring | Done (Phase 6) | — |
| E. Version control | Done for optimizer versions | Link older analysis history |
| F. Career assistance | Career Tools screen and role suggestions | Ground interview questions in the JD |
| G. Dashboard | Metrics and charts from stored history | Navigation items from the spec (library, comparison, settings), theming |
| H. Persistence | Migrations for optimizer and analyses; history paging | Run both migrations on a real database; history search |
| I. Security | Partly done (per-user rate limits) | Shared limit store for several servers, retention policy, HTML escaping in UI |
| J. Testing | Partly done | Authorization, encrypted PDF coverage review, persistence tests |
| K. CCA documents | Not started | Write after features settle, from actual results |
| L. README and deployment | Partly done | Screenshots, deployment guide, `secrets.toml.example` |

**Suggested order:** J → K, L.
