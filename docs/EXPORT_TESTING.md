# Export testing

Templates: classic ATS-friendly, minimal single column, modern professional, compact. All are single-column, text-based (no images, no tables), HTML-escaped, with a page-number footer when more than one page. PDF is rendered with WeasyPrint, loaded on first use.

## Automated (`tests/test_builder_export.py`, 18 tests, offline)
PDF text extraction and order, multi-page output, Unicode, hostile text (`<script>`, `&`), every template; DOCX reopened with python-docx, no tables, heading and bullet styles, page-number field, text order; custom sections in both formats; draft content never exported; backend starts when WeasyPrint is missing.

## Manual-style check done here
All eight generated DOCX files (short 1 page, long 3-5 pages) were opened headlessly with LibreOffice: opened without error, names and awards present. One gap: "₹5,00,000" was not found in LibreOffice's text for the Arial-based layouts (compact, minimal), most likely font substitution in this Linux container; python-docx confirms the text is in the file. Not confirmed on Windows.

## Not verified
Microsoft Word was not available. Structural validation and the LibreOffice open check passed, but opening the files in Word has not been done and should be done once before release. Real ATS software was not tested.
