"""Single-column, text-based PDF and DOCX export, verified before download.

Only finalized versions are exported (the API exports by version id). WeasyPrint is loaded
lazily, so the application starts and every other feature works without it."""
import html
import io
import re
import zipfile
from xml.etree import ElementTree
from typing import Dict

from backend.services.optimizer.document import ResumeDocument
from backend.services.pdf_export import PdfUnavailable as _NativePdfUnavailable
from backend.services.pdf_export import UNAVAILABLE, _block_all_urls, load_weasyprint
from backend.services.scoring_engine import BULLET_RE

# label: shown to users. accent: heading colour (None = black). rule: line under headings.
TEMPLATES = {
    "classic": {"label": "Classic ATS-friendly", "font": "Georgia, 'DejaVu Serif', serif", "docx_font": "Georgia",
                "size": 10.5, "margin": 18, "accent": None, "rule": True, "caps": False},
    "minimal": {"label": "Minimal single-column", "font": "Arial, 'DejaVu Sans', sans-serif", "docx_font": "Arial",
                "size": 10.5, "margin": 20, "accent": None, "rule": False, "caps": True},
    "modern": {"label": "Modern professional", "font": "Calibri, Carlito, 'DejaVu Sans', sans-serif",
               "docx_font": "Calibri", "size": 10.5, "margin": 16, "accent": "1F4E79", "rule": True, "caps": False},
    "compact": {"label": "Compact", "font": "Arial, 'DejaVu Sans', sans-serif", "docx_font": "Arial",
                "size": 9.5, "margin": 12, "accent": None, "rule": True, "caps": False},
}
_PAGE_NUMBER = re.compile(r"Page\s*\d+\s*of\s*\d+")


class ExportError(RuntimeError):
    pass


class PdfUnavailable(ExportError):
    """PDF export cannot run here. Everything else in the application still works."""


def pdf_available() -> Dict:
    try:
        load_weasyprint()
        return {"available": True, "reason": ""}
    except _NativePdfUnavailable:
        return {"available": False, "reason": UNAVAILABLE}


def _clean(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)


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


def to_html(document: ResumeDocument, template: str, page_numbers: bool = False) -> str:
    style = TEMPLATES[template]
    parts = []
    for kind, text in _blocks(document):
        # Bullets are real characters: CSS list markers are extracted out of order.
        if kind == "bullet":
            parts.append(f'<p class="bullet">• {html.escape(text)}</p>')      # user text is always escaped
        else:
            tag = {"name": "h1", "heading": "h2"}.get(kind, "p")
            cls = ' class="contact"' if kind == "contact" else ""
            parts.append(f"<{tag}{cls}>{html.escape(text)}</{tag}>")
    accent = f"#{style['accent']}" if style["accent"] else "#111"
    rule = f"border-bottom: 1px solid {accent if style['accent'] else '#555'};" if style["rule"] else ""
    caps = "text-transform: uppercase; letter-spacing: 0.06em; font-size: 0.95em;" if style["caps"] else ""
    footer = ("@bottom-center { content: \"Page \" counter(page) \" of \" counter(pages); "
              "font-size: 8pt; color: #666; }") if page_numbers else ""
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: {style['margin']}mm; {footer} }}
body {{ font-family: {style['font']}; font-size: {style['size']}pt; line-height: 1.35; color: #111;
        font-variant-ligatures: none; overflow-wrap: break-word; }}
h1 {{ font-size: 1.7em; margin: 0 0 2pt; color: {accent}; }}
h2 {{ font-size: 1.1em; {rule} {caps} color: {accent}; margin: 10pt 0 4pt; break-after: avoid; }}
p {{ margin: 0 0 2pt; orphans: 2; widows: 2; }} p.contact {{ color: #333; }}
p.bullet {{ padding-left: 11pt; text-indent: -8pt; }}
</style></head><body>{''.join(parts)}</body></html>"""


def _verify(extracted: str, document: ResumeDocument, bullet_marker: bool = False) -> None:
    """Every block must be present, in reading order. bullet_marker: the file shows a literal "•"
    before each bullet (PDF). It is stated, not guessed, because user text may contain "•" too."""
    haystack, position = re.sub(r"\s+", "", extracted), 0
    for kind, text in _blocks(document):
        needle = re.sub(r"\s+", "", f"•{text}" if kind == "bullet" and bullet_marker else text)
        found = haystack.lower().find(needle.lower(), position)
        if found < 0:
            raise ExportError("The generated file did not contain all resume text in order")
        position = found + len(needle)


def to_pdf(document: ResumeDocument, template: str = "classic") -> bytes:
    try:
        HTML, _ = load_weasyprint()
    except _NativePdfUnavailable as exc:
        raise PdfUnavailable(UNAVAILABLE) from exc
    rendered = HTML(string=to_html(document, template), url_fetcher=_block_all_urls).render()
    if len(rendered.pages) > 1:                      # page numbers only where they help
        rendered = HTML(string=to_html(document, template, page_numbers=True), url_fetcher=_block_all_urls).render()
    data = rendered.write_pdf()
    from pypdf import PdfReader
    pages = PdfReader(io.BytesIO(data)).pages
    # Page breaks can split a long line, so check against the joined pages (without the footers).
    _verify("".join(_PAGE_NUMBER.sub("", page.extract_text() or "") for page in pages), document, bullet_marker=True)
    return data


def _docx_style(out, name: str, font: str, size: float, color, bold: bool, rule: bool, space_before: float,
                caps: bool = False):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor
    style = out.styles[name]
    style.font.name, style.font.size, style.font.bold = font, Pt(size), bold
    style.font.all_caps = caps
    style.font.color.rgb = RGBColor.from_string(color or "000000")
    properties = style.element.get_or_add_rPr()
    fonts = properties.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        properties.append(fonts)
    for attribute in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(attribute), font)
    for attribute in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        fonts.attrib.pop(qn(attribute), None)            # theme fonts would override the chosen font
    style.paragraph_format.space_before, style.paragraph_format.space_after = Pt(space_before), Pt(3)
    style.paragraph_format.keep_with_next = name.startswith(("Heading", "Title"))
    if rule:
        border = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        for key, value in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", color or "555555")):
            bottom.set(qn(key), value)
        border.append(bottom)
        style.element.get_or_add_pPr().append(border)


def _page_number_footer(section) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    paragraph = section.footer.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    run.append(text)
    field.append(run)
    paragraph._p.append(field)


def to_docx(document: ResumeDocument, template: str = "classic") -> bytes:
    from docx import Document
    from docx.shared import Mm, Pt

    style = TEMPLATES[template]
    out = Document()
    font, accent = style["docx_font"], style["accent"]
    _docx_style(out, "Normal", font, style["size"], "111111", False, False, 0)
    out.styles["Normal"].paragraph_format.space_after = Pt(2)
    _docx_style(out, "Title", font, style["size"] * 1.7, accent or "111111", True, False, 0)
    _docx_style(out, "Heading 1", font, style["size"] * 1.1, accent or "111111", True, style["rule"], 10, style["caps"])
    _docx_style(out, "List Bullet", font, style["size"], "111111", False, False, 0)
    for section in out.sections:
        section.page_width, section.page_height = Mm(210), Mm(297)
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(section, side, Mm(style["margin"]))
        _page_number_footer(section)
    out.core_properties.title, out.core_properties.author = "Resume", ""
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
    validate_docx(data, document)
    return data


def validate_docx(data: bytes, document: ResumeDocument) -> Dict[str, int]:
    """Structural checks only. This does NOT prove Microsoft Word opens the file."""
    from docx import Document
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            if package.testzip() is not None:
                raise ExportError("The DOCX package is corrupt")
            names = set(package.namelist())
            for part in names:
                if part.endswith((".xml", ".rels")):
                    ElementTree.fromstring(package.read(part))  # every XML part must be well formed
        if not {"[Content_Types].xml", "word/document.xml", "word/styles.xml"} <= names:
            raise ExportError("The DOCX package is missing required parts")
        reopened = Document(io.BytesIO(data))
    except (zipfile.BadZipFile, KeyError, ValueError, ElementTree.ParseError) as exc:
        raise ExportError("The generated DOCX could not be reopened") from exc
    if reopened.tables:
        raise ExportError("The DOCX contains a table; the ATS layouts are table-free")
    blocks = list(_blocks(document))
    paragraphs = [p for p in reopened.paragraphs]
    headings = sum(p.style.name.startswith(("Heading", "Title")) for p in paragraphs)
    bullets = sum(p.style.name == "List Bullet" for p in paragraphs)
    if headings != sum(k in ("name", "heading") for k, _ in blocks) or bullets != sum(k == "bullet" for k, _ in blocks):
        raise ExportError("The DOCX heading or bullet structure does not match the resume")
    expected = [text for kind, text in blocks if kind in ("name", "heading")]
    found = [p.text for p in paragraphs if p.style.name.startswith(("Heading", "Title"))]
    if found != expected:
        raise ExportError("The DOCX headings (including custom sections) or their order changed")
    _verify("\n".join(p.text for p in paragraphs), document)
    return {"paragraphs": len(paragraphs), "headings": headings, "bullets": bullets}
