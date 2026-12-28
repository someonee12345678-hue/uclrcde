"""apccs #628 (bundle B32, job 5): what people get is a release, not
whatever merged last.

The release machinery (code/uclrcde_release.py), the kept case files
(releases/cases/), the one switched-off Pages address (releases/<n>/),
and the three DRAFT texts (docs/LICENCE_DRAFT.md, docs/TERMS_DRAFT.md,
docs/PRIVACY_DRAFT.md) are tested here:

- a harmless change merged after a release leaves the released page
  exactly as it was;
- the oldest kept case file opens in the newest version (the page's own
  casefile.js, under Node, the repo's pattern) and everything in it
  matches; a case that cannot be opened is refused and left as it was;
- the way back names the release before, intact;
- the page shows its release number;
- every draft reads at Flesch-Kincaid grade 7 or lower (a standard
  library counter in this file).

The SR-4 clean copy ships code/ and ui/ only — web/, releases/ and
docs/ are not part of that copy — so the tests that need them skip
there with a plain reason, exactly as test_uclrcde_web.py does, and run
in the full repository (and on GitHub, where the suite runs in the
full repository too).

Run from the code/ folder:  python3 test_uclrcde_release.py
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_release as release

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
RELEASES = ROOT / "releases"
DOCS = ROOT / "docs"
NODE = shutil.which("node")
PASSPHRASE = "made-up passphrase"

WEB_PRESENT = (WEB / "index.html").is_file()
NEEDS_WEB = unittest.skipUnless(
    WEB_PRESENT, "the web/ folder is not part of this copy (the clean "
                 "copy ships code/ and ui/ only); release tests that "
                 "need the page run in the full repository")
RELEASES_PRESENT = (RELEASES / "index.json").is_file()
NEEDS_RELEASES = unittest.skipUnless(
    RELEASES_PRESENT, "the releases/ folder is not part of this copy; "
                      "release tests run in the full repository")
DRAFTS_PRESENT = (DOCS / "LICENCE_DRAFT.md").is_file()
NEEDS_DRAFTS = unittest.skipUnless(
    DRAFTS_PRESENT, "the docs/ drafts are not part of this copy; the "
                    "draft tests run in the full repository")


def _copy_web(target: Path) -> Path:
    shutil.copytree(WEB, target,
                    ignore=shutil.ignore_patterns("__pycache__"))
    return target


def _syllables(word: str) -> int:
    word = word.lower().strip(".,;:!?()\"'")
    if not word:
        return 0
    if len(word) <= 3:
        return 1
    count = 0
    prev = False
    for ch in word:
        isv = ch in "aeiouy"
        if isv and not prev:
            count += 1
        prev = isv
    if word.endswith("e") and count > 1:
        count -= 1
    if word.endswith("le") and len(word) > 2 and word[-3] not in "aeiouy":
        count += 1
    return max(1, count)


def _fk_grade(text: str) -> float:
    sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
    words = re.findall(r"[A-Za-z']+", text)
    syll = sum(_syllables(w) for w in words)
    return (0.39 * (len(words) / max(1, len(sentences)))
            + 11.8 * (syll / max(1, len(words))) - 15.59)


class UclrcdeBatch32Tests(unittest.TestCase):
    """apccs #628: releases, kept cases, the way back, the drafts."""

    @classmethod
    def setUpClass(cls):
        print("Canary check: T = W -> compass")

    @NEEDS_WEB
    def test_628_released_page_does_not_change_when_code_merges(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="b32-rel-"))
        web = _copy_web(root / "web")
        releases = root / "releases"
        entry = release.make_release(web, releases, 1, "2026-12-28",
                                     ["First release."])
        snapshot = releases / "1"
        before = {p.relative_to(snapshot).as_posix(): p.read_bytes()
                  for p in sorted(snapshot.rglob("*")) if p.is_file()}
        # A harmless change lands and the page is rebuilt afterwards.
        (web / "front.js").write_text(
            (web / "front.js").read_text(encoding="utf-8")
            + "\n// a harmless comment\n", encoding="utf-8")
        (web / "version.json").write_text(
            json.dumps({"built": "2026-12-29"}), encoding="utf-8")
        release.make_release(web, releases, 2, "2026-12-29",
                             ["A harmless change."])
        after = {p.relative_to(snapshot).as_posix(): p.read_bytes()
                 for p in sorted(snapshot.rglob("*")) if p.is_file()}
        self.assertEqual(before, after)
        self.assertTrue(release.release_intact(releases, 1))
        self.assertEqual(entry["number"], 1)

    @NEEDS_WEB
    def test_628_the_page_shows_its_release_number(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="b32-num-"))
        web = _copy_web(root / "web")
        releases = root / "releases"
        release.make_release(web, releases, 1, "2026-12-28",
                             ["First release."])
        version = json.loads(
            (releases / "1" / "version.json").read_text(encoding="utf-8"))
        self.assertEqual(version["release"], 1)
        shown = json.loads(
            (releases / "1" / "release.json").read_text(encoding="utf-8"))
        self.assertEqual(shown["changes"], ["First release."])
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("v.release", app)
        self.assertIn('id="version"',
                      (releases / "1" / "index.html").read_text(encoding="utf-8"))

    @NEEDS_WEB
    def test_628_way_back_to_the_release_before(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="b32-back-"))
        web = _copy_web(root / "web")
        releases = root / "releases"
        release.make_release(web, releases, 1, "2026-12-28",
                             ["First release."])
        self.assertIsNone(release.previous_release(releases, 1))
        release.make_release(web, releases, 2, "2026-12-29",
                             ["Second release."])
        back = release.previous_release(releases, 2)
        self.assertIsNotNone(back)
        self.assertEqual(back["number"], 1)
        self.assertTrue(release.release_intact(releases, back["number"]))

    @NEEDS_WEB
    @NEEDS_RELEASES
    def test_628_pages_address_ready_but_switched_off(self) -> None:
        # The release's page folder is releases/<number>/ in this repo;
        # the index exists and no release has been made by this job —
        # making one is the Owner's tap, and Pages is the Owner's switch.
        index = release.load_index(RELEASES)
        self.assertEqual(index["releases"], [])
        # "Made-up cases only" stays on the first screen.
        front = (WEB / "front.js").read_text(encoding="utf-8")
        self.assertIn("Please don’t use a real case paper yet", front)

    @NEEDS_WEB
    @NEEDS_RELEASES
    @unittest.skipUnless(NODE, "Node is not installed here; the kept-case "
                               "test runs where Node (with WebCrypto) is "
                               "available")
    def test_628_oldest_kept_case_opens_in_the_newest_version(self) -> None:
        kept = release.kept_cases(RELEASES)
        self.assertTrue(kept, "no kept case files in releases/cases/")
        oldest = kept[0]
        info = release.check_kept_case(oldest)
        self.assertEqual(info["format"], "uclrcde-case")
        expected = json.loads(
            (oldest.parent / (oldest.stem + "_expected.json"))
            .read_text(encoding="utf-8"))
        runner = Path(tempfile.mkdtemp(prefix="b32-case-")) / "run.js"
        runner.write_text(
            "const { openCase } = require("
            + json.dumps(str(WEB / "casefile.js")) + ");\n"
            "const fs = require('fs');\n"
            "(async () => {\n"
            "  const bytes = fs.readFileSync("
            + json.dumps(str(oldest)) + ");\n"
            "  const opened = await openCase(bytes, "
            + json.dumps(PASSPHRASE) + ");\n"
            "  process.stdout.write(new TextDecoder().decode(opened));\n"
            "})().catch(e => { console.error(e); process.exit(1); });\n",
            encoding="utf-8")
        result = subprocess.run([NODE, str(runner)], capture_output=True,
                                text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), expected)

    @NEEDS_WEB
    @NEEDS_RELEASES
    @unittest.skipUnless(NODE, "Node is not installed here; the kept-case "
                               "test runs where Node (with WebCrypto) is "
                               "available")
    def test_628_a_case_that_cannot_open_is_left_as_it_was(self) -> None:
        kept = release.kept_cases(RELEASES)
        self.assertTrue(kept)
        work = Path(tempfile.mkdtemp(prefix="b32-stuck-")) / "case_001.json"
        work.write_bytes(kept[0].read_bytes())
        before = work.read_bytes()
        runner = work.parent / "run.js"
        runner.write_text(
            "const { openCase } = require("
            + json.dumps(str(WEB / "casefile.js")) + ");\n"
            "const fs = require('fs');\n"
            "(async () => {\n"
            "  const bytes = fs.readFileSync(" + json.dumps(str(work)) + ");\n"
            "  await openCase(bytes, 'the wrong words');\n"
            "})().catch(e => { console.log('REFUSED: ' + e.message); "
            "process.exit(0); });\n",
            encoding="utf-8")
        result = subprocess.run([NODE, str(runner)], capture_output=True,
                                text=True, timeout=120)
        self.assertIn("REFUSED", result.stdout)
        self.assertIn("did not open", result.stdout)
        self.assertEqual(work.read_bytes(), before)

    @NEEDS_DRAFTS
    def test_628_drafts_read_at_grade_7_or_lower(self) -> None:
        for name in ("LICENCE_DRAFT.md", "TERMS_DRAFT.md", "PRIVACY_DRAFT.md"):
            text = (DOCS / name).read_text(encoding="utf-8")
            self.assertIn("DRAFT", text, name)
            self.assertLessEqual(_fk_grade(text), 7.0,
                                 f"{name} reads above grade 7")

    @NEEDS_DRAFTS
    def test_628_licence_draft_gives_both_choices(self) -> None:
        text = (DOCS / "LICENCE_DRAFT.md").read_text(encoding="utf-8")
        self.assertIn("MIT", text)
        self.assertIn("AGPL", text)
        self.assertIn("no warranty", text.lower())

    @NEEDS_WEB
    def test_628_bad_input_is_refused(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="b32-bad-"))
        web = _copy_web(root / "web")
        releases = root / "releases"
        with self.assertRaises(release.ReleaseError):
            release.make_release(web, releases, 1, "2026-12-28", [])
        with self.assertRaises(release.ReleaseError):
            release.make_release(web, releases, 2, "2026-12-28",
                                 ["Not the first release."])
        with self.assertRaises(release.ReleaseError):
            release.make_release(web, releases, 1, "28 Dec 2026",
                                 ["A date in the wrong shape."])
        with self.assertRaises(release.ReleaseError):
            release.make_release(web, releases, 1, "2026-12-28",
                                 ["A case that is not a case."],
                                 case_file=b"not a case file")
        with self.assertRaises(release.ReleaseError):
            release.case_envelope_info(b"plain words, not a case file")
        self.assertFalse((releases / "1").exists())


if __name__ == "__main__":
    unittest.main()
