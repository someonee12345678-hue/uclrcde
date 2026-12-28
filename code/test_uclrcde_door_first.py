"""The door test for the first screen (apccs #627): one thing at a
time, in a real browser at phone width.

Open the page at 360 px: the first screen is at most 1,500 px tall,
with and without a case. A made-up first-timer who was served
yesterday reaches the reply date in at most eight taps. Three quick
presses on "Start a practice case" make one case. Typed words
survive the page closing, sealed behind the passphrase, and the
draft goes away once the words are sent. An answer that arrives as
a web page, or cut in half, becomes plain words on the screen, and
the typed words are still there. No new screen shows a code, the
word "None" or the word "JSON".

Same harness as test_uclrcde_door_web.py, imported from it. Skips
when no Chrome is on PATH (except on GitHub, where a missing
browser is a failure).
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_uclrcde_door_web as door

Browser = door.Browser
serve = door.serve
unlock = door.unlock
PASS = door.PASS
WEB = door.WEB
CHROME = door.CHROME
ON_GITHUB = door.ON_GITHUB
IN_COPY = door.IN_COPY

BAD_WORDS = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b|\bNone\b|\bJSON\b")


def bad_words(browser) -> list:
    text = browser.js("document.body.innerText || ''")
    return sorted(set(BAD_WORDS.findall(text or "")))


def click_ready(browser, expr: str) -> None:
    """Wait until the button a JS expression returns is enabled, then click it."""
    browser.wait_js(f"(() => {{ const b = {expr}; return !!b && !b.disabled; }})()",
                    timeout=60, what="a button to be ready")
    browser.js(f"({expr}).click(); true")


@unittest.skipUnless(WEB.is_dir(), door.NEEDS_WEB)
@unittest.skipUnless(CHROME or ON_GITHUB, "no Chrome on PATH")
class DoorFirstScreenTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        if not CHROME:
            raise AssertionError("no Chrome on PATH on GitHub — the CI must install one")
        cls.server, cls.base = serve(WEB)
        cls.browser = Browser()
        cls.browser.cmd("Emulation.setDeviceMetricsOverride",
                        width=360, height=740, deviceScaleFactor=1, mobile=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.server.shutdown()

    def open_fresh(self) -> None:
        b = self.browser
        b.cmd("Page.navigate", url=self.base)
        b.wait_js("!!document.getElementById('lock')", timeout=30, what="the page to load")
        time.sleep(1)

    def test_1_first_screen_height_and_doors(self) -> None:
        print("Canary check: T = W -> compass")
        b = self.browser
        self.open_fresh()
        height = b.js("document.documentElement.scrollHeight")
        self.assertLessEqual(height, 1500, f"first screen before unlock is {height}px tall")
        if IN_COPY:
            self.skipTest(door.COPY_SKIP)
        unlock(b)
        b.wait_js("!!document.getElementById('home') && !document.getElementById('home').hidden",
                  timeout=60, what="the home screen after unlock")
        height = b.js("document.documentElement.scrollHeight")
        self.assertLessEqual(height, 1500, f"first screen with no case is {height}px tall")
        for door_id in ("door-papers", "door-start", "door-look", "door-practice"):
            self.assertTrue(b.js(f"!!document.getElementById('{door_id}')"), door_id)
        self.assertEqual(bad_words(b), [])

    def test_2_library_and_more_screens_plain(self) -> None:
        b = self.browser
        click_ready(b, "document.getElementById('door-look')")
        b.wait_js("!!document.getElementById('library-body') && document.getElementById('library-body').children.length > 20",
                  timeout=60, what="the library to fill")
        count = b.js("document.getElementById('library-body').querySelectorAll('div').length")
        self.assertGreaterEqual(count, 101)
        self.assertEqual(bad_words(b), [])
        click_ready(b, "document.querySelector('#screen-library .back-home')")
        click_ready(b, "document.getElementById('door-more')")
        b.wait_js("document.getElementById('more-body').querySelectorAll('p').length > 100",
                  timeout=60, what="the everything-else list to fill")
        self.assertEqual(bad_words(b), [])
        click_ready(b, "document.querySelector('#screen-more .back-home')")

    def test_3_first_timer_eight_taps_to_the_reply_date(self) -> None:
        b = self.browser
        b.js("window.__taps = 0; document.addEventListener('click', e => { const t = e.target.closest && e.target.closest('button'); if (t && !t.disabled) window.__taps++; }, true); true")
        click_ready(b, "document.getElementById('safe-yes')")
        click_ready(b, "document.getElementById('door-papers')")
        b.wait_js("!!document.querySelector('#intake-body button')", timeout=30, what="the first question")
        click_ready(b, "document.querySelectorAll('#intake-body button')[0]")
        b.wait_js("document.getElementById('intake-body').innerText.includes('handed')",
                  timeout=30, what="the papers question")
        click_ready(b, "document.querySelectorAll('#intake-body button')[0]")
        yesterday = date.today() - timedelta(days=1)
        # The browser keeps Vancouver time; the page's own today there:
        page_today = b.js("new Date().toLocaleDateString('en-CA')")
        served = (date.fromisoformat(page_today) - timedelta(days=1)).isoformat()
        expected = (date.fromisoformat(served) + timedelta(days=30)).isoformat()
        b.wait_js("!!document.getElementById('intake-served-on')", timeout=30, what="the served date question")
        b.js(f"document.getElementById('intake-served-on').value = {json.dumps(served)}; true")
        click_ready(b, "document.querySelector('#intake-body button')")
        b.wait_js("!!document.getElementById('intake-about')", timeout=30, what="the about question")
        b.js("document.getElementById('intake-about').value = 'the children and where they live'; document.getElementById('intake-registry').value = 'Burnaby'; true")
        click_ready(b, "document.querySelector('#intake-body button')")
        b.wait_js("document.getElementById('intake-body').innerText.includes('given you a date')",
                  timeout=30, what="the court date question")
        click_ready(b, "document.querySelectorAll('#intake-body button')[1]")
        b.wait_js("!!document.getElementById('stop-body') && document.getElementById('stop-body').innerText.includes('Your reply date:')",
                  timeout=90, what="the stop screen with the reply date")
        shown = b.js("document.getElementById('stop-body').innerText")
        self.assertIn(expected, shown)
        taps = b.js("window.__taps")
        self.assertLessEqual(taps, 8, f"the first-timer took {taps} taps")
        self.assertEqual(bad_words(b), [])
        click_ready(b, "document.querySelector('#screen-stop .back-home')")
        b.wait_js("!!document.getElementById('home-case') && !document.getElementById('home-case').hidden",
                  timeout=60, what="the home screen with a case")
        height = b.js("document.documentElement.scrollHeight")
        self.assertLessEqual(height, 1500, f"first screen with a case is {height}px tall")
        home_text = b.js("document.getElementById('home-case').innerText")
        self.assertIn("Your next step:", home_text)
        self.assertIn(expected, home_text)

    def test_4_three_presses_one_case(self) -> None:
        b = self.browser
        before = b.js("fetch('/api/legal/app/cases').then(r => r.json()).then(j => [...j.types.flatMap(t => t.cases), ...j.untyped].length)", await_promise=True)
        click_ready(b, "document.querySelector('[data-v=\"ask\"]')")
        b.wait_js("!!document.getElementById('collect-list')", timeout=30, what="the Collect list")
        # The practice case form lives in the drive block (the page's
        # own nesting puts it there): open that block from the list,
        # the way a person does.
        click_ready(b, "[...document.querySelectorAll('#collect-list button')]"
                       ".find(x => x.textContent.includes('One drive'))")
        b.wait_js("!document.getElementById('drivebox').hidden",
                  timeout=30, what="the drive block to open")
        b.wait_js("!document.getElementById('newcase-go').disabled",
                  timeout=60, what="the start button to be ready")
        b.js("document.getElementById('newcase-title').value = 'A made-up practice case'; true")
        b.js("const g = document.getElementById('newcase-go'); g.click(); g.click(); g.click(); true")
        # The start button reloads the page when a case is made (the
        # app's own behaviour). Wait for the lock to come back, open
        # the case again, and count: three presses, one new case.
        b.wait_js("!!document.getElementById('lock') && !document.getElementById('lock').hidden",
                  timeout=150, what="the page to come back after starting the case")
        unlock(b)
        after = b.js("fetch('/api/legal/app/cases').then(r => r.json()).then(j => [...j.types.flatMap(t => t.cases), ...j.untyped].length)", await_promise=True)
        self.assertEqual(after, before + 1)

    def test_5_typed_words_stay_then_the_draft_goes(self) -> None:
        b = self.browser
        words = "when do I have to file a reply"
        b.js(f"const q = document.getElementById('home-q'); q.value = {json.dumps(words)}; q.dispatchEvent(new Event('input', {{bubbles: true}})); true")
        time.sleep(2)
        b.cmd("Page.reload")
        unlock(b)
        b.wait_js(f"document.getElementById('home-q').value === {json.dumps(words)}",
                  timeout=60, what="the typed words to come back after reopening")
        click_ready(b, "document.getElementById('home-ask-go')")
        b.wait_js("document.getElementById('home-answers').children.length > 0",
                  timeout=90, what="the answer to arrive")
        time.sleep(2)
        b.cmd("Page.reload")
        unlock(b)
        time.sleep(3)
        left = b.js("document.getElementById('home-q').value")
        self.assertEqual(left, "", "the draft should be gone once the words were sent")

    def test_6_bad_answers_become_plain_words(self) -> None:
        b = self.browser
        words = "a question that meets a broken answer"
        b.js(f"const q = document.getElementById('home-q'); q.value = {json.dumps(words)}; true")
        # The translator itself, on the very words the issue names.
        checks = {
            "PE_UNKNOWN_MAP: no procedure map '' is recorded":
                "There is no map for this case yet.",
            "unknown prove sheet: None":
                "That sheet isn't there yet.",
            "Unexpected token '<', \"<html>\" is not valid JSON":
                "That didn't arrive. Try again.",
            "The quota has been exceeded.":
                "There's no room left on this phone.",
        }
        for raw, plain in checks.items():
            out = b.js(f"window.__plainReason({json.dumps(raw)})")
            self.assertIn(plain, out, raw)
            self.assertNotIn("PE_", out)
            self.assertNotIn("None", out)
        # A broken answer through the fetch pattern the screens use:
        # cross-origin, so the bridge passes it to the real server,
        # which answers the POST with an HTML error page — a web page
        # instead of data. (In this edition the worker always speaks
        # in data; the page's guard is the fetch wrapper, and this is
        # the seam where a page-shaped answer can still arrive.)
        port = self.server.server_address[1]
        out = b.js(
            f"fetch('http://localhost:{port}/api/legal/app/workspace', "
            "{method: 'POST', mode: 'no-cors', headers: {'Content-Type': 'text/plain'}, body: '{}'})"
            ".then(r => r.json()).then(j => j.reason || 'NO REASON')"
            ".catch(e => 'THREW: ' + e.message)", await_promise=True)
        self.assertEqual(out, "That didn't arrive. Try again.")
        # Half an answer, through the translator the wrapper uses:
        half = b.js("window.__plainReason('Unexpected token: expected \",\" in object literal')")
        self.assertEqual(half, "That didn't arrive. Try again.")
        kept = b.js("document.getElementById('home-q').value")
        self.assertEqual(kept, words)


if __name__ == "__main__":
    unittest.main()
