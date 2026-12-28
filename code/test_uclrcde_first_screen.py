"""Tests for the first screen's engine ops (B32 job 4, apccs #627).

Run standalone from the code/ folder:  python3 test_uclrcde_first_screen.py

The inventory test scans the dispatch source the same way a person
would: every op the workspace chain names must be in the ops_list
table, and every op the table says has a way in through a screen
must really be named in a screen's script.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_law as law
import uclrcde_ui as ui

ROOT = Path(__file__).resolve().parent.parent


def _engine_ops() -> set:
    src = (ROOT / "code" / "uclrcde_ui.py").read_text(encoding="utf-8")
    ops = set(re.findall(r'op == "([a-z_0-9]+)"', src))
    for group in re.findall(r"op (?:not )?in \(([^)]*)\)", src):
        ops.update(re.findall(r'"([a-z_0-9]+)"', group))
    vault = re.search(r"_VAULT_OPS = \(([^)]*)\)", src)
    if vault:
        ops.update(re.findall(r'"([a-z_0-9]+)"', vault.group(1)))
    ops.discard("op")
    return ops


def _ui_called_ops() -> set:
    text = ""
    for folder, pattern in (("ui", "*.js"), ("ui", "*.html"), ("web", "app.js")):
        for path in sorted((ROOT / folder).glob(pattern)):
            text += path.read_text(encoding="utf-8")
    return {op for op in _engine_ops()
            if f'"{op}"' in text or f"'{op}'" in text}


def _web_page_present() -> bool:
    """The SR-4 clean copy holds code/ and ui/ but no web/: there,
    the home screen's calls cannot be checked, only the app's."""
    return (ROOT / "web" / "app.js").is_file()


class UclrcdeBatch32FirstScreenTests(unittest.TestCase):

    def setUp(self) -> None:
        self.db = os.path.join(tempfile.mkdtemp(prefix="first-screen-"), "case.db")
        self.config = {"db_path": self.db}

    def test_627_ops_list_covers_every_dispatched_op(self) -> None:
        print("Canary check: T = W -> compass")
        result = ui._workspace(self.config, {"op": "ops_list"})
        table = {entry["name"]: entry for entry in result["ops"]}
        self.assertEqual(result["total"], len(table))
        missing = _engine_ops() - set(table)
        self.assertEqual(missing, set(), f"ops with no inventory entry: {sorted(missing)}")

    def test_627_every_op_has_a_way_in_or_a_reason(self) -> None:
        result = ui._workspace(self.config, {"op": "ops_list"})
        called = _ui_called_ops()
        for entry in result["ops"]:
            if entry["way_in"] is None:
                self.assertTrue(entry["reason"].strip(), entry["name"])
                self.assertNotIn(entry["name"], called,
                                 f"{entry['name']} is called by a screen but listed as having no way in")
            else:
                self.assertTrue(entry["where"].strip(), entry["name"])
                if entry["way_in"] == "app" or (entry["way_in"] == "home" and _web_page_present()):
                    self.assertIn(entry["name"], called,
                                  f"{entry['name']} claims a screen way in but no screen names it")

    def test_627_library_list_is_the_whole_library(self) -> None:
        result = ui._workspace(self.config, {"op": "library_list"})
        self.assertEqual(result["total"], 101)
        self.assertEqual(len(result["entries"]), 101)
        for entry in result["entries"]:
            self.assertTrue(entry["name"], entry["id"])
            self.assertTrue(entry["kind"], entry["id"])

    def test_627_home_state_empty_then_with_a_case(self) -> None:
        empty = ui._workspace(self.config, {"op": "home_state"})
        self.assertEqual(empty["cases"], [])
        self.assertIsNone(empty["next_stop"])
        law.start_family_case(self.db, "MATTER-SYNTH-0001", "A made-up family case")
        state = ui._workspace(self.config, {"op": "home_state", "case_id": "MATTER-SYNTH-0001"})
        ids = [case["case_id"] for case in state["cases"]]
        self.assertIn("MATTER-SYNTH-0001", ids)
        self.assertNotIn("UCLRCDE-LAW-LIBRARY", ids)
        self.assertEqual(len(state["stops"]), 12)
        self.assertIsNotNone(state["next_stop"])

    def test_627_unknown_op_still_refused_by_the_chain(self) -> None:
        with self.assertRaises((ValueError, KeyError, TypeError)):
            ui._workspace(self.config, {"op": "no_such_op_627", "case_id": "MATTER-SYNTH-0001"})


if __name__ == "__main__":
    unittest.main()
