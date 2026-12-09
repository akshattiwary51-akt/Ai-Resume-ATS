# Windows troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `OSError: cannot load library 'libgobject-2.0-0'` when exporting PDF | GTK/Pango missing | See WINDOWS_SETUP.md section 3. The rest of the app is unaffected |
| PDF still fails after installing MSYS2 | DLL directory not visible to Python 3.8+ | Set `WEASYPRINT_DLL_DIRECTORIES=C:\msys64\ucrt64\bin` and restart the backend |
| `'venv\Scripts\activate' cannot be loaded` (PowerShell) | execution policy | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `pip install` fails building a package | no wheel for your Python | use Python 3.11 (3.12+ may lack wheels for some NLP packages) |
| `Can't find model 'en_core_web_md'` | spaCy model not downloaded | `python -m spacy download en_core_web_md`; the backend falls back to `en_core_web_sm` |
| Port 8000/8501 already in use | an old server is running | `netstat -ano \| findstr :8000` then `taskkill /PID <pid> /F` |
| Streamlit shows "Backend unreachable" | backend not started or other port | start uvicorn first; check `BACKEND_URL` in `.env` |
| Browser tests: `Executable doesn't exist` | Chromium not installed | `python -m playwright install chromium` |
| Word check prints `NOT RUN` | Word/pywin32 absent | install Word and `pip install pywin32`; NOT RUN is never a pass |
| Slow first start | model download / import of PyTorch | expected once; set `HF_HOME` to relocate the cache |
| Paths with spaces or very long paths | legacy MAX_PATH | clone near the drive root (`C:\ai-resume-ats`) |
