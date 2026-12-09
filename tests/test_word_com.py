"""Real-Word check. Runs only on Windows with Word + pywin32 (marker: word); skipped everywhere else."""
import importlib.util
import sys

import pytest

pytestmark = [pytest.mark.word, pytest.mark.windows]


@pytest.mark.skipif(sys.platform != "win32" or importlib.util.find_spec("win32com") is None,
                    reason="needs Windows with pywin32 and Microsoft Word")
def test_word_opens_generated_docx():
    from scripts import verify_docx_in_word as script
    code = script.main(["--generate"])
    if code == script.NOT_RUN:
        pytest.skip("Microsoft Word is not installed")
    assert code == 0


def test_script_reports_not_run_off_windows(capsys):
    if sys.platform == "win32":
        pytest.skip("covered by the real check on Windows")
    from scripts import verify_docx_in_word as script
    assert script.main(["--generate"]) == script.NOT_RUN
    assert "NOT RUN" in capsys.readouterr().out
