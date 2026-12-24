"""Synthetic offline tests for the citation resolver (apccs #539).

Made-up data only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_cite_resolve.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import uclrcde_cite_resolve as cite_resolve
import uclrcde_core as core
import uclrcde_sources as sources

MATTER = "MATTER-SYNTH-0001"
DOC_A = "DOC-SYNTH-CITE-A"
DOC_A_TEXT = (
    "1. Jane Roe brings this made-up application for a practice direction.\n"
    "2. John Doe opposes the made-up application on every ground.\n"
    "3. The made-up application is adjourned to a date to be fixed.\n"
)
URL_A = "https://example.com/made-up/decision-a"
DOC_B = "DOC-SYNTH-CITE-B"
URL_B_STORED = "https://example.com/made-up/decision-b"
URL_B_WRONG = "https://example.com/made-up/somewhere-else"
DOC_C = "DOC-SYNTH-CITE-C"
DOC_D = "DOC-SYNTH-CITE-D"
DOC_E = "DOC-SYNTH-CITE-E"


class UclrcdeCiteResolve539Tests(unittest.TestCase):
    """Tests for apccs #539 (resolve citations into separate fields)."""

    @classmethod
    def setUpClass(cls):
        """Print the canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: CITE = RESOLVE -> fields")

    def setUp(self):
        """Make a temporary database with locked made-up documents and records.

        Inputs: none. Outputs: none. Errors: none.
        """
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_cite_")
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        for doc_id, text in ((DOC_A, DOC_A_TEXT), (DOC_B, DOC_A_TEXT), (DOC_C, DOC_A_TEXT),
                             (DOC_D, DOC_A_TEXT), (DOC_E, DOC_A_TEXT)):
            core.ingest_and_lock_legal_source_document(
                self.db, MATTER, doc_id, "Made-up decision", text, "MADE_UP"
            )
        sources._ensure_tables(self.db)
        self._provenance(DOC_A, "2099 BCSC 123", URL_A)
        self._provenance(DOC_B, "2099 BCSC 321", URL_B_STORED)
        self.record_a = cite_resolve.record_citation(self.db, DOC_A, "2099 BCSC 123", "en")
        cite_resolve.record_citation(self.db, DOC_B, "2099 BCSC 321", "en", source_url=URL_B_WRONG)
        cite_resolve.record_citation(self.db, DOC_C, "2099 BCSC 555", "en",
                                     source_url="https://example.com/made-up/decision-c")
        cite_resolve.record_citation(self.db, DOC_D, "2099 BCSC 555", "fr",
                                     source_url="https://example.com/made-up/decision-d")

    def _provenance(self, doc_id, citation, url):
        with closing(core.open_uclrcde_db(self.db)) as conn, conn:
            conn.execute(
                "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license,"
                " license_layers, noncommercial, label, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (doc_id, citation, "made-up-dataset", url, "made-up-licence", "[]", 0,
                 "Made-up label", "2026-12-24T00:00:00+00:00"),
            )

    def test_539_resolved_returns_separate_fields(self):
        result = cite_resolve.resolve_citation(self.db, "2099 BCSC 123")
        self.assertEqual(result["status"], "RESOLVED")
        self.assertEqual(result["matched_record"], {
            "doc_id": DOC_A, "court": "BCSC", "year": 2099, "number": 123,
            "language": "en", "source_url": URL_A,
            "snapshot_sha256": core._sha256_text(DOC_A_TEXT),
        })
        self.assertEqual(result["source_link"], URL_A)
        self.assertEqual(result["proposed_citation"], "2099 BCSC 123")
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_539_resolved_with_a_pinpoint_that_is_in_the_document(self):
        result = cite_resolve.resolve_citation(self.db, "2099 BCSC 123 at para 2")
        self.assertEqual(result["status"], "RESOLVED")
        self.assertEqual(result["pinpoint"], 2)
        self.assertEqual(result["pinpoint_status"], "OK")
        self.assertEqual(result["proposed_citation"], "2099 BCSC 123 at para 2")

    def test_539_unresolved_stays_visible_and_is_never_filled_in(self):
        result = cite_resolve.resolve_citation(self.db, "2099 BCSC 777")
        self.assertEqual(result["status"], "UNRESOLVED")
        self.assertIsNone(result["matched_record"])
        self.assertIsNone(result["source_link"])
        self.assertIsNone(result["proposed_citation"])

    def test_539_malformed(self):
        for text in ("a made-up sentence with no citation at all", "2099 BCSC", "2099 ZZZZ 123"):
            result = cite_resolve.resolve_citation(self.db, text)
            self.assertEqual(result["status"], "MALFORMED", text)
            self.assertIsNone(result["matched_record"])

    def test_539_ambiguous_lists_the_candidate_documents(self):
        result = cite_resolve.resolve_citation(self.db, "2099 BCSC 555")
        self.assertEqual(result["status"], "AMBIGUOUS")
        self.assertEqual(result["candidates"], [DOC_C, DOC_D])
        self.assertIsNone(result["matched_record"])

    def test_539_one_field_mutations_are_each_caught_on_their_own(self):
        cases = {
            "wrong court": ("2099 BCCA 123", "UNRESOLVED"),
            "wrong year": ("2098 BCSC 123", "UNRESOLVED"),
            "wrong number": ("2099 BCSC 124", "UNRESOLVED"),
            "wrong pinpoint": ("2099 BCSC 123 at para 9", "UNRESOLVED"),
            "wrong source identity": ("2099 BCSC 321", "UNRESOLVED"),
        }
        for name, (text, expected) in cases.items():
            result = cite_resolve.resolve_citation(self.db, text)
            self.assertEqual(result["status"], expected, name)
            self.assertIsNone(result["matched_record"], name)
        pinpoint = cite_resolve.resolve_citation(self.db, "2099 BCSC 123 at para 9")
        self.assertEqual(pinpoint["pinpoint_status"], "NOT_IN_DOCUMENT")
        identity = cite_resolve.resolve_citation(self.db, "2099 BCSC 321")
        self.assertIn("source", identity["reason"])

    def test_539_record_citation_is_idempotent_and_refuses_conflicts(self):
        again = cite_resolve.record_citation(self.db, DOC_A, "2099 BCSC 123", "en")
        self.assertTrue(again["already_recorded"])
        self.assertFalse(self.record_a["already_recorded"])
        with self.assertRaises(ValueError):
            cite_resolve.record_citation(self.db, DOC_A, "2099 BCSC 123", "fr")

    def test_539_record_citation_bad_inputs_raise(self):
        with self.assertRaises(ValueError):
            cite_resolve.record_citation(self.db, "DOC-SYNTH-MISSING", "2099 BCSC 123", "en")
        with self.assertRaises(ValueError):
            cite_resolve.record_citation(self.db, DOC_E, "2099 ZZZZ 123", "en")
        with self.assertRaises(ValueError):
            cite_resolve.record_citation(self.db, DOC_E, "2099 BCSC 999", "en")  # no source link anywhere
        with self.assertRaises(ValueError):
            cite_resolve.record_citation(self.db, DOC_E, "2099 BCSC 999", "")

    def test_539_resolve_bad_inputs_raise(self):
        for bad in ("", "   ", None, 42):
            with self.assertRaises(ValueError):
                cite_resolve.resolve_citation(self.db, bad)


if __name__ == "__main__":
    unittest.main()
