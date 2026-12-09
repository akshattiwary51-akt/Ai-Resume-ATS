# Windows 11 setup (Python 3.11)

Tested target: Windows 11, Python 3.11.x, PowerShell. Nothing here needs administrator rights except
installing MSYS2 (optional, PDF only).

## 1. Install
```powershell
cd C:\ai-resume-ats
py -3.11 -m venv venv
venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m spacy download en_core_web_md      # or en_core_web_sm
copy .env.example .env                       # then edit; never commit .env
```
`sentence-transformers` (PyTorch, ~2 GB) is optional: the backend imports it lazily and falls back to the
deterministic scorer when it is absent. Skip it with
`Get-Content requirements.txt | Where-Object { $_ -notmatch '^sentence-transformers' } | Set-Content r.txt; pip install -r r.txt`.

## 2. Run
```powershell
python -m uvicorn backend.main:app --reload          # terminal 1
python -m streamlit run frontend/streamlit_app.py    # terminal 2
```

## 3. PDF export (optional)
WeasyPrint is loaded **only when a PDF is requested**; the app starts and every other feature
(including DOCX export) works without it. PDF needs the GTK/Pango runtime:

1. Install MSYS2 from https://www.msys2.org
2. In the *MSYS2 UCRT64* shell: `pacman -S mingw-w64-ucrt-x86_64-pango`
3. Tell WeasyPrint where the DLLs are (PowerShell, per session or in System Environment Variables):
   `$env:WEASYPRINT_DLL_DIRECTORIES = "C:\msys64\ucrt64\bin"`
4. Check: `python -c "from backend.services.optimizer import export; print(export.pdf_available())"`

If PDF export is unavailable the API answers with a clear message (HTTP 503), not a crash.

## 4. Tests
```powershell
python -m pytest tests -v                                   # no live services needed
python -m pytest tests -v -m "not browser"                  # skip the Chromium tests
python -m pytest tests/integration/test_groq_live.py -m groq_live -v        # needs GROQ_API_KEY
python -m pytest tests/integration -m supabase_live -v                       # needs SUPABASE_STAGING_*
python scripts\verify_docx_in_word.py --generate           # needs Microsoft Word + pip install pywin32
```
Markers: `unit, integration, groq_live, supabase_live, windows, browser, word` (see `pytest.ini`).
Browser tests need `pip install playwright==1.63.0` and `python -m playwright install chromium`.

## 5. Dependency audit (not upgraded blindly)
| Package | Declared | Windows note |
|---|---|---|
| FastAPI / Uvicorn | `>=0.110` / `>=0.27` | pure Python; `uvicorn[standard]` installs fine on Windows (uvloop is skipped automatically) |
| Streamlit | `>=1.38` | works; the offline-draft component needs a version with `declare_component` + `st.fragment` (>=1.37). Developed against 1.68 |
| supabase | `>=2.4` | pure Python |
| WeasyPrint | `>=60` | needs GTK/Pango (section 3); optional and lazy |
| pypdf, pdfplumber, python-docx | `>=4`, `>=0.11`, `>=1.1` | pure Python wheels |
| spaCy | `>=3.7,<4` | wheels exist for 3.11; model downloaded separately |
| sentence-transformers / huggingface_hub | `>=2.5` | optional; large PyTorch download; first run downloads model files into your user cache |
| groq | `>=0.13` | pure Python; tested with 1.7.0 |
| python-magic-bin | win32 only | already selected by an environment marker |

Windows CI (`.github/workflows/windows-tests.yml`) has not yet been executed by the maintainers of this
change; its results are therefore **not** claimed anywhere in the docs.
