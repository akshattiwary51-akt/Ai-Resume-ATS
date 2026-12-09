"""Structural DOCX validation. These prove the package is sound; they do NOT prove Word opens it
(see scripts/verify_docx_in_word.py and tests/test_word_com.py for that)."""
import io
import zipfile

import pytest

from backend.services.optimizer import export
from tests.test_builder_export import make

pytestmark = pytest.mark.unit


def _rewrite(data, part, transform):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            body = src.read(name)
            dst.writestr(name, transform(body) if name == part else body)
    return out.getvalue()


def test_valid_docx_reports_structure_with_custom_section():
    document = make()
    info = export.validate_docx(export.to_docx(document, "classic"), document)
    assert info["headings"] == 6 and info["bullets"] == 3


def test_not_a_zip_is_rejected():
    with pytest.raises(export.ExportError):
        export.validate_docx(b"not a docx", make())


def test_missing_required_part_is_rejected():
    document = make()
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(export.to_docx(document, "classic"))) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            if name != "word/styles.xml":
                dst.writestr(name, src.read(name))
    with pytest.raises(export.ExportError, match="missing"):
        export.validate_docx(out.getvalue(), document)


def test_broken_xml_is_rejected():
    document = make()
    broken = _rewrite(export.to_docx(document, "classic"), "word/document.xml", lambda b: b[:-20])
    with pytest.raises(export.ExportError):
        export.validate_docx(broken, document)


def test_changed_section_order_is_rejected():
    document = make()
    data = export.to_docx(document, "classic")
    swapped = _rewrite(data, "word/document.xml",
                       lambda b: b.replace(b">Awards<", b">Zzz<"))
    with pytest.raises(export.ExportError):
        export.validate_docx(swapped, document)


def test_lost_content_is_rejected():
    document = make()
    data = export.to_docx(document, "classic")
    stripped = _rewrite(data, "word/document.xml", lambda b: b.replace(b"Hackathon winner", b"Hackathon"))
    with pytest.raises(export.ExportError):
        export.validate_docx(stripped, document)
