# ATS Resume Scorer

A web app that scores how well a resume matches a job description and returns actionable feedback. Built with FastAPI + Streamlit, using spaCy and Sentence Transformers for NLP and the Groq API for LLM-generated suggestions.

## Career Tools

Role suggestions, cover letters and interview questions. See [career tools](docs/CAREER_TOOLS.md).

See [setup and deployment](docs/DEPLOYMENT.md).

## Resume Builder

Resume Builder 2.0: autosaved drafts, editing saved resumes with numbered versions, unlimited jobs/projects/schools, structured dates, custom sections, and PDF/DOCX export in several layouts. Run `supabase/migrations/003_resume_builder_v2.sql` first (see [database setup](docs/RESUME_BUILDER_DATABASE_SETUP.md)). Docs: [overview](docs/RESUME_BUILDER_V2.md), [versions](docs/RESUME_VERSIONING.md), [custom sections](docs/CUSTOM_RESUME_SECTIONS.md), [export testing](docs/EXPORT_TESTING.md), [audit](docs/RESUME_BUILDER_2_AUDIT.md). The original form is described in [RESUME_BUILDER.md](docs/RESUME_BUILDER.md).

## Resume templates..

Resources page: blank single-column templates (classic, compact; PDF or DOCX) with [bracketed] placeholders. Endpoint: `GET /api/v1/optimizer/blank-template`.

## Dashboard

Latest, average and highest ATS score, score and job match trends, and often-missing skills, from
saved history (needs Supabase; newest 100 analyses; one scoring version at a time).

## Limits and history

Expensive endpoints are limited per user per minute (`RATE_LIMIT_AI`, `RATE_LIMIT_HEAVY`; 0 turns a
limit off). Counters are in memory, per server process. `GET /api/v1/history` takes `limit` (1–100,
default 50) and `offset`. With Supabase, back up `analyses`, then run
`supabase/migrations/002_analyses.sql`.

## Resume Optimizer

Review rule-based (and optionally AI-written) suggestions, approve the ones that are true,
save them as a new version, compare scores and export to PDF or DOCX. The original is never
changed. See [optimizer](docs/AI_RESUME_OPTIMIZER.md) (modes, endpoints, safety, limits),
[workflow](docs/OPTIMIZATION_WORKFLOW.md) and [versions](docs/RESUME_VERSIONING.md).
With Supabase, first run `supabase/migrations/001_resume_optimizer.sql`.

## What it does...

1. Upload a resume (PDF / DOCX / TXT) and paste a job description.
2. The backend parses the resume, extracts skills and experience, and compares them to the JD using semantic similarity.
3. You get a general ATS compatibility score and, with a job description, a separate job match score. Each component shows its evidence, deductions and suggestions ([how scoring works](docs/SCORING.md)). Scores are heuristics, not a prediction of any employer's system.
4. Past analyses are saved to your account so you can revisit them.

## Tech stack

- **Frontend:** Streamlit
- **Backend:** FastAPI (Python)
- **NLP:** spaCy (`en_core_web_md`), Sentence Transformers (`all-MiniLM-L6-v2`)
- **LLM:** Groq API (Llama 3)
- **Auth + Database:** Supabase (email/password and Google OAuth)
- **PDF report export:** WeasyPrint + Jinja2

## Project structure

```
ATS_SCORER/
├── backend/              FastAPI app, NLP services, API routes
├── frontend/             Streamlit app, views, components
├── docs/                 Architecture and upgrade plan specifications
├── tests/                Pytest suite (parsers, scoring, API endpoints)
├── jupyter notebooks/    Research and dataset prep (not used at runtime)
├── ml model/             Exported ML artifacts
├── requirements.txt      Combined backend + frontend dependencies
└── .env.example          Template for environment variables
```

## Setup

### 1. Clone and create a virtual environment

```bash
git clone <repo-url>
cd ATS_SCORER
python -m venv venv
source venv/bin/activate         # Windows: venv\Scripts\activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
python -m spacy download en_core_web_md
```

WeasyPrint needs system libraries on Linux:

```bash
# Fedora
sudo dnf install -y cairo pango gdk-pixbuf2 libffi

# Debian / Ubuntu
sudo apt install -y libcairo2 libpango-1.0-0 libpangoft2-1.0-0 libffi-dev
```

Windows 11: see [docs/WINDOWS_SETUP.md](docs/WINDOWS_SETUP.md) (PDF needs the GTK runtime; DOCX and everything else do not) and [docs/WINDOWS_TROUBLESHOOTING.md](docs/WINDOWS_TROUBLESHOOTING.md).

### 3. Configure environment variables

Copy the template and fill in your keys:

```bash
cp .env.example .env
```

You need:

- A **Supabase** project — grab `SUPABASE_URL`, `SUPABASE_KEY` (service role), and `SUPABASE_ANON_KEY` from Project Settings → API.
- A **Groq** API key from [console.groq.com](https://console.groq.com).
- (Optional) Google OAuth set up in the Supabase dashboard if you want Google sign-in.

The Streamlit frontend also reads Supabase config from `frontend/.streamlit/secrets.toml`. Copy `secrets.toml.example` to `secrets.toml` and fill it in.

### 4. Run the backend

From the project root:

```bash
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

The API is now at `http://localhost:8000`.

### 5. Run the frontend

In a new terminal (with the venv activated):

```bash
streamlit run frontend/streamlit_app.py
```

The app opens at `http://localhost:8501`.

## Resume File Support & PDF Extraction Strategy....

### Supported Formats
- **PDF (`.pdf`)**: Native text extraction with multi-extractor fallback.
- **Word Document (`.docx`)**: Structured paragraph, table, and hyperlink extraction via `python-docx`.
- **Plain Text (`.txt`)**: UTF-8 and Latin-1 decodable text.
- **Legacy Word (`.doc`)**: Not supported. Users are guided to convert `.doc` files to `.docx` or `.pdf`.

### PDF Extraction Pipeline (Strictly OCR-Free)
To ensure fast, privacy-preserving, and lightweight execution, this platform operates **100% OCR-free**:
1. **Validation**: Binary magic bytes and file size are validated before processing.
2. **Primary Extraction (`pypdf`)**: Extracts selectable text and hyperlinks page-by-page. If an individual page encounters an isolated error, processing continues for remaining pages.
3. **Quality Check (`is_usable_text`)**: The extracted text must contain at least 50 non-whitespace characters and 30 alphabetic characters to ensure meaningful resume content.
4. **Fallback (`pdfplumber`)**: If `pypdf` raises an error, encounters a damaged stream, or extracts insufficient text, the pipeline falls back to `pdfplumber`.
5. **No-OCR Policy**: If neither extractor finds usable text, a `NoExtractableTextError` is returned:
   > *"No selectable text was found in this PDF. Scanned/image-only resumes are not supported."*

### Troubleshooting & Export Guidance
- **Scanned or Image-only PDFs**: Export your resume directly from your word processor (e.g., Google Docs, Microsoft Word, Canva, or LaTeX) by choosing **File → Download / Export as PDF** rather than scanning a physical printout.
- **Password-Protected PDFs**: Unlocked PDFs are required. Remove passwords before uploading.
- **Corrupted / Truncated PDFs**: Re-download or re-export the PDF to ensure the stream header and trailer are intact.

### Running Automated Tests
Run the entire offline test suite:
```bash
python -m pytest tests -v
```

Run focused parser and API tests:
```bash
python -m pytest tests/test_resume_parser.py tests/test_api.py -v
```

## Notes for students & developers

- **Never commit `.env` or `secrets.toml`** — they hold API keys. Both are guarded in `.gitignore`.
- **Deterministic fallback mode:** If you don't have a Groq API key configured yet, the platform automatically switches to its deterministic regex & NLP parser.
- **Local Dev / Guest Mode:** When Supabase is not configured, guest mode is on by default for local testing. Once it is configured, guest mode is off unless you set `DEV_MODE=true`; never do that on a deployed server.
- The first run downloads the Sentence Transformer model (~80 MB) if enabled; it is cached afterwards.
- `docs/PHASE_1_AUDIT.md`, `docs/ARCHITECTURE.md`, and `docs/UPGRADE_PLAN.md` document the full architecture, bug audit, and roadmap.


## Tests

```bash
python -m pytest tests -v        # needs no internet, Groq, Supabase or credentials
```
Optional markers: `groq_live`, `supabase_live`, `browser`, `word`, `windows` (see `pytest.ini` and `docs/RESUME_BUILDER_2_1_TEST_REPORT.md`).
