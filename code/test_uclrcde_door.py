"""Opens the app in a real browser, at phone size, and presses every button.

The other tests check the engine. This one checks what a person meets. On
26 Dec 2026 every test was green while no button in the app worked: one
extra bracket had stopped the whole script, and nothing looked.

Needs Chrome or Chromium, which GitHub's own machines have. On GitHub a
missing browser is a failure, never a skip. Python's standard library only.
"""
import base64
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
from pathlib import Path

CODE = Path(__file__).resolve().parent
UI = CODE.parent / "ui"
sys.path.insert(0, str(CODE))
CHROME = next(filter(None, map(shutil.which, ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"))), None)
IN_COPY = os.environ.get("UCLRCDE_SR4_PROOF_CHILD") == "1"
SECTIONS = ("Collect", "Prepare", "Ask", "Steps", "Tools")
BUTTONS = "[...document.querySelectorAll('button')].filter(b => b.offsetParent && !b.closest('nav'))"
# type something into every box that can be seen, except the box that chooses the case
FILL = """(() => { const chooser = document.getElementById('matter');
  for (const box of document.querySelectorAll('input,textarea,select')) {
    if (box === chooser || !box.offsetParent || box.disabled || box.readOnly) continue;
    if (box.tagName === 'SELECT') { if (box.selectedIndex < 1 && box.options.length > 1) box.selectedIndex = 1; }
    else if (box.type === 'date') box.value = '2026-12-01';
    else if (box.type === 'number') box.value = '1';
    else if (!(['checkbox', 'radio', 'file'].includes(box.type)) && !box.value) box.value = 'pickup at five';
    for (const kind of ['input', 'change']) box.dispatchEvent(new Event(kind, {bubbles: true})); } })()"""


class Browser:
    """Chrome's own remote control (DevTools protocol) in a few lines."""

    def __init__(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="door-")
        self.process = subprocess.Popen(
            [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run", "--disable-background-networking",
             "--disable-dev-shm-usage", f"--user-data-dir={self.folder}", "--remote-debugging-port=0", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        note, until = Path(self.folder) / "DevToolsActivePort", time.time() + 30
        while not (note.exists() and note.read_text().strip()):
            if time.time() > until:
                raise RuntimeError("the browser did not start")
            time.sleep(0.1)
        port = int(note.read_text().split()[0])
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/json/list") as reply:
            address = next(t for t in json.load(reply) if t["type"] == "page")["webSocketDebuggerUrl"]
        self.wire = socket.create_connection(("127.0.0.1", port), 60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.wire.sendall((f"GET {address.split(str(port), 1)[1]} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += self.wire.recv(1)
        self.count, self.events = 0, []
        for name in ("Runtime.enable", "Network.enable", "Page.enable"):
            self.call(name)
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=740, deviceScaleFactor=1, mobile=True)
        self.call("Emulation.setTimezoneOverride", timezoneId="America/Vancouver")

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

    def call(self, method: str, **values) -> dict:
        self.count += 1
        data = json.dumps({"id": self.count, "method": method, "params": values}).encode()
        size = struct.pack(">BB", 129, 128 | len(data)) if len(data) < 126 else (
            struct.pack(">BBH", 129, 254, len(data)) if len(data) < 65536 else struct.pack(">BBQ", 129, 255, len(data)))
        mask = os.urandom(4)
        self.wire.sendall(size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        while True:
            message = self._read()
            if message.get("id") == self.count:
                return message.get("result", {})
            if "method" in message:
                self.events.append(message)

    def run(self, script: str):
        return self.call("Runtime.evaluate", expression=script, returnByValue=True, awaitPromise=True).get("result", {}).get("value")

    def until(self, script: str, seconds: float = 20) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if self.run(script):
                return True
            time.sleep(0.1)
        return False

    def quiet(self, seconds: float = 0.15, limit: float = 6) -> None:
        """Wait until every request has its answer."""
        end = time.time() + limit
        while time.time() < end:
            time.sleep(seconds)
            self.run("1")
            asked = {e["params"]["requestId"] for e in self.events if e["method"] == "Network.requestWillBeSent"}
            done = {e["params"]["requestId"] for e in self.events if e["method"] in ("Network.loadingFinished", "Network.loadingFailed")}
            if asked <= done:
                return

    def faults(self) -> list:
        """Script errors and server faults since the last look."""
        found = []
        for event in self.events:
            info = event["params"]
            if event["method"] == "Runtime.exceptionThrown":
                detail = info["exceptionDetails"]
                text = (detail.get("exception") or {}).get("description") or detail.get("text", "")
                found.append(f"script error: {text.splitlines()[0][:160]} (line {detail.get('lineNumber', 0) + 1})")
            elif event["method"] == "Network.responseReceived" and info["response"]["status"] >= 500:
                found.append(f"the engine failed: {info['response']['status']} {info['response']['url'][-50:]}")
        return found

    def close(self) -> None:
        self.process.terminate()
        self.process.wait(10)
        self.wire.close()
        shutil.rmtree(self.folder, ignore_errors=True)


@unittest.skipIf(CHROME is None and not os.environ.get("GITHUB_ACTIONS"), "NOT CHECKED: no browser on this machine")
class UclrcdeDoorTests(unittest.TestCase):
    """One browser and one made-up case for the whole class."""

    @classmethod
    def setUpClass(cls) -> None:
        if CHROME is None:
            raise AssertionError("no browser on this machine, so nobody has opened the app")
        import uclrcde_ui as ui
        cls.folder = tempfile.mkdtemp(prefix="door-case-")
        os.chmod(cls.folder, 0o700)
        cls.before = os.getcwd()
        os.chdir(cls.folder)  # some buttons write files where the app was started
        ready = threading.Event()
        threading.Thread(target=ui.run_legal_server, daemon=True, args=(
            {"db_path": f"{cls.folder}/uclrcde.sqlite3", "ui_dir": str(UI)}, "127.0.0.1", 0, ready)).start()
        assert ready.wait(30), "the app did not start"
        ready.server.handle_error = lambda *_: None  # the page often leaves before an answer arrives
        cls.server, cls.address = ready.server, f"http://127.0.0.1:{ready.server_port}/"
        cls.browser = Browser()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.server.shutdown()
        os.chdir(cls.before)
        shutil.rmtree(cls.folder, ignore_errors=True)

    def open(self, section: str = "") -> None:
        page = self.browser
        page.events.clear()
        page.call("Page.navigate", url=self.address)
        page.until("document.readyState === 'complete' && location.href.startsWith('http')")
        page.quiet()
        if section:
            page.run(f"[...document.querySelectorAll('nav button')].find(b => b.textContent.trim() === '{section}').click()")
            page.quiet(0.05)

    def test_1_the_page_opens_with_no_script_error(self) -> None:
        self.open()
        self.assertEqual(self.browser.faults(), [])

    def test_2_a_person_can_start_a_case(self) -> None:
        self.open()
        self.browser.run("document.getElementById('newcase-title').value = 'Sample v Sample'; document.getElementById('newcase-go').click()")
        self.assertTrue(self.browser.until("document.getElementById('matter')?.value"), "the case never showed up in the list")

    @unittest.skipIf(IN_COPY, "the main run presses every button; the clean copy only has to open")
    def test_3_every_button_answers(self) -> None:
        """No script error, no server fault, and never silence."""
        page, bad, pressed, seen = self.browser, [], 0, set()
        self.open()
        if not page.run("document.getElementById('matter').value"):
            self.test_2_a_person_can_start_a_case()
        for section in SECTIONS:
            self.open(section)
            for number in range(page.run(f"{BUTTONS}.length") or 0):
                self.open(section)
                page.run(FILL)
                page.quiet(0.05)
                name = page.run(f"(() => {{ const b = {BUTTONS}[{number}]; return b && !b.matches(':disabled') ? b.textContent.trim().slice(0, 60) + '|' + b.id : '' }})()")
                if not name or name in seen:
                    continue
                seen.add(name)
                page.events.clear()
                page.run("window.moved = 0; new MutationObserver(list => window.moved += list.length)"
                         ".observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true})")
                page.run(f"{BUTTONS}[{number}].click()")
                page.quiet()
                pressed += 1
                faults = page.faults()
                # "gone" means the page opened itself again, which is an answer too
                if not faults and page.run("typeof window.moved === 'undefined' ? 'gone' : window.moved") == 0:
                    faults = ["nothing happened, and nothing was said"]
                bad += [f"{section} > {name.split('|')[0]}: {fault}" for fault in faults]
        self.assertGreater(pressed, 60, "the buttons were not found")
        self.assertEqual(bad, [], f"\n{pressed} buttons pressed, {len(bad)} faults:\n" + "\n".join(bad))

    @unittest.skipIf(IN_COPY, "the main run presses every button; the clean copy only has to open")
    def test_4_nothing_is_wider_than_a_small_phone(self) -> None:
        for section in SECTIONS:
            self.open(section)
            self.assertLessEqual(self.browser.run("document.documentElement.scrollWidth - innerWidth"), 0, section)


if __name__ == "__main__":
    unittest.main()
