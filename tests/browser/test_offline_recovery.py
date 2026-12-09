"""Real-browser test of offline recovery: IndexedDB, tab/browser restart, reconnection and conflicts.

Opt-in (it starts a backend and Streamlit on local ports and drives Chromium):
    RUN_BROWSER_TESTS=1 python -m pytest tests/browser -v -m browser
"""
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[2]

if os.getenv("RUN_BROWSER_TESTS") != "1":
    pytest.skip("browser tests are opt-in: set RUN_BROWSER_TESTS=1", allow_module_level=True)
sync_api = pytest.importorskip("playwright.sync_api")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Stack:
    def __init__(self, tmp):
        self.tmp, self.api_port, self.ui_port = Path(tmp), free_port(), free_port()
        self.env = {**os.environ, "OPTIMIZER_DB": str(self.tmp / "opt.db"), "SUPABASE_URL": "", "SUPABASE_KEY": "",
                    "DEV_MODE": "true", "GROQ_API_KEY": "", "PYTHONPATH": str(ROOT)}
        self.api = self.ui = None

    def start_api(self):
        self.api = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(self.api_port)],
                                    cwd=ROOT, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait(f"http://127.0.0.1:{self.api_port}/api/v1/health")

    def stop_api(self):
        if self.api:
            self.api.send_signal(signal.SIGTERM)
            self.api.wait(15)
            self.api = None

    def start_ui(self):
        secrets = self.tmp / ".streamlit"
        secrets.mkdir(exist_ok=True)
        (secrets / "secrets.toml").write_text(f'[backend]\nurl = "http://127.0.0.1:{self.api_port}"\n')
        self.ui = subprocess.Popen([sys.executable, "-m", "streamlit", "run", str(ROOT / "frontend/streamlit_app.py"),
                                    "--server.port", str(self.ui_port), "--server.headless", "true",
                                    "--browser.gatherUsageStats", "false"],
                                   cwd=self.tmp, env=self.env, stdout=open(self.tmp / "ui.log", "w"), stderr=subprocess.STDOUT)
        self.wait(f"http://127.0.0.1:{self.ui_port}/_stcore/health")

    @staticmethod
    def wait(url, seconds=40):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if requests.get(url, timeout=2).ok:
                    return
            except requests.RequestException:
                time.sleep(0.5)
        raise RuntimeError(f"{url} did not start")

    def stop(self):
        self.stop_api()
        if self.ui:
            self.ui.send_signal(signal.SIGTERM)
            self.ui.wait(15)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.ui_port}"

    def drafts(self):
        guest = requests.get(f"http://127.0.0.1:{self.api_port}/api/v1/health").ok
        assert guest
        return requests.get(f"http://127.0.0.1:{self.api_port}/api/v1/resume-builder/drafts",
                            headers={"Authorization": "Bearer dev-token"}).json()


@pytest.fixture()
def stack(tmp_path):
    s = Stack(tmp_path)
    s.start_api()
    s.start_ui()
    yield s
    s.stop()


def open_builder(page, url):
    page.goto(url)
    page.get_by_role("button", name="Resume Builder").first.click()
    page.wait_for_timeout(2500)


def status_text(page):
    return page.locator("[data-testid=stCaptionContainer]").all_inner_texts()


def wait_for(page, text, seconds=30):
    page.wait_for_function("t => document.body.innerText.includes(t)", arg=text, timeout=seconds * 1000)


def test_edits_made_while_the_server_is_down_survive_closing_and_restarting_the_browser(stack, tmp_path):
    profile = tmp_path / "profile"
    with sync_api.sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), headless=True)
        page = ctx.new_page()
        open_builder(page, stack.url)
        page.get_by_role("button", name="Start a new resume").click()
        page.get_by_label("Full name *").fill("Priya Sharma")
        page.keyboard.press("Tab")
        wait_for(page, "✅ Saved")                                           # 1-2: online, saved to the server
        assert len(stack.drafts()) == 1
        stack.stop_api()                                                  # 3: network to the backend lost
        page.get_by_role("textbox", name="Two or three sentences about you").fill("Written while offline.")
        page.keyboard.press("Control+Enter")
        wait_for(page, "Offline changes pending")                         # 4: still editing
        page.wait_for_timeout(1500)
        ctx.close()                                                       # 5: browser closed entirely

        ctx = p.chromium.launch_persistent_context(str(profile), headless=True)   # 6: browser restarted
        page = ctx.new_page()
        open_builder(page, stack.url)
        wait_for(page, "not saved to your account yet")                   # 7: pending draft found
        stack.start_api()                                                 # 8: network returns
        page.get_by_role("button", name="Restore").first.click()
        wait_for(page, "✅ Saved", seconds=45)                               # 9-10: synchronised and confirmed
        sync_api.expect(page.get_by_role("textbox", name="Two or three sentences about you")).to_have_value(
            "Written while offline.", timeout=15000)
        drafts = stack.drafts()
        assert len(drafts) == 1                                           # no duplicate draft
        full = requests.get(f"http://127.0.0.1:{stack.api_port}/api/v1/resume-builder/drafts/{drafts[0]['id']}",
                            headers={"Authorization": "Bearer dev-token"}).json()
        assert full["data"]["summary"] == "Written while offline."
        ctx.close()


def test_conflicting_server_change_is_resolved_by_choosing_per_section(stack, tmp_path):
    auth = {"Authorization": "Bearer dev-token"}
    base = f"http://127.0.0.1:{stack.api_port}/api/v1/resume-builder"
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        open_builder(page, stack.url)
        page.get_by_role("button", name="Start a new resume").click()
        page.get_by_label("Full name *").fill("Priya Sharma")
        page.keyboard.press("Tab")
        wait_for(page, "✅ Saved")
        page.wait_for_timeout(4000)                                       # let background saves settle
        draft = stack.drafts()[0]
        server = requests.get(f"{base}/drafts/{draft['id']}", headers=auth).json()
        server["data"]["summary"] = "Changed on another device."           # someone else saves first
        other = requests.patch(f"{base}/drafts/{draft['id']}", headers=auth,
                               json={"revision": server["revision"], "data": server["data"]})
        assert other.status_code == 200, other.text
        box = page.get_by_role("textbox", name="Two or three sentences about you")
        box.click()
        box.fill("My local edit.")
        page.wait_for_timeout(500)
        page.keyboard.press("Control+Enter")
        page.wait_for_timeout(500)
        page.keyboard.press("Tab")
        for _ in range(4):
            page.wait_for_timeout(2500)
            print("STATE:", box.input_value(), [t for t in status_text(page) if "revision" in t])
        try:
            wait_for(page, "changed somewhere else")
        except Exception:
            print("UI LOG:", (Path(tmp_path) / "ui.log").read_text()[-1500:])
            print("NO CONFLICT:", [t for t in status_text(page) if "Saved" in t or "Unsaved" in t or "failed" in t],
                  requests.get(f"{base}/drafts/{draft['id']}", headers=auth).json()["revision"])
            raise
        # both copies are still intact
        assert requests.get(f"{base}/drafts/{draft['id']}", headers=auth).json()["data"]["summary"] == \
            "Changed on another device."
        try:
            page.locator("[data-testid=stRadio] label", has_text="Saved copy").first.click(timeout=8000)
        except Exception:
            page.screenshot(path=os.getenv("BROWSER_DEBUG_SHOT", "/tmp/claude-0/conflict.png"), full_page=True)
            print("PAGE TEXT:", page.locator("[data-testid=stMain]").inner_text()[:2500])
            raise
        page.get_by_role("button", name="Apply my choices").click()
        try:
            wait_for(page, "✅ Saved", seconds=20)
        except Exception:
            print("AFTER APPLY:", page.locator("[data-testid=stMain]").inner_text()[:900])
            raise
        final = requests.get(f"{base}/drafts/{draft['id']}", headers=auth).json()
        assert final["data"]["summary"] == "Changed on another device."
        browser.close()
