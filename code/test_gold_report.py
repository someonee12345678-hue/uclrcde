"""Offline score history tests."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gold_report as report
import uclrcde_gold_set as gs


class UclrcdeBatchGS2Tests(unittest.TestCase):
    def setUp(self):
        """Inputs: none. Outputs: temporary paths. Errors: filesystem errors propagate."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "gold.db"
        self.path = Path(folder.name) / "runs.json"

    def test_01_score(self):
        print("Canary check: GOLD = SCORED -> ninety")
        result = gs.run_gold_set(self.db, gs.prepare_gold_fixture(self.db), {})
        summary = report.score(result)
        self.assertEqual(summary["both_correct"], 10)
        self.assertEqual(summary["software_share_percent"], 96.61)
        self.assertEqual(summary["labels"], {"VERIFIED": 4, "NEEDS VALIDATION": 3, "CAN'T ANSWER": 3})

    def test_01_invalid_run(self):
        with self.assertRaisesRegex(ValueError, "GS_BAD_RUN"):
            report.score({})

    def test_02_history(self):
        first = report.publish(self.path)
        second = report.publish(self.path, extended=True)
        self.assertEqual(json.loads(self.path.read_text()), [first, second])
        self.assertNotEqual(first["gold_sha256"], second["gold_sha256"])
        self.assertEqual(second["engine"]["items"], 30)

    def test_02_invalid_history(self):
        self.path.write_text("{}")
        with self.assertRaises(ValueError):
            report.publish(self.path)
        self.assertEqual(self.path.read_text(), "{}")

    def test_03_literal_lookup(self):
        fixture = gs.prepare_gold_fixture(self.db)
        with patch.object(gs.gate, "run_search_request", side_effect=AssertionError), \
                patch.object(gs.gate, "label_answer", side_effect=AssertionError):
            summary = report.score(report.baseline(fixture, gs._FIXTURE_DOCS))
        self.assertEqual(summary["misses"], ["GS-03", "GS-04", "GS-05", "GS-07", "GS-09", "GS-10"])

    def test_03_invalid_fixture(self):
        with self.assertRaises(ValueError):
            report.baseline({}, ())

    def test_04_extension(self):
        original = gs.prepare_gold_fixture(self.db)
        extended = gs.extended_gold_fixture(self.db)
        self.assertEqual(extended["items"][:10], original["items"])
        self.assertEqual(len(gs.load_gold_set(json.dumps(extended))["gold"]["items"]), 30)

    def test_04_conflict(self):
        gs.core.init_uclrcde_db_and_register_matter(self.db, gs.GOLD_CASE_ID, *gs._FIXTURE_MATTER)
        gs.core.ingest_and_lock_legal_source_document(
            self.db, gs.GOLD_CASE_ID, "GOLD-DOC-6", "Synthetic conflict", "Different text.", "MADE_UP")
        with self.assertRaisesRegex(ValueError, "GS_FIXTURE_CONFLICT"):
            gs.extended_gold_fixture(self.db)


if __name__ == "__main__":
    unittest.main()
