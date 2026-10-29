"""Setup checks for the UCLRCDE repository (owner-approved setup, 2026-10-29).

These tests guard the project's own rules on every run:
- UCLRCDE stays a separate project: no code here imports APCCS modules
  (Constitution Amendment 1; AGENTS.md rule 6).
- Every test file ends with its `if __name__ == "__main__":` block, so new
  test classes always have a safe place to go (AGENTS.md rules 4 and 7).
- No database file is ever kept in the repository, because a real user's
  case notes could be inside one (AGENTS.md rule 11).
- The SQLite that ships with this Python has full-text search (FTS5), which
  the source-document locker (instruction 145) needs.

Standard library only. Run from the code/ folder: python3 test_uclrcde_setup.py
"""

from __future__ import annotations

import ast
import sqlite3
import tempfile
import unittest
from pathlib import Path

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent
DATABASE_SUFFIXES = {".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3"}


def find_apccs_imports(source: str) -> list[str]:
    """Return every imported module name in `source` that belongs to APCCS."""
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module]
        else:
            continue
        found += [name for name in names if name.split(".")[0].lower().startswith("apccs")]
    return found


def ends_with_main_block(source: str) -> bool:
    """True when the last top-level statement is `if __name__ == "__main__":`."""
    body = ast.parse(source).body
    if not body or not isinstance(body[-1], ast.If):
        return False
    test = body[-1].test
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def find_database_files(folder: Path) -> list[str]:
    """Return database files under `folder`, skipping Git's own folder."""
    hits = []
    for path in folder.rglob("*"):
        if ".git" in path.relative_to(folder).parts:
            continue
        if path.is_file() and any(path.name.endswith(suffix) for suffix in DATABASE_SUFFIXES):
            hits.append(str(path.relative_to(folder)))
    return sorted(hits)


class UclrcdeSetupTests(unittest.TestCase):
    def test_setup_01_import_finder_spots_apccs_and_ignores_others(self):
        bad = "import os\nimport apccs_core\nfrom apccs_q1_part2 import helper\nimport APCCS_tools.sub\n"
        self.assertEqual(find_apccs_imports(bad), ["apccs_core", "apccs_q1_part2", "APCCS_tools.sub"])
        clean = "import os, sqlite3\nfrom pathlib import Path\nfrom . import local_helper\n"
        self.assertEqual(find_apccs_imports(clean), [])
        with self.assertRaises(SyntaxError):
            find_apccs_imports("def broken(:\n")

    def test_setup_02_no_code_file_imports_apccs(self):
        offenders = {}
        for path in sorted(CODE.glob("*.py")):
            hits = find_apccs_imports(path.read_text(encoding="utf-8"))
            if hits:
                offenders[path.name] = hits
        self.assertEqual(offenders, {}, "UCLRCDE is a separate project and must not import APCCS code")

    def test_setup_03_main_block_check_accepts_only_a_real_main_block(self):
        self.assertTrue(ends_with_main_block('import unittest\n\nif __name__ == "__main__":\n    unittest.main()\n'))
        self.assertFalse(ends_with_main_block('if __name__ == "__main__":\n    pass\n\nclass Late:\n    pass\n'))
        self.assertFalse(ends_with_main_block('if __name__ == "other":\n    pass\n'))
        self.assertFalse(ends_with_main_block(""))

    def test_setup_04_every_test_file_ends_with_its_main_block(self):
        test_files = sorted(CODE.glob("test_*.py"))
        self.assertIn(Path(__file__).resolve(), [p.resolve() for p in test_files])
        missing = [p.name for p in test_files if not ends_with_main_block(p.read_text(encoding="utf-8"))]
        self.assertEqual(missing, [])

    def test_setup_05_database_finder_spots_databases_but_skips_git(self):
        with tempfile.TemporaryDirectory(prefix="uclrcde_setup_") as scratch:
            folder = Path(scratch)
            (folder / "state").mkdir()
            (folder / "state" / "synthetic_case.db").write_bytes(b"made-up")
            (folder / "notes.sqlite3").write_bytes(b"made-up")
            (folder / "ok.txt").write_text("fine", encoding="utf-8")
            (folder / ".git").mkdir()
            (folder / ".git" / "ignored.db").write_bytes(b"git internals")
            self.assertEqual(find_database_files(folder), ["notes.sqlite3", "state/synthetic_case.db"])

    def test_setup_06_repository_holds_no_database_files(self):
        self.assertEqual(find_database_files(ROOT), [])

    def test_setup_07_sqlite_has_full_text_search(self):
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
            conn.execute("INSERT INTO probe(body) VALUES (?)", ("Jane Roe filed a synthetic notice",))
            rows = conn.execute("SELECT body FROM probe WHERE probe MATCH ?", ("synthetic",)).fetchall()
            self.assertEqual(rows, [("Jane Roe filed a synthetic notice",)])
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("SELECT body FROM probe WHERE probe MATCH ?", ('"unclosed',)).fetchall()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
