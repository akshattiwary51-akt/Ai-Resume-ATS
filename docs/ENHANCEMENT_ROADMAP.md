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
| I. Security | Done for one machine (see docs/SECURITY_AND_RETENTION.md) | Redis-style store for several machines; schedule the purge |
| J. Testing | Authorization, isolation, encrypted PDF, retention tests added | Run live Supabase/Groq/Windows checks (2.1 test report) |
| K. CCA documents | Not started | Write after features settle, from actual results |
| L. README and deployment | Deployment guide and secrets example done | Screenshots |

**Suggested order:** K, L.
