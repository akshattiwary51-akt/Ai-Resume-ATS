"""PDF and DOCX export tests. Offline; files are re-read programmatically (no OCR)."""
import io
import subprocess
import sys

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfReader

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import groq_parser
from backend.services.optimizer import export
from backend.services.optimizer.document import ResumeDocument, Section
from backend.services.resume_builder import render, schema

ALL = list(export.TEMPLATES)


def make(**extra):
    data = {"contact": {"name": "José Müller", "email": "jose@example.com", "location": "São Paulo, Brasil"},
            "summary": "Engineer who writes clear code.", "skills": ["Python", "Git"],
            "experience": [{"id": "e1", "title": "Engineer", "company": "Café Ångström", "start": {"year": 2022, "month": 3},
                            "is_current": True, "bullets": ["Built APIs — fast & reliable • 99.9% uptime", "Cut cost by ₹5,00,000"]}],
            "education": [{"id": "d1", "degree": "B.Tech", "school": "PICT", "start": {"year": 2018}, "end": {"year": 2022}}],
            "custom_sections": [{"id": "aw", "title": "Awards", "type": "bullets", "items": ["Hackathon winner"]}]}
    data.update(extra)
    return render.to_document(schema.BuilderResume.model_validate(data))


def long_resume(jobs=14):
    experience = [{"id": f"j{i}", "title": f"Role {i}", "company": f"Company {i}", "start": {"year": 2000 + i},
                   "bullets": [f"Delivered result number {n} on project {i}: " + "with a long description " * 3 for n in range(6)]}
                  for i in range(jobs)]
    return make(experience=experience)


def pdf_text(data):
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)


@pytest.mark.parametrize("template", ALL)
def test_pdf_is_valid_complete_and_unicode_safe(template):
    document = make()
    before = document.model_dump()
    data = export.to_pdf(document, template)
    assert data.startswith(b"%PDF") and len(PdfReader(io.BytesIO(data)).pages) == 1
    text = pdf_text(data)
    for expected in ("José Müller", "São Paulo", "Café Ångström", "₹5,00,000", "Hackathon winner", "Awards"):
        assert expected.lower() in text.lower(), (template, expected)   # the Minimal template upper-cases headings
    assert "Page 1 of" not in text                      # one page: no page number clutter
    assert document.model_dump() == before             # exporting never changes the document


def test_multi_page_pdf_keeps_all_content_and_numbers_pages():
    document = long_resume()
    data = export.to_pdf(document, "modern")
    pages = PdfReader(io.BytesIO(data)).pages
    assert len(pages) >= 3
    text = pdf_text(data)
    assert "Page 1 of" in text and f"of {len(pages)}" in text
    assert "Role 0" in text and "Role 13" in text and text.count("Delivered result number") == 14 * 6


def test_long_bullets_wrap_without_clipping():
    bullet = "Reduced processing time " + "across many independent services " * 30
    data = export.to_pdf(make(experience=[{"id": "a", "title": "T", "company": "C", "bullets": [bullet.strip()]}]), "classic")
    flat = "".join(pdf_text(data).split())
    assert "".join(bullet.split()) in flat


def test_only_required_sections_still_export():
    document = render.to_document(schema.BuilderResume.model_validate({"contact": {"name": "A B"}, "skills": ["Python"]}))
    assert [s.name for s in document.sections] == ["header", "skills"]
    for fmt in (export.to_pdf, export.to_docx):
        assert fmt(document, "minimal")


def test_user_text_is_escaped_not_rendered_as_markup():
    nasty = '<script>alert(1)</script> & <b>bold</b> "quoted"'
    document = make(summary=nasty)
    assert "<script>" not in export.to_html(document, "classic") and "&lt;script&gt;" in export.to_html(document, "classic")
    assert "<script>alert(1)</script>" in pdf_text(export.to_pdf(document, "classic"))
    paragraphs = [p.text for p in DocxDocument(io.BytesIO(export.to_docx(document, "classic"))).paragraphs]
    assert nasty in paragraphs


def test_control_characters_are_removed_instead_of_breaking_the_files():
    document = ResumeDocument(sections=[Section(name="header", lines=["Name\x00\x0b Here"]),
                                       Section(name="skills", heading="Skills", lines=["Py\x08thon"])])
    assert export.to_docx(document, "classic") and export.to_pdf(document, "classic")


def test_pdf_never_fetches_resources():
    document = make(summary='<img src="https://evil.example/x.png"><link rel=stylesheet href="file:///etc/passwd">')
    assert export.to_pdf(document, "classic").startswith(b"%PDF")


# ------------------------------------------------------------------ DOCX

@pytest.mark.parametrize("template", ALL)
def test_docx_reopens_with_headings_bullets_and_section_order(template):
    document = make()
    data = export.to_docx(document, template)
    reopened = DocxDocument(io.BytesIO(data))
    assert reopened.tables == [] and data[:2] == b"PK"
    styles = [(p.style.name, p.text) for p in reopened.paragraphs]
    assert styles[0] == ("Title", "José Müller")
    headings = [t for s, t in styles if s == "Heading 1"]
    assert headings == [s.heading.rstrip(":") for s in document.sections if s.heading]
    assert headings == ["Summary", "Skills", "Experience", "Education", "Awards"]
    assert [t for s, t in styles if s == "List Bullet"] == [
        "Built APIs — fast & reliable • 99.9% uptime", "Cut cost by ₹5,00,000", "Hackathon winner"]
    spec = export.TEMPLATES[template]
    normal_font = reopened.styles["Normal"].font
    assert normal_font.name == spec["docx_font"] and reopened.styles["Heading 1"].font.name == spec["docx_font"]
    section = reopened.sections[0]
    assert round(section.left_margin.mm) == spec["margin"] and round(section.page_width.mm) == 210


def test_docx_with_many_entries_and_all_content_survives():
    document = long_resume()
    reopened = DocxDocument(io.BytesIO(export.to_docx(document, "modern")))
    texts = [p.text for p in reopened.paragraphs]
    assert sum(t.startswith("Delivered result number") for t in texts) == 14 * 6
    assert texts.index("Role 0, Company 0 (2000)") < texts.index("Role 13, Company 13 (2013)")


def test_docx_validation_rejects_corrupt_and_mismatched_files():
    document = make()
    good = export.to_docx(document, "classic")
    with pytest.raises(export.ExportError):
        export.validate_docx(good[: len(good) // 2], document)
    with pytest.raises(export.ExportError):
        export.validate_docx(b"not a zip", document)
    other = make(summary="A different summary")
    with pytest.raises(export.ExportError):
        export.validate_docx(good, other)
    assert export.validate_docx(good, document)["headings"] == 6


# ------------------------------------------------------------------ WeasyPrint availability

BLOCKER = """
import sys, importlib.abc
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == 'weasyprint' or name.startswith('weasyprint.'):
            raise OSError('cannot load library libgobject-2.0-0.dll')
sys.meta_path.insert(0, Block())
import backend.main
from backend.services.optimizer import export
print('STARTED', export.pdf_available()['available'])
"""


def test_application_starts_without_weasyprint_and_reports_it():
    out = subprocess.run([sys.executable, "-c", BLOCKER], capture_output=True, text=True, timeout=120,
                         env={**__import__("os").environ, "GROQ_API_KEY": ""})
    assert out.returncode == 0, out.stderr[-500:]
    assert "STARTED False" in out.stdout


def test_pdf_api_returns_503_and_docx_still_works(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "x.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    from backend.services import pdf_export
    monkeypatch.setattr(export, "load_weasyprint", lambda: (_ for _ in ()).throw(pdf_export.PdfUnavailable("x")))
    app.dependency_overrides[get_current_user] = lambda: "alice"
    try:
        client = TestClient(app)
        draft = client.post("/api/v1/resume-builder/drafts", json={"data": {
            "contact": {"name": "A B"}, "skills": ["Python"]}}).json()
        version = client.post(f"/api/v1/resume-builder/drafts/{draft['id']}/finalize", json={"revision": 1}).json()["version"]
        pdf = client.get(f"/api/v1/optimizer/versions/{version['version_id']}/export?format=pdf")
        assert pdf.status_code == 503 and "PDF export is unavailable" in pdf.json()["detail"]
        assert client.get(f"/api/v1/optimizer/versions/{version['version_id']}/export?format=docx").status_code == 200
        assert client.get("/api/v1/resume-builder/status").json()["exports"]["pdf"]["available"] is False
        # a draft id is not an exportable version
        assert client.get(f"/api/v1/optimizer/versions/{draft['id']}/export?format=docx").status_code == 404
    finally:
        app.dependency_overrides.clear()
