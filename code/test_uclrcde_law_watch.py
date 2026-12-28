"""Tests for the law watcher (B32 job 3, apccs #626, point 6).

Run standalone from the code/ folder:  python3 test_uclrcde_law_watch.py

No network is opened: the fresh texts are made here from the
shipped ones, with one letter changed where the test says so.
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_law_texts as texts
import uclrcde_law_watch as watch


class UclrcdeBatch32LawWatchTests(unittest.TestCase):

    def test_626_watcher_quiet_when_nothing_changed(self) -> None:
        print("Canary check: T = W -> compass")
        report = watch.check_laws({"pcfr": texts.PCFR_TEXT, "fla": texts.FLA_TEXT})
        self.assertEqual(report["status"], "NO_CHANGE")
        self.assertFalse(report["issue_needed"])
        self.assertIsNone(report["issue_body"])

    def test_626_one_letter_changed_names_the_rule(self) -> None:
        """The issue's test: change one letter in the shipped law —
        the watcher names the rule and shows both versions."""
        fresh = texts.PCFR_TEXT.replace(
            "must be filed by a party within 30 days",
            "must be filed by a party within 31 days", 1)
        self.assertNotEqual(fresh, texts.PCFR_TEXT)
        report = watch.check_laws({"pcfr": fresh, "fla": texts.FLA_TEXT})
        self.assertEqual(report["status"], "CHANGED")
        self.assertTrue(report["issue_needed"])
        pcfr = report["reports"][0]
        self.assertEqual([item["num"] for item in pcfr["changed"]], ["28"])
        self.assertIn("within 30 days", pcfr["changed"][0]["shipped"])
        self.assertIn("within 31 days", pcfr["changed"][0]["fresh"])
        self.assertIn("Rule 28", report["issue_body"])
        self.assertIn("within 30 days", report["issue_body"])
        self.assertIn("within 31 days", report["issue_body"])

    def test_626_added_and_removed_rules_are_named(self) -> None:
        fresh = texts.FLA_TEXT.replace(
            "Section 233 (1) A party may appeal", "Section 233 (1) A party may not appeal", 1)
        report = watch.compare_law(texts.FLA_TEXT, fresh, "fla")
        self.assertEqual([item["num"] for item in report["changed"]], ["233"])
        shrunk = "\n\n".join(
            block for block in texts.FLA_TEXT.split("\n\n")
            if not block.startswith("Section 256 "))
        report = watch.compare_law(texts.FLA_TEXT, shrunk, "fla")
        self.assertEqual(report["removed"], ["256"])
        grown = texts.FLA_TEXT + "\nSection 999 A made-up new section for the test.\n"
        report = watch.compare_law(texts.FLA_TEXT, grown, "fla")
        self.assertEqual(report["added"], ["999"])

    def test_626_current_to_date_read_from_the_page(self) -> None:
        self.assertEqual(
            watch._current_to("<p>current to December 22, 2026.</p>"),
            "2026-12-22")
        self.assertEqual(watch._current_to("<p>no date here</p>"), "NOT CHECKED")

    def test_626_bad_law_name_is_an_error(self) -> None:
        with self.assertRaises(ValueError) as caught:
            watch.compare_law(texts.PCFR_TEXT, texts.PCFR_TEXT, "scc")
        self.assertTrue(str(caught.exception).startswith("LAW_FETCH_BAD_LAW"))


if __name__ == "__main__":
    unittest.main()
