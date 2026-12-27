"""Tests for uclrcde_calibration (B29 job 1, apccs issue #621).

All data is synthetic. The HTTP test binds only to 127.0.0.1 and uses the
standard library, following test_uclrcde_decisions.py.
Run from the code/ folder: python3 test_uclrcde_calibration.py
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uclrcde_calibration as cal
import uclrcde_decisions as decisions


class _Handler(BaseHTTPRequestHandler):
    confidence = 0.74

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        body = json.dumps({"tag": "SUPPORTING", "probability": 0.82,
                           "confidence": _Handler.confidence}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class CalibrationNumbersTests(unittest.TestCase):
    """The made-up measurement itself: 300 cases, held-out third, table,
    correction, cutoff, and the verdict the numbers support."""

    @classmethod
    def setUpClass(cls):
        print("Canary check: B29 calibration -> reliability table, cutoff, verdict", flush=True)
        cls.report = cal.calibrate()

    def test_300_made_up_cases_split_two_thirds_one_third(self):
        cases = cal.make_made_up_cases()
        self.assertEqual(len(cases), 300)
        train, held = cal.split_cases(cases)
        self.assertEqual((len(train), len(held)), (200, 100))
        # Deterministic: same seed, same cases.
        self.assertEqual(cases, cal.make_made_up_cases())

    def test_reliability_table_counts_every_case(self):
        cases = cal.make_made_up_cases()
        for split in cal.split_cases(cases):
            rows = cal.reliability_table(split)
            self.assertEqual(sum(r["count"] for r in rows), len(split))
            for row in rows:
                if row["count"]:
                    self.assertGreaterEqual(row["accuracy"], 0.0)
                    self.assertLessEqual(row["accuracy"], 1.0)
                    # The invented checker is overconfident: in every
                    # training bin it says more than it delivers.
        train_rows = cal.reliability_table(cal.split_cases(cases)[0])
        for row in train_rows:
            self.assertGreater(row["mean_stated"], row["accuracy"])

    def test_correction_is_monotone_and_matches_training_accuracy(self):
        train, _ = cal.split_cases(cal.make_made_up_cases())
        correction = cal.fit_correction(train)
        values = [correction[b] for b in cal.BINS if b in correction]
        self.assertEqual(values, sorted(values))
        self.assertAlmostEqual(correction[(0.9, 1.01)], 0.875, places=6)
        self.assertAlmostEqual(correction[(0.5, 0.6)], 0.2632, places=3)

    def test_corrected_confidence_is_closer_on_the_held_out_third(self):
        self.assertAlmostEqual(self.report["ece_held_out_before"], 0.2491, places=3)
        self.assertAlmostEqual(self.report["ece_held_out_after"], 0.1179, places=3)
        self.assertLess(self.report["ece_held_out_after"], self.report["ece_held_out_before"])

    def test_cutoff_meets_the_target_on_training_but_not_yet_on_held_out(self):
        r = self.report
        self.assertAlmostEqual(r["cutoff"], 0.7222, places=3)
        self.assertEqual(r["train_sure_count"], 67)
        self.assertLessEqual(r["train_sure_mistake_rate"], cal.MISTAKE_TARGET)
        # Held out: 1 mistake in 27 "sure" cases -- above the 2-in-100 bar,
        # so the honest verdict is UNDECIDED, not KEEP.
        self.assertEqual(r["held_out_sure_count"], 27)
        self.assertAlmostEqual(r["held_out_sure_mistake_rate"], 1 / 27, places=6)
        self.assertGreater(r["held_out_sure_mistake_rate"], cal.MISTAKE_TARGET)
        self.assertEqual(r["recommendation"], "UNDECIDED")

    def test_second_reader_is_load_bearing(self):
        # Same cutoff, first reader alone: mistakes flood in.
        self.assertGreater(
            self.report["held_out_sure_mistake_rate_first_reader_only"], 0.2)

    def test_no_cutoff_means_drop(self):
        # A checker that is right no more often when it claims more must
        # earn no cutoff at all.
        flat = [{"stated": 0.5 + 0.49 * (i % 50) / 49, "correct": i % 2 == 0,
                 "objection": False} for i in range(300)]
        report = cal.calibrate(flat)
        self.assertIsNone(report["cutoff"])
        self.assertEqual(report["recommendation"], "DROP")


class LabelTests(unittest.TestCase):
    """Fail-closed display: only three labels, and 'sure' is earned."""

    def test_labels(self):
        self.assertEqual(cal.confidence_label(None, 0.72, checked=False), "not checked")
        self.assertEqual(cal.confidence_label(None, 0.72, checked=True), "not checked")
        self.assertEqual(cal.confidence_label(0.9, 0.72, checked=True), "sure")
        self.assertEqual(cal.confidence_label(0.9, 0.72, checked=True, objection=True), "not sure")
        self.assertEqual(cal.confidence_label(0.5, 0.72, checked=True), "not sure")
        self.assertEqual(cal.confidence_label(0.9, None, checked=True), "not sure")


class CalibratedSuggestionTests(unittest.TestCase):
    """Through the real suggestion path, including a real local HTTP
    provider, the way test_uclrcde_decisions.py exercises it."""

    POINT = "Synthetic point: the made-up fence was fixed on Tuesday."
    QUOTE = "the made-up fence was fixed on Tuesday"
    PAGE = "p. 1"

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_port}/systemone"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="uclrcde_cal_")
        self.addCleanup(scratch.cleanup)
        self.ledger = Path(scratch.name) / "ledger.jsonl"

    def suggest(self, confidence, **kwargs):
        _Handler.confidence = confidence
        return cal.calibrated_suggestion(
            self.POINT, self.QUOTE, self.PAGE, decisions.MADE_UP,
            provider="systemone_http", endpoint=self.endpoint,
            ledger_path=self.ledger, **kwargs)

    def test_no_suggestion_is_not_checked(self):
        out = cal.calibrated_suggestion(
            self.POINT, self.QUOTE, self.PAGE, decisions.MADE_UP,
            provider="human_owner", ledger_path=self.ledger)
        self.assertEqual(out["confidence_label"], "not checked")
        self.assertIsNone(out["corrected_confidence"])

    def test_mid_confidence_corrects_down_to_not_sure(self):
        out = self.suggest(0.74)
        self.assertEqual(out["tag"], "SUPPORTING")
        self.assertAlmostEqual(out["corrected_confidence"], 0.6429, places=3)
        self.assertEqual(out["confidence_label"], "not sure")

    def test_top_confidence_is_sure_until_the_second_reader_objects(self):
        out = self.suggest(0.97)
        self.assertAlmostEqual(out["corrected_confidence"], 0.875, places=6)
        self.assertEqual(out["confidence_label"], "sure")
        objected = self.suggest(0.97, second_reader_objected=True)
        self.assertEqual(objected["confidence_label"], "not sure")


if __name__ == "__main__":
    unittest.main()
