r"""Open a DOCX in real Microsoft Word (Windows only, COM automation) and confirm it loads.

Usage:   python scripts\verify_docx_in_word.py path\to\resume.docx [--copy]
         python scripts\verify_docx_in_word.py --generate        (builds a sample resume first)

Exit codes: 0 = Word opened the file; 1 = Word reported a problem; 2 = NOT RUN
(not Windows, Word or pywin32 not installed). A NOT RUN result is never a pass.
Needs:   pip install pywin32  and a desktop installation of Microsoft Word.
This checks that Word can LOAD the file; it does not convert to PDF and does not alter the original
(the file is opened read-only; --copy verifies a temporary copy instead).
"""
import argparse
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

NOT_RUN = 2


def not_run(reason):
    print(f"WORD VERIFICATION: NOT RUN - {reason}")
    return NOT_RUN


def verify(path):
    if sys.platform != "win32":
        return not_run("Windows is required")
    try:
        import win32com.client  # type: ignore
        import pythoncom  # type: ignore
    except ImportError:
        return not_run("pywin32 is not installed (pip install pywin32)")
    pythoncom.CoInitialize()
    try:
        word = win32com.client.DispatchEx("Word.Application")
    except Exception:
        return not_run("Microsoft Word is not installed or cannot be started")
    word.Visible = False
    word.DisplayAlerts = 0
    document = None
    try:
        document = word.Documents.Open(os.path.abspath(path), ReadOnly=True, AddToRecentFiles=False,
                                       ConfirmConversions=False)
        paragraphs = document.Paragraphs.Count
        print(f"WORD VERIFICATION: PASSED - Word opened the file ({paragraphs} paragraphs, "
              f"Word {word.Version})")
        return 0 if paragraphs > 0 else 1
    except Exception as exc:
        print(f"WORD VERIFICATION: FAILED - Word could not open the file ({type(exc).__name__})")
        return 1
    finally:
        try:
            if document is not None:
                document.Close(SaveChanges=0)
        finally:
            word.Quit(SaveChanges=0)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?")
    parser.add_argument("--copy", action="store_true", help="verify a temporary copy")
    parser.add_argument("--generate", action="store_true", help="build a sample resume DOCX first")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        return not_run("Windows is required")
    path = args.path
    cleanup = None
    if args.generate:
        from backend.services.optimizer import export
        from tests.test_builder_export import make
        handle, path = tempfile.mkstemp(suffix=".docx")
        os.close(handle)
        with open(path, "wb") as fh:
            fh.write(export.to_docx(make(), "classic"))
        cleanup = path
    if not path or not os.path.isfile(path):
        print("Provide an existing .docx path or --generate")
        return 1
    if args.copy and not cleanup:
        handle, copy_path = tempfile.mkstemp(suffix=".docx")
        os.close(handle)
        shutil.copyfile(path, copy_path)
        path, cleanup = copy_path, copy_path
    try:
        return verify(path)
    finally:
        if cleanup and os.path.exists(cleanup):
            os.remove(cleanup)


if __name__ == "__main__":
    sys.exit(main())
