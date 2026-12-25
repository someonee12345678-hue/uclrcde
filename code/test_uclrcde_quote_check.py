"""Synthetic offline tests for the quotation checker (apccs #538).

Made-up data only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_quote_check.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_quote_check as quote_check

MATTER = "MATTER-SYNTH-0001"
DOC_ID = "DOC-SYNTH-QUOTE-1"
DOC_TEXT = (
    "1. The applicant must file the made-up form in triplicate at the registry.\n"
    "2. The court may \u201cextend\u201d the time for filing\n"
    "where the delay was brief and no one is harmed.\n"
    "3. A filing fee of forty dollars is payable at the registry desk.\n"
)
PROSE_ID = "DOC-SYNTH-QUOTE-2"
PROSE_TEXT = (
    "This made-up notice has no numbered paragraphs at all. "
    "It is one block of prose from a scanned page, so no paragraph "
    "anchors can be taken from it."
)


class UclrcdeQuoteCheck538Tests(unittest.TestCase):
    """Tests for apccs #538 (check a quotation at its source)."""

    @classmethod
    def setUpClass(cls):
        """Print the canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: QUOTE = CHECK -> source")

    def setUp(self):
        """Make a temporary database with one locked made-up document.

        Inputs: none. Outputs: none. Errors: none.
        """
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_quote_")
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, DOC_ID, "Made-up practice notice", DOC_TEXT, "MADE_UP"
        )
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, PROSE_ID, "Made-up scanned notice", PROSE_TEXT, "MADE_UP"
        )

    def test_538_match_at_the_claimed_paragraph(self):
        result = quote_check.check_quote(
            self.db, DOC_ID, "The court may \u201cextend\u201d the time for filing", "para 2"
        )
        self.assertEqual(result["status"], "MATCH")
        self.assertEqual(result["pinpoint"], "para 2")
        self.assertEqual(DOC_TEXT[result["char_offset"]:result["end_offset"]], result["stored_text"])
        self.assertEqual(result["stored_text"], "The court may \u201cextend\u201d the time for filing")
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_538_match_despite_curly_quotes_and_line_break_keeps_original_offsets(self):
        result = quote_check.check_quote(
            self.db, DOC_ID,
            'The court may "extend" the time for filing where the delay was brief',
            "para 2",
        )
        self.assertEqual(result["status"], "MATCH")
        self.assertEqual(DOC_TEXT[result["char_offset"]:result["end_offset"]], result["stored_text"])
        self.assertIn("\u201cextend\u201d", result["stored_text"])
        self.assertIn("\n", result["stored_text"])

    def test_538_match_other_paragraph_gives_the_real_one(self):
        result = quote_check.check_quote(
            self.db, DOC_ID, "A filing fee of forty dollars is payable", "para 1"
        )
        self.assertEqual(result["status"], "MATCH_OTHER_PARAGRAPH")
        self.assertEqual(result["pinpoint"], "para 3")
        self.assertEqual(result["stored_text"], "A filing fee of forty dollars is payable")

    def test_538_changed_quote_names_the_first_differing_word(self):
        result = quote_check.check_quote(
            self.db, DOC_ID,
            "The court may shorten the time for filing where the delay was brief",
            "para 2",
        )
        self.assertEqual(result["status"], "CHANGED")
        self.assertEqual(result["pinpoint"], "para 2")
        self.assertEqual(result["first_difference"]["quoted_word"], "shorten")
        self.assertIn("extend", result["first_difference"]["stored_word"])
        self.assertIn("extend", result["stored_text"])
        self.assertEqual(DOC_TEXT[result["char_offset"]:result["end_offset"]], result["stored_text"])

    def test_538_not_found(self):
        result = quote_check.check_quote(
            self.db, DOC_ID, "The registry windows are painted blue and green", "para 1"
        )
        self.assertEqual(result["status"], "NOT_FOUND")
        self.assertIsNone(result["char_offset"])

    def test_538_no_source_for_a_document_that_is_not_stored(self):
        result = quote_check.check_quote(self.db, "DOC-SYNTH-MISSING", "Any made-up words", "para 1")
        self.assertEqual(result["status"], "NO_SOURCE")
        self.assertIsNone(result["snapshot_sha256"])
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_538_needs_person_review_without_paragraph_anchors(self):
        result = quote_check.check_quote(
            self.db, PROSE_ID, "This made-up notice has no numbered paragraphs at all", "para 1"
        )
        self.assertEqual(result["status"], "NEEDS_PERSON_REVIEW")

    def test_538_every_check_is_recorded_with_its_snapshot_hash(self):
        quote_check.check_quote(self.db, DOC_ID, "A filing fee of forty dollars is payable", "para 3")
        quote_check.check_quote(self.db, DOC_ID, "Words that are not in the document at all", "para 1")
        quote_check.check_quote(self.db, "DOC-SYNTH-MISSING", "Any made-up words", "para 1")
        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute(
                "SELECT doc_id, snapshot_sha256, result, actual_pinpoint FROM quote_checks ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([row[2] for row in rows], ["MATCH", "NOT_FOUND", "NO_SOURCE"])
        self.assertEqual(rows[0][3], "para 3")
        self.assertEqual(rows[0][1], core._sha256_text(DOC_TEXT))
        self.assertIsNone(rows[2][1])

    def test_538_bad_inputs_raise(self):
        for quoted in ("", "   ", None, 42):
            with self.assertRaises(ValueError):
                quote_check.check_quote(self.db, DOC_ID, quoted, "para 1")
        for pinpoint in ("", "the second paragraph", None):
            with self.assertRaises(ValueError):
                quote_check.check_quote(self.db, DOC_ID, "The court may extend", pinpoint)
        with self.assertRaises(ValueError):
            quote_check.check_quote(self.db, "", "The court may extend", "para 1")


if __name__ == "__main__":
    unittest.main()
