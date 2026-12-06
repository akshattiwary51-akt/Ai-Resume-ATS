# Setup and Deployment

## Local, no accounts
```
python -m venv venv && venv\Scripts\activate        (Windows)   |   source venv/bin/activate
pip install -r requirements.txt
python -m spacy download en_core_web_md
uvicorn backend.main:app --port 8000
streamlit run frontend/streamlit_app.py
```
With `SUPABASE_URL` empty you are a local guest: no sign-in or history, and the optimizer keeps
versions in `backend/local_data/optimizer.db` (resume text, unencrypted, git-ignored).
PDF export needs WeasyPrint's system libraries (on Windows, GTK; see the WeasyPrint docs).

## With Supabase
1. Create a project. In the SQL editor run `supabase/migrations/001_resume_optimizer.sql` and
   `002_analyses.sql` (back up `analyses` first if it exists).
2. Backend `.env`: `SUPABASE_URL`, `SUPABASE_KEY` (**service-role**), `SUPABASE_ANON_KEY`, and
   `SUPABASE_JWT_SECRET` if your project signs tokens with HS256.
3. Frontend: `.streamlit/secrets.toml` (copy the example): backend URL, Supabase URL, anon key.
   Never put the service-role key in the frontend.
4. Set `ALLOWED_ORIGINS` to the frontend's address. Leave `DEV_MODE` unset.

## Checklist before real users
- HTTPS in front of both servers.
- `DEV_MODE` not set to true; confirm an unauthenticated request returns 401.
- `.env` and `secrets.toml` not committed.
- Rate limits are per process in memory: use one backend process, or add a shared limit at the proxy.
- Decide how long resumes are kept; nothing is deleted automatically.
- Groq key set only if you accept that resume text is sent to Groq when AI features are used.

## Troubleshooting
| Message | Cause |
|---|---|
| Optimizer storage returned 404 | migration not run |
| Optimizer storage returned 401/403 | `SUPABASE_KEY` is not the service-role key |
| Optimizer storage could not be reached | wrong `SUPABASE_URL` or no network |
| 429 Too many requests | per-user limit; wait the stated seconds |
