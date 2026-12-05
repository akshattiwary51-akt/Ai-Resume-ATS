"""Single-column, text-based PDF and DOCX export, verified before download."""
import html
import io
import re

from backend.services.optimizer.document import ResumeDocument
from backend.services.pdf_export import _block_all_urls
from backend.services.scoring_engine import BULLET_RE

TEMPLATES = {
    "classic": {"font": "Georgia, 'DejaVu Serif', serif", "docx_font": "Georgia", "size": 10.5, "margin": 18},
    "compact": {"font": "Arial, 'DejaVu Sans', sans-serif", "docx_font": "Arial", "size": 9.5, "margin": 12},
}


class ExportError(RuntimeError):
    pass


def _clean(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def _blocks(document: ResumeDocument):
    """(kind, text) pairs: name, contact, heading, bullet or line."""
    for section in document.sections:
        if section.heading:
            yield "heading", _clean(section.heading.rstrip(":"))
        for index, line in enumerate(section.lines):
            line = _clean(line)
            if section.name == "header":
                yield ("name" if index == 0 else "contact"), line
            elif BULLET_RE.match(line):
                yield "bullet", BULLET_RE.sub("", line)
            else:
                yield "line", line


def to_html(document: ResumeDocument, template: str) -> str:
    style = TEMPLATES[template]
    parts = []
    for kind, text in _blocks(document):
        # Bullets are real characters: CSS list markers are extracted out of order.
        if kind == "bullet":
            parts.append(f'<p class="bullet">• {html.escape(text)}</p>')
        else:
            tag = {"name": "h1", "heading": "h2"}.get(kind, "p")
            parts.append(f"<{tag}>{html.escape(text)}</{tag}>")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: {style['margin']}mm; }}
body {{ font-family: {style['font']}; font-size: {style['size']}pt; line-height: 1.35; color: #111;
        font-variant-ligatures: none; overflow-wrap: break-word; }}
h1 {{ font-size: 1.7em; margin: 0 0 2pt; }}
h2 {{ font-size: 1.1em; border-bottom: 1px solid #555; margin: 10pt 0 4pt; }}
p {{ margin: 0 0 2pt; }} p.bullet {{ padding-left: 11pt; text-indent: -8pt; }}
</style></head><body>{''.join(parts)}</body></html>"""


    return re.sub(r"[^a-z0-9]", "", text.lower())


def _verify(extracted: str, document: ResumeDocument) -> None:
    """Every block must be present, in reading order, with bullets beside their text."""
    haystack, position = re.sub(r"\s+", "", extracted), 0
    for kind, text in _blocks(document):
        needle = re.sub(r"\s+", "", f"•{text}" if kind == "bullet" and "•" in haystack else text)
        found = haystack.lower().find(needle.lower(), position)
        if found < 0:
            raise ExportError("The generated file did not contain all resume text in order")
        position = found + len(needle)


def to_pdf(document: ResumeDocument, template: str = "classic") -> bytes:
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as exc:
        raise ExportError("PDF export needs WeasyPrint and its system libraries") from exc
    data = HTML(string=to_html(document, template), url_fetcher=_block_all_urls).write_pdf()
    from pypdf import PdfReader
    pages = PdfReader(io.BytesIO(data)).pages
    # Page breaks can split a long line, so check against the joined pages.
    _verify("".join(page.extract_text() or "" for page in pages), document)
    return data


def to_docx(document: ResumeDocument, template: str = "classic") -> bytes:
    from docx import Document
    from docx.shared import Mm, Pt

    style = TEMPLATES[template]
    out = Document()
    normal = out.styles["Normal"]
    normal.font.name, normal.font.size = style["docx_font"], Pt(style["size"])
    normal.paragraph_format.space_after = Pt(2)
    for section in out.sections:
        section.page_width, section.page_height = Mm(210), Mm(297)
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(section, side, Mm(style["margin"]))
    for kind, text in _blocks(document):
        if kind == "name":
            out.add_heading(text, level=0)
        elif kind == "heading":
            out.add_heading(text, level=1)
        else:
            out.add_paragraph(text, style="List Bullet" if kind == "bullet" else "Normal")
    buffer = io.BytesIO()
    out.save(buffer)
    data = buffer.getvalue()
    _verify("\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs), document)
    return data
