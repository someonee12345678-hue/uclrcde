"""Tests for the on-device web edition (apccs #618, B27 job 1).

Run standalone from the code/ folder:  python3 test_uclrcde_web.py

What runs here: the generated lists are checked against the real
engine and library files; the first screen is checked for the
made-up-cases line and the version; every web file is checked for an
outside address (nothing leaves the device); the service worker's
list is checked against the folder; the engine's plain path (no
threads, no server, no other programs) is run at a small scale in
this Python; and the case-file sealing is run under Node, where the
browser's own WebCrypto exists too. The Pyodide runtime itself is
not in this folder (PYODIDE.md says why), so the in-browser run is
NOT CHECKED here — that is named in the pull request.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_core as core
import uclrcde_passages as passages

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
CODE = ROOT / "code"
NODE = shutil.which("node")


def _load(name: str):
    return json.loads((WEB / name).read_text(encoding="utf-8"))


# The SR-4 clean copy ships code/ and ui/ only — the web edition is
# not part of that copy, so these tests skip there with this message
# and run in the full repository.
WEB_PRESENT = (WEB / "index.html").is_file()
NEEDS_WEB = unittest.skipUnless(
    WEB_PRESENT, "the web/ folder is not part of this copy (the clean "
                 "copy ships code/ and ui/ only); web tests run in the "
                 "full repository")


@NEEDS_WEB
class WebFolderTests(unittest.TestCase):

    def test_618_the_folder_is_complete(self) -> None:
        for name in ("index.html", "app.js", "worker.js", "casefile.js",
                     "sw.js", "engine.json", "python.json", "words.txt",
                     "version.json", "pyodide-fingerprints.json",
                     "PYODIDE.md", "build_web.py"):
            self.assertTrue((WEB / name).is_file(), name)

    def test_618_first_screen_says_made_up_cases_and_shows_a_version(self) -> None:
        page = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn("Made-up cases only, for now.", page)
        self.assertIn('id="version"', page)
        self.assertIn('id="saved"', page)
        self.assertIn("Add to Home Screen", page)

    def test_618_nothing_leaves_the_device(self) -> None:
        """No outside address in the page's own runtime files: no
        fonts, no code from other sites, no counting, no error reports
        sent out. (The two data bundles, engine.json and python.json,
        hold source text the engine stores — including the addresses
        of the law's own pages, as data. They fetch nothing.)"""
        for name in ("index.html", "app.js", "worker.js", "casefile.js",
                     "sw.js", "PYODIDE.md"):
            text = (WEB / name).read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn("http://", text, name)
            self.assertNotIn("https://", text, name)

    def test_618_engine_json_is_the_engine(self) -> None:
        engine = dict(_load("engine.json"))
        files = {path.name: path.read_text(encoding="utf-8")
                 for path in sorted(CODE.glob("*.py"))}
        self.assertEqual(engine, files)
        version = _load("version.json")
        fingerprint = hashlib.sha256(json.dumps(
            [[name, hashlib.sha256(text.encode("utf-8")).hexdigest()]
             for name, text in sorted(files.items())]).encode("utf-8")).hexdigest()
        # build_web.py stamps the fingerprint in engine.json's own order
        # (sorted by file name, the same order used here).
        self.assertEqual(version["engine_fingerprint"], fingerprint)
        self.assertEqual(version["engine_files"], len(files))

    def test_618_python_json_is_real_library_text(self) -> None:
        """python.json is a build artifact of the Python that built it
        (version.json says which). On that same Python, every entry
        must name a real library file and hold its exact text. On a
        different Python (CI runs 3.11, the build here was 3.12) the
        library's wording differs, so only the stable core — the
        count and the files every supported Python has — is checked,
        and the difference is named, not hidden."""
        import sysconfig

        library = dict(_load("python.json"))
        self.assertGreater(len(library), 150)
        for needed in ("sqlite3/__init__.py", "json/__init__.py",
                       "hashlib.py", "unittest/__init__.py"):
            self.assertIn(needed, library)
        built_with = _load("version.json").get("python")
        running = f"{sys.version_info.major}.{sys.version_info.minor}"
        if built_with != running:
            return  # different Python: core checks above are what hold
        stdlib = Path(sysconfig.get_paths()["stdlib"])
        for name, text in library.items():
            source = stdlib / name
            self.assertTrue(source.is_file(), name)
            self.assertEqual(source.read_text(encoding="utf-8"), text, name)

    def test_618_service_worker_lists_the_folder(self) -> None:
        sw = (WEB / "sw.js").read_text(encoding="utf-8")
        listed = set(json.loads(re.search(r"const FILES = (\[.*?\]);", sw, re.S).group(1)))
        sys.path.insert(0, str(WEB))
        import build_web

        expected = {name for name in
                    list(build_web.STAMP_FILES) + list(build_web.PYODIDE_FILES)
                    if (WEB / name).is_file()}
        self.assertEqual(listed, expected)
        self.assertIn("engine.json", listed)
        self.assertIn("index.html", listed)

    def test_618_fingerprints_file_is_a_map(self) -> None:
        prints = _load("pyodide-fingerprints.json")
        self.assertIsInstance(prints, dict)
        worker = (WEB / "worker.js").read_text(encoding="utf-8")
        self.assertIn("did not match its fingerprint", worker)
        self.assertIn("314.0.8", (WEB / "PYODIDE.md").read_text(encoding="utf-8"))


@NEEDS_WEB
class EnginePlainPathTests(unittest.TestCase):
    """The worker's own flow at a small scale, in this Python: the
    engine takes papers in and searches them with no threads, no web
    server and no other programs — the plain path a page has."""

    def test_618_engine_runs_without_threads_or_a_server(self) -> None:
        words = (WEB / "words.txt").read_text(encoding="utf-8").split(" ")
        self.assertGreater(len(words), 100)
        with tempfile.TemporaryDirectory() as temp:
            db = str(Path(temp) / "case.sqlite3")
            core.init_uclrcde_db_and_register_matter(
                db, "T", "Test", "BC", "PROVINCIAL COURT", "RESPONDENT")
            rng = random.Random(7)

            def page(d, p):
                s = rng.randrange(len(words) - 40)
                return (f"Page {p}. " + " ".join(words[s:s + 34]) +
                        f". On {rng.randint(1, 28)} March 2025 "
                        f"Alex Rivermoor paid ${rng.randint(100, 9999)} for item {d}-{p}.")

            papers = [(f"PAPER-{d:03d}", "\n\n".join(page(d, p) for p in range(1, 4)))
                      for d in range(30)]
            for name, text in papers:
                core.ingest_and_lock_legal_source_document(db, "T", name, name, text, "EVIDENCE")
                passages.index_document(db, "T", name)
            every = re.findall(r"paid \$(\d+) for item (\d+)-(\d+)",
                               " ".join(t for _, t in papers))
            amounts = [a for a, _, _ in every]
            once = [e for e in every if amounts.count(e[0]) == 1]
            self.assertTrue(once)
            amount, d, p = once[0]
            found = passages.search_passages(db, "T", f"paid ${amount}", limit=3)
            self.assertTrue(found["results"])
            self.assertEqual(found["results"][0]["doc_id"], f"PAPER-{int(d):03d}")


@NEEDS_WEB
@unittest.skipUnless(NODE, "Node is not installed here; the case-file test "
                           "runs where Node (with WebCrypto) is available")
class CaseFileTests(unittest.TestCase):
    """The case file, sealed and opened by the page's own casefile.js
    under Node: the same WebCrypto the browser has."""

    def test_618_case_file_round_trip_and_wrong_words(self) -> None:
        runner = Path(tempfile.mkdtemp()) / "run.js"
        runner.write_text(
            "const { sealCase, openCase } = require("
            + json.dumps(str(WEB / "casefile.js")) + ");\n"
            "(async () => {\n"
            "  const plain = new TextEncoder().encode('Jane Roe paid $1234 for a made-up paper.');\n"
            "  const sealed = await sealCase(plain, 'made-up passphrase');\n"
            "  const text = new TextDecoder().decode(sealed);\n"
            "  if (text.includes('Jane Roe') || text.includes('paid $')) throw new Error('readable words in the file');\n"
            "  const back = await openCase(sealed, 'made-up passphrase');\n"
            "  if (new TextDecoder().decode(back) !== 'Jane Roe paid $1234 for a made-up paper.') throw new Error('round trip mismatch');\n"
            "  let refused = false;\n"
            "  try { await openCase(sealed, 'wrong passphrase'); } catch (e) { refused = /did not open/.test(e.message); }\n"
            "  if (!refused) throw new Error('wrong passphrase opened the file');\n"
            "  console.log('CASEFILE-OK');\n"
            "})().catch(e => { console.error(e); process.exit(1); });\n",
            encoding="utf-8")
        result = subprocess.run([NODE, str(runner)], capture_output=True,
                                text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("CASEFILE-OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
