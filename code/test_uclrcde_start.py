"""Phone launcher and offline mockup checks using only the standard library."""

import http.client
import io
import os
import re
import shutil
import socket
import stat
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stdout
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

import uclrcde_start as launcher
import uclrcde_ui as ui
import uclrcde_ui_folder_check as folder_check


MOCKUPS = Path(__file__).resolve().parents[1] / "ui" / "mockups"


class _PageLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []
        self.tabs = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        self.assets.extend(value for key, value in attributes if key in ("href", "src", "action"))
        if tag == "a" and "data-tab" in attrs:
            self.tabs.append((attrs["data-tab"], attrs["href"]))


class UclrcdeProductDesignTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="uclrcde_start_")
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)

    def test_start_02_creates_private_default_outside_repository(self):
        with patch.object(Path, "home", return_value=self.folder):
            workspace = launcher.prepare_workspace()
        self.assertEqual(workspace, self.folder.resolve() / "uclrcde_data")
        self.assertFalse(workspace.is_relative_to(launcher.REPOSITORY))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(workspace.stat().st_mode), 0o700)
        self.assertEqual(launcher.prepare_workspace(workspace), workspace)

    def test_start_02_refuses_checkout_and_links_into_it(self):
        alias = self.folder / "checkout"
        alias.symlink_to(launcher.REPOSITORY, target_is_directory=True)
        for path in (launcher.REPOSITORY / "unsafe-workspace", launcher.REPOSITORY.parent, alias / "unsafe-workspace"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "outside the repository"):
                launcher.prepare_workspace(path)

    @unittest.skipUnless(os.name == "posix", "POSIX workspace permissions")
    def test_start_02_refuses_existing_shared_folder(self):
        shared = self.folder / "shared"
        shared.mkdir()
        shared.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "permissions 700"):
            launcher.prepare_workspace(shared)
        self.assertEqual(stat.S_IMODE(shared.stat().st_mode), 0o755)

    def test_start_02_refuses_non_loopback_hosts_before_creating_workspace(self):
        workspace = self.folder / "data"
        with patch.object(launcher, "run_legal_server") as server:
            for host in ("0.0.0.0", "192.0.2.50", "localhost", "::1"):
                with self.subTest(host=host), self.assertRaisesRegex(ValueError, r"must be 127\.0\.0\.1"):
                    launcher.start(workspace, host)
        server.assert_not_called()
        self.assertFalse(workspace.exists())

    def test_start_02_serves_on_loopback_after_an_occupied_port(self):
        stdout = io.StringIO()
        ready = launcher._StartupNotice()
        workspace = self.folder / "data"
        with socket.socket() as taken, redirect_stdout(stdout):
            taken.bind((launcher.HOST, 0))
            taken.listen()
            occupied_port = taken.getsockname()[1]
            with patch.object(launcher, "FIRST_PORT", occupied_port), patch.object(launcher, "_StartupNotice", return_value=ready):
                thread = threading.Thread(target=launcher.start, args=(workspace,), daemon=True)
                thread.start()
                try:
                    self.assertTrue(ready.wait(3), "the server did not start")
                    self.assertEqual(ready.server.server_address, ("127.0.0.1", ready.server_port))
                    self.assertGreater(ready.server_port, occupied_port)
                    with closing(http.client.HTTPConnection("127.0.0.1", ready.server_port, timeout=3)) as conn:
                        conn.request("GET", "/api/legal/app/welcome")
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200, response.read())
                    self.assertTrue((workspace / "uclrcde.sqlite3").is_file())
                finally:
                    if ready.is_set():
                        ready.server.shutdown()
                    thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(stdout.getvalue().splitlines(), [launcher.PRACTICE_NOTICE,
                         f"Open in Chrome: http://127.0.0.1:{ready.server_port}/"])

    def test_mockup_03_links_and_assets_are_local(self):
        for name in ("index.html", "mockups.css", "mockups.js"):
            with self.subTest(name=name):
                self.assertNotRegex((MOCKUPS / name).read_text(encoding="utf-8"), r"(?i)https?://")
        page = _PageLinks()
        page.feed((MOCKUPS / "index.html").read_text(encoding="utf-8"))
        self.assertCountEqual(page.assets, ["data:,", "mockups.css", "mockups.js", "#collect/notice",
                                           "#collect", "#prepare", "#ask", "#steps", "#tools"])
        self.assertEqual(page.tabs, [(name, f"#{name}") for name in ("collect", "prepare", "ask", "steps", "tools")])

    def test_mockup_03_buttons_and_links_have_48_pixel_minimum_height(self):
        styles = (MOCKUPS / "mockups.css").read_text(encoding="utf-8")
        targets = set()
        for selector, block in re.findall(r"([^{}]+)\{([^{}]+)\}", styles):
            for height in re.findall(r"\bmin-height\s*:\s*([^;}]+)", block):
                self.assertRegex(height.strip(), r"^\d+px$")
                self.assertGreaterEqual(int(height.strip().removesuffix("px")), 48)
                targets.update({part.strip() for part in selector.split(",")} & {"button", "a"})
        self.assertEqual(targets, {"button", "a"})

    def test_mockup_01_folder_check_allows_only_the_planned_mockup_files(self):
        copied_ui = self.folder / "ui"
        shutil.copytree(MOCKUPS.parent, copied_ui)
        handlers = ui.build_screen_handlers()
        self.assertEqual(folder_check.check_ui_folder_against_plan(str(copied_ui), handlers)["status"], "PASS")
        (copied_ui / "mockups" / "extra.js").touch()
        self.assertEqual(folder_check.check_ui_folder_against_plan(str(copied_ui), handlers)["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
