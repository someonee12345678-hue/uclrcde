"""The door test for the web page (apccs #625): the app's own screens,
running on the device in a real browser, with the case sealed behind
a passphrase.

Same idea as test_uclrcde_door.py, for web/: open the page by its
plain link (the folder, no file name), pick a passphrase, start a
case, add a paper, ask a question, close, reopen — everything still
there. Plus the page's own rules: the same again with no internet;
a wrong passphrase opens nothing; after a delete, the browser's
storage holds no case words; 9 p.m. in Vancouver gives the same
"today" as noon; a missing runtime file is named out loud, never
silence. The start time and the download size are printed for the
issue. Skips when no Chrome is on PATH (except on GitHub, where the
CI installs one — there a missing browser is a failure).
"""

from __future__ import annotations

import base64
import functools
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
CHROME = shutil.which("chromium") or shutil.which("google-chrome") or shutil.which("chromium-browser")
ON_GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"
# The SR-4 clean copy runs every test file standalone with a short
# clock (test_uclrcde_source_registry.py); like test_uclrcde_door.py,
# the copy only has to open — the main run walks the whole visit.
IN_COPY = os.environ.get("UCLRCDE_SR4_PROOF_CHILD") == "1"
COPY_SKIP = "the main run walks the whole visit; the clean copy only has to open"
PASS = "correct horse battery"
PAPER = ("Jordan Sample served Alex Sample with an application about a "
         "family law matter on December 18, 2026. The application asks "
         "that the children live with Jordan.")
QUESTION = "when do I have to file a reply"


class Browser:
    """Chrome's own remote control (DevTools protocol) in a few lines —
    the same hand-rolled socket client as test_uclrcde_door.py, since
    the standard library has no WebSocket client."""

    def __init__(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="door-web-")
        self.process = subprocess.Popen(
            [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
             "--disable-background-networking", "--disable-dev-shm-usage",
             f"--user-data-dir={self.folder}", "--remote-debugging-port=0", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        note, until = Path(self.folder) / "DevToolsActivePort", time.time() + 30
        while not (note.exists() and note.read_text().strip()):
            if time.time() > until:
                raise RuntimeError("the browser did not start")
            time.sleep(0.1)
        port = int(note.read_text().split()[0])
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{port}/json/list") as reply:
            address = next(t for t in json.load(reply) if t["type"] == "page")["webSocketDebuggerUrl"]
        self.wire = socket.create_connection(("127.0.0.1", port), 60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.wire.sendall((f"GET {address.split(str(port), 1)[1]} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                           f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += self.wire.recv(1)
        self.count, self.events = 0, []
        for name in ("Runtime.enable", "Network.enable", "Page.enable"):
            self.cmd(name)
        self.cmd("Emulation.setTimezoneOverride", timezoneId="America/Vancouver")

    def _take(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            block = self.wire.recv(size - len(data))
            if not block:
                raise RuntimeError("the browser closed")
            data += block
        return data

    def _read(self) -> dict:
        text = b""
        while True:
            first, second = self._take(2)
            size = second & 127
            if size > 125:
                size = struct.unpack(">H", self._take(2))[0] if size == 126 else struct.unpack(">Q", self._take(8))[0]
            text += self._take(size)
            if first & 128:
                return json.loads(text) if first & 15 in (0, 1) else {}

    def cmd(self, method: str, **params) -> dict:
        self.count += 1
        data = json.dumps({"id": self.count, "method": method, "params": params}).encode()
        size = struct.pack(">BB", 129, 128 | len(data)) if len(data) < 126 else (
            struct.pack(">BBH", 129, 254, len(data)) if len(data) < 65536 else struct.pack(">BBQ", 129, 255, len(data)))
        mask = os.urandom(4)
        self.wire.sendall(size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        while True:
            message = self._read()
            if message.get("id") == self.count:
                if "error" in message:
                    raise AssertionError(f"{method}: {message['error']}")
                return message.get("result", {})
            if "method" in message:
                self.events.append(message)

    def js(self, expr: str, await_promise: bool = False):
        out = self.cmd("Runtime.evaluate", expression=expr,
                       returnByValue=True, awaitPromise=await_promise)
        result = out.get("result", {})
        if result.get("subtype") == "error" or out.get("exceptionDetails"):
            raise AssertionError(f"page error: {out.get('exceptionDetails')}")
        return result.get("value")

    def wait_js(self, expr: str, timeout: float = 60, what: str = ""):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.js(expr)
            except AssertionError:
                last = None
            if last:
                return last
            time.sleep(0.4)
        raise AssertionError(f"timed out waiting for {what or expr}; last={last!r}")

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except Exception:
            self.process.kill()
        self.wire.close()
        shutil.rmtree(self.folder, ignore_errors=True)


def serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.RequestHandlerClass.log_message = lambda *a: None  # type: ignore[attr-defined]
    server.handle_error = lambda *a: None  # the page often leaves before an answer arrives
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


def unlock(browser: Browser, words: str = PASS, timeout: float = 150) -> None:
    browser.wait_js("!!document.getElementById('lock') && !document.getElementById('lock').hidden",
                    timeout=30, what="the lock to show")
    browser.js(f"document.getElementById('pass').value = {json.dumps(words)}; true")
    browser.js("document.getElementById('lock-go').click(); true")
    browser.wait_js("document.getElementById('lock').hidden === true",
                    timeout=timeout, what="the engine to be ready after unlock")


NEEDS_WEB = "needs the full repo: web/ is not in the SR-4 clean copy"


@unittest.skipUnless(WEB.is_dir(), NEEDS_WEB)
@unittest.skipUnless(CHROME or ON_GITHUB, "no Chrome on PATH")
class DoorWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CHROME:
            raise AssertionError("no Chrome on PATH on GitHub — the CI must install one")
        cls.server, cls.base = serve(WEB)
        cls.browser = Browser()
        cls.browser.cmd("Page.enable")
        cls.browser.cmd("Runtime.enable")
        cls.browser.cmd("Network.enable")
        cls.browser.cmd("Emulation.setTimezoneOverride",
                        timezoneId="America/Vancouver")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.server.shutdown()

    def test_1_open_start_case_ask(self) -> None:
        b = self.browser
        started = time.time()
        b.cmd("Page.navigate", url=self.base)
        unlock(b)
        ready_in = time.time() - started
        files = json.loads((WEB / "sw.js").read_text(encoding="utf-8")
                           .split("FILES = ", 1)[1].split(";", 1)[0])
        total = sum((WEB / name).stat().st_size for name in files
                    if (WEB / name).exists())
        print(f"\nSTART_SECONDS {ready_in:.1f} DOWNLOAD_MB {total / 1e6:.2f} "
              f"FILES {len(files)}")
        b.wait_js("!!document.getElementById('matter')", what="the app's screens")
        b.js("document.getElementById('newcase-title').value = 'Sample v Sample'; true")
        b.js("document.getElementById('newcase-go').click(); true")
        # The app reloads itself after starting a case; the lock comes
        # back, and the case is already saved (save before answering).
        unlock(b)
        b.wait_js("!!document.querySelector('#matter option') && "
                  "document.getElementById('matter').value !== ''",
                  what="the started case to be open")
        b.js(f"document.getElementById('paper-paste').value = {json.dumps(PAPER)}; true")
        b.js("document.getElementById('paper-title').value = 'The application'; true")
        b.js("document.getElementById('paper-paste-add').click(); true")
        b.wait_js("(document.getElementById('paper-counts').textContent || '').length > 3",
                  timeout=60, what="the paper to be counted")
        b.js(f"document.getElementById('home-q').value = {json.dumps(QUESTION)}; true")
        b.js("document.getElementById('home-ask-go').click(); true")
        b.wait_js("(document.getElementById('home-answers').textContent || '').length > 10",
                  timeout=60, what="an answer from the engine")

    @unittest.skipIf(IN_COPY, COPY_SKIP)
    def test_2_close_reopen_everything_still_there(self) -> None:
        b = self.browser
        b.cmd("Page.navigate", url="about:blank")
        b.cmd("Page.navigate", url=self.base)
        unlock(b)
        b.wait_js("[...document.querySelectorAll('#matter option')]"
                  ".some(o => o.textContent.includes('Sample v Sample'))",
                  timeout=60, what="the case to still be listed")
        b.wait_js("(document.getElementById('paper-counts').textContent || '').length > 3",
                  timeout=60, what="the paper to still be counted")

    @unittest.skipIf(IN_COPY, COPY_SKIP)
    def test_3_offline_by_the_plain_link(self) -> None:
        b = self.browser
        b.cmd("Network.emulateNetworkConditions", offline=True,
              latency=0, downloadThroughput=0, uploadThroughput=0)
        try:
            b.cmd("Page.navigate", url=self.base)
            unlock(b)
            b.wait_js("[...document.querySelectorAll('#matter option')]"
                      ".some(o => o.textContent.includes('Sample v Sample'))",
                      timeout=60, what="the case to open offline")
        finally:
            b.cmd("Network.emulateNetworkConditions", offline=False,
                  latency=0, downloadThroughput=-1, uploadThroughput=-1)

    @unittest.skipIf(IN_COPY, COPY_SKIP)
    def test_4_wrong_passphrase_opens_nothing(self) -> None:
        b = self.browser
        b.cmd("Page.navigate", url=self.base)
        b.wait_js("!!document.getElementById('lock') && !document.getElementById('lock').hidden",
                  timeout=30, what="the lock to show")
        b.js("document.getElementById('pass').value = 'not the passphrase'; true")
        b.js("document.getElementById('lock-go').click(); true")
        b.wait_js("(document.getElementById('lock-error').textContent || '').includes('did not open')",
                  timeout=30, what="the wrong-passphrase message")
        self.assertFalse(b.js("document.getElementById('lock').hidden"))
        self.assertFalse(b.js("[...document.querySelectorAll('#matter option')]"
                              ".some(o => o.textContent.includes('Sample'))"))

    @unittest.skipIf(IN_COPY, COPY_SKIP)
    def test_5_evening_today_matches_noon(self) -> None:
        b = self.browser
        unlock(b)
        van = ZoneInfo("America/Vancouver")
        now = datetime.now(van)

        def shift_to(hour: int) -> float:
            target = datetime.combine(now.date(), dtime(hour, 0), tzinfo=van)
            return (target - now).total_seconds() * 1000

        days = []
        for hour in (21, 12):
            script = ("(() => { const Real = Date, off = %d; "
                      "class D extends Real { constructor(...a) { super(...(a.length ? a : [Real.now() + off])); } "
                      "static now() { return Real.now() + off; } } window.Date = D; })()" % int(shift_to(hour)))
            ident = b.cmd("Page.addScriptToEvaluateOnNewDocument", source=script)["identifier"]
            try:
                b.cmd("Page.navigate", url=self.base)
                unlock(b)
                days.append(b.js("[localDay(), new Date().toISOString().slice(0, 10)]"))
            finally:
                b.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=ident)
        self.assertEqual(days[0][0], days[1][0],
                         f"9 p.m. today {days[0][0]} != noon today {days[1][0]}")
        self.assertNotEqual(days[0][0], days[0][1],
                            "at 9 p.m. Vancouver the UTC date has already rolled over; "
                            "the page's today must be the local day, not the UTC day")

    @unittest.skipIf(IN_COPY, COPY_SKIP)
    def test_6_delete_leaves_no_case_words(self) -> None:
        b = self.browser
        b.cmd("Page.navigate", url=self.base)
        unlock(b)
        b.js("document.getElementById('delete-case').click(); true")
        b.js("document.getElementById('delete-go').click(); true")
        b.wait_js("!!document.getElementById('lock') && !document.getElementById('lock').hidden && "
                  "document.getElementById('lock-title').textContent.includes('Pick a passphrase')",
                  timeout=30, what="a fresh start after the delete")
        blob = b.js("""new Promise(done => {
          const open = indexedDB.open('uclrcde-web', 1);
          open.onsuccess = () => {
            const get = open.result.transaction('case').objectStore('case').get('current');
            get.onsuccess = () => done(get.result === undefined ? 'gone' : 'still-there');
            get.onerror = () => done('error');
          };
          open.onerror = () => done('error');
        })""", await_promise=True)
        self.assertEqual(blob, "gone")
        self.assertEqual(b.js("localStorage.length"), 0)


@unittest.skipUnless(WEB.is_dir(), NEEDS_WEB)
@unittest.skipUnless(CHROME or ON_GITHUB, "no Chrome on PATH")
class MissingFileTests(unittest.TestCase):
    @unittest.skipIf(IN_COPY, COPY_SKIP)
    def test_7_a_missing_runtime_file_is_named(self) -> None:
        if not CHROME:
            raise AssertionError("no Chrome on PATH on GitHub — the CI must install one")
        broken = Path(tempfile.mkdtemp(prefix="door-web-broken-"))
        for item in WEB.iterdir():
            if item.is_file() and item.name != "pyodide.asm.wasm":
                shutil.copy2(item, broken / item.name)
        server, base = serve(broken)
        browser = Browser()
        try:
            browser.cmd("Page.enable")
            browser.cmd("Runtime.enable")
            browser.cmd("Page.navigate", url=base)
            said = browser.wait_js(
                "[...document.querySelectorAll('[role=alert]')]"
                ".some(p => p.textContent.includes('pyodide.asm.wasm'))",
                timeout=90, what="the page to name the missing file out loud")
            self.assertTrue(said)
        finally:
            browser.close()
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
