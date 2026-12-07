import io
import logging

logger = logging.getLogger('ats_resume_scorer')

UNAVAILABLE = ("PDF export is unavailable on this server: WeasyPrint or its system libraries could not be "
               "loaded. Administrators: see docs/DEPLOYMENT.md (on Windows install the GTK runtime).")


class PdfUnavailable(ImportError):
    """WeasyPrint, or a native library it needs (for example libgobject on Windows), is missing."""


def load_weasyprint():
    """Import WeasyPrint only when a PDF is requested, so the application starts without it.
    A missing native library raises OSError, not ImportError, so both are handled."""
    try:
        from weasyprint import CSS, HTML
        return HTML, CSS
    except (ImportError, OSError) as exc:
        logger.error("WeasyPrint could not be loaded: %s", type(exc).__name__)
        raise PdfUnavailable(UNAVAILABLE) from exc


def _block_all_urls(url: str, *args, **kwargs):
    """Reports are self-contained; never fetch files or network resources."""
    raise ValueError('External resources are disabled in PDF reports')

def generate_combined_pdf(html_docs: dict[str, str]) -> bytes:
    HTML, CSS = load_weasyprint()

    documents = []
    
    # Render all 3 HTML strings to WeasyPrint Document objects
    for name, html_str in html_docs.items():
        doc = HTML(string=html_str, url_fetcher=_block_all_urls).render()
        documents.append(doc)
    
    # Merge them into the first document
    first_doc = documents[0]
    for other_doc in documents[1:]:
        for page in other_doc.pages:
            first_doc.pages.append(page)
            
    # Write combined PDF bytes
    pdf_bytes = first_doc.write_pdf()
    return pdf_bytes
