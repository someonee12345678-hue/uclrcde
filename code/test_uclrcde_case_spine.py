"""Synthetic offline tests for the case spine (Batch O7).

Made-up data only, in a temporary database. No network. Run from code/ with
python3 test_uclrcde_case_spine.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import uclrcde_case_spine as spine
import uclrcde_core as core

MATTER = "MATTER-SYNTH-0001"
DOC_ID = "DOC-SYNTH-1"
DOC_TEXT = (
    "1. I paid the made-up deposit on the first day.\n"
    "2. John Doe kept the made-up deposit.\n"
    "3. I asked for it back in writing.\n"
)


class UclrcdeBatchO7Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: SPINE = TIMELINE -> thread")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_o7_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, DOC_ID, "Made-up affidavit", DOC_TEXT, "OWN_CASE"
        )
        spine.add_thread(self.db, MATTER, "TH-01", "claim", "Return of the made-up deposit")

    def tearDown(self):
        self.temp.cleanup()

    def make_row(self, quote: str = "I paid the made-up deposit", when: str = "2025-01-01", **changes) -> dict:
        """Build a valid timeline row for tests, with changes applied.

        Inputs: quote, when, and any field changes.
        Outputs: a row dict.
        Errors: none.
        """
        row = {
            "event_date": when, "date_certainty": "exact", "doc_date": "2025-02-01",
            "source_ref": f"{DOC_ID} para 1", "verbatim_quote": quote, "doc_type": "affidavit",
            "parties": ["tenant"], "threads": ["TH-01"], "significance": "Deposit paid.", "links": [],
        }
        row.update(changes)
        return row

    def note_row(self, when: str = "", certainty: str = "unknown") -> dict:
        """Build a note row with no document behind it.

        Inputs: when, certainty.
        Outputs: a row dict.
        Errors: none.
        """
        return self.make_row("", when, date_certainty=certainty, source_ref="NONE", doc_type="note",
                             significance="Person recalls a call.")

    def assert_refused(self, code: str, call) -> None:
        """Check that a call raises ValueError starting with a code.

        Inputs: code, call (a function with no arguments).
        Outputs: None.
        Errors: assertion failure.
        """
        with self.assertRaises(ValueError) as caught:
            call()
        self.assertTrue(str(caught.exception).startswith(code), str(caught.exception))

    def test_o7_01_adds_row_with_checked_quote(self):
        first = spine.add_timeline_row(self.db, MATTER, self.make_row())
        second = spine.add_timeline_row(self.db, MATTER, self.make_row("kept the made-up deposit", "2025-02-01",
                                                                       source_ref=f"{DOC_ID} para 2", links=["T-0001"]))
        note = spine.add_timeline_row(self.db, MATTER, self.note_row())
        self.assertEqual([first["row_id"], second["row_id"], note["row_id"]], ["T-0001", "T-0002", "T-0003"])
        self.assertEqual(first["verbatim_quote"], "I paid the made-up deposit")
        self.assertEqual(spine.thread_view(self.db, MATTER, "TH-01")["rows"][0]["row_id"], "T-0001")

    def test_o7_01_refuses_quote_not_in_document(self):
        self.assert_refused("O7_QUOTE_NOT_FOUND", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row("I never wrote this")))
        self.assert_refused("O7_QUOTE_NOT_FOUND", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(source_ref="NONE")))
        self.assert_refused("O7_QUOTE_NOT_FOUND", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(source_ref="DOC-NOPE para 1")))
        self.assert_refused("O7_UNKNOWN_CASE", lambda: spine.add_timeline_row(self.db, "MATTER-NOPE", self.make_row()))
        self.assert_refused("O7_BAD_DATE", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-13-45")))
        self.assert_refused("O7_BAD_CERTAINTY", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(date_certainty="sure")))
        self.assert_refused("O7_BAD_DOC_TYPE", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(doc_type="rumour")))
        self.assert_refused("O7_UNKNOWN_THREAD", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(threads=["TH-99"])))
        self.assert_refused("O7_UNKNOWN_LINK", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(links=["T-0042"])))
        self.assert_refused("O7_LONG_SIGNIFICANCE", lambda: spine.add_timeline_row(self.db, MATTER, self.make_row(significance="x" * 301)))
        self.assertEqual(spine.thread_view(self.db, MATTER, "TH-01")["rows"], [])

    def test_o7_02_thread_lists_rows_in_date_order(self):
        spine.add_timeline_row(self.db, MATTER, self.make_row("kept the made-up deposit", "2025-03-01", source_ref=f"{DOC_ID} para 2"))
        spine.add_timeline_row(self.db, MATTER, self.note_row())
        spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-01-01"))
        view = spine.thread_view(self.db, MATTER, "TH-01")
        self.assertEqual(set(view), {"thread_id", "kind", "title", "rows"})
        self.assertEqual([r["row_id"] for r in view["rows"]], ["T-0003", "T-0001", "T-0002"])
        self.assertEqual(view["rows"][0]["significance"], "Deposit paid.")
        self.assertEqual(set(view["rows"][0]), {"row_id", "event_date", "date_certainty", "significance", "source_ref"})
        self.assertEqual(view["kind"], "claim")

    def test_o7_02_refuses_bad_kind(self):
        self.assert_refused("O7_BAD_THREAD", lambda: spine.add_thread(self.db, MATTER, "TH-02", "hunch", "A title"))
        self.assert_refused("O7_BAD_THREAD", lambda: spine.add_thread(self.db, MATTER, "T2", "issue", "A title"))
        self.assert_refused("O7_BAD_THREAD", lambda: spine.add_thread(self.db, MATTER, "TH-02", "issue", "   "))
        self.assert_refused("O7_DUPLICATE_THREAD", lambda: spine.add_thread(self.db, MATTER, "TH-01", "issue", "Again"))
        self.assert_refused("O7_UNKNOWN_THREAD", lambda: spine.thread_view(self.db, MATTER, "TH-77"))

    def test_o7_03_quiet_thread_makes_gap(self):
        spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-01-01"))
        spine.add_timeline_row(self.db, MATTER, self.make_row("kept the made-up deposit", "2025-05-02", source_ref=f"{DOC_ID} para 2"))
        found = spine.find_spine_gaps(self.db, MATTER)
        self.assertEqual(len(found["gaps"]), 1)
        gap = found["gaps"][0]
        self.assertEqual(gap["gap_id"], "G-001")
        self.assertEqual(gap["threads"], ["TH-01"])
        self.assertEqual(
            gap["statement"],
            "The record does not establish what happened in thread TH-01 between 2025-01-01 and 2025-05-02.",
        )
        self.assertEqual(spine.find_spine_gaps(self.db, MATTER)["gaps"], found["gaps"])
        self.assertEqual(spine.find_spine_gaps(self.db, MATTER, quiet_days=121)["gaps"], found["gaps"])
        with_today = spine.find_spine_gaps(self.db, MATTER, today="2026-01-01")["gaps"]
        self.assertEqual([g["gap_id"] for g in with_today], ["G-001", "G-002"])
        self.assertEqual(with_today[1]["date_from"], "2025-05-02")
        spine.add_timeline_row(self.db, MATTER, self.note_row())
        noted = spine.find_spine_gaps(self.db, MATTER)["gaps"][-1]
        self.assertEqual(noted["missing"], "a document behind row T-0003")
        self.assertEqual(noted["date_from"], "unknown")

    def test_o7_03_no_gap_at_exactly_the_limit(self):
        spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-01-01"))
        spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-05-01"))
        self.assertEqual(spine.find_spine_gaps(self.db, MATTER)["gaps"], [])

    def test_o7_03_refuses_zero_quiet_days(self):
        self.assert_refused("O7_BAD_QUIET_DAYS", lambda: spine.find_spine_gaps(self.db, MATTER, quiet_days=0))
        self.assert_refused("O7_BAD_QUIET_DAYS", lambda: spine.find_spine_gaps(self.db, MATTER, quiet_days=True))
        self.assert_refused("O7_BAD_DATE", lambda: spine.find_spine_gaps(self.db, MATTER, today="June 1"))
        self.assert_refused("O7_UNKNOWN_CASE", lambda: spine.find_spine_gaps(self.db, "MATTER-NOPE"))

    def test_o7_04_packet_lists_threads_rows_and_gaps(self):
        spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-01-01"))
        spine.add_timeline_row(self.db, MATTER, self.make_row("kept the made-up deposit", "2025-05-02", source_ref=f"{DOC_ID} para 2"))
        packet = spine.build_summary_packet(self.db, MATTER)
        self.assertEqual(set(packet), {"packet_text", "packet_sha256", "thread_ids", "gap_ids"})
        self.assertEqual(packet["thread_ids"], ["TH-01"])
        self.assertEqual(packet["gap_ids"], ["G-001"])
        text = packet["packet_text"]
        self.assertTrue(text.startswith("Write a summary using only the threads below."))
        self.assertIn("ROW T-0001", text)
        self.assertIn('"I paid the made-up deposit"', text)
        self.assertIn("GAP G-001 | The record does not establish what happened in thread TH-01", text)
        self.assertEqual(len(packet["packet_sha256"]), 64)

    def test_o7_04_refuses_case_with_no_threads(self):
        other = "MATTER-SYNTH-0002"
        core.init_uclrcde_db_and_register_matter(self.db, other, "Made-up second", "BC", "Supreme Court", "APPLICANT")
        self.assert_refused("O7_NO_THREADS", lambda: spine.build_summary_packet(self.db, other))
        self.assert_refused("O7_UNKNOWN_CASE", lambda: spine.build_summary_packet(self.db, "MATTER-NOPE"))

    def test_o7_05_traced_summary_accepted_and_offline_spine_builds(self):
        with mock.patch("socket.socket", side_effect=AssertionError("network used")):
            spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-01-01"))
            spine.add_timeline_row(self.db, MATTER, self.make_row("kept the made-up deposit", "2025-05-02", source_ref=f"{DOC_ID} para 2"))
            packet = spine.build_summary_packet(self.db, MATTER)
            summary = (
                "I paid the made-up deposit [THREAD TH-01 ROW T-0001]. "
                f"{spine.find_spine_gaps(self.db, MATTER)['gaps'][0]['statement']} [GAP G-001]\n"
                "John Doe kept the made-up deposit [THREAD TH-01 ROW T-0002]."
            )
            got = spine.check_spine_summary(self.db, MATTER, summary)
        self.assertEqual(got["status"], "ACCEPTED", got["reasons"])
        self.assertEqual(got["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(packet["gap_ids"], ["G-001"])

    def test_o7_05_untraced_sentence_and_bridged_gap_rejected(self):
        spine.add_timeline_row(self.db, MATTER, self.make_row(when="2025-01-01"))
        spine.add_timeline_row(self.db, MATTER, self.make_row("kept the made-up deposit", "2025-05-02", source_ref=f"{DOC_ID} para 2"))
        spine.add_thread(self.db, MATTER, "TH-02", "issue", "Another made-up issue")
        bridged = (
            "I paid the made-up deposit [THREAD TH-01 ROW T-0001]. "
            "John Doe kept it [THREAD TH-01 ROW T-0002]."
        )
        kinds = [r["kind"] for r in spine.check_spine_summary(self.db, MATTER, bridged)["reasons"]]
        self.assertEqual(kinds, ["GAP_NOT_STATED"])
        text = (
            "The deposit was probably kept all along. "
            "I paid it [THREAD TH-02 ROW T-0001]. "
            "Nothing is missing in the thread. [GAP G-001]\n"
            "The tenant has good odds. [GAP G-009]\n"
            "It was returned 30 days after the request. [THREAD TH-01 ROW T-0002]\n"
            "On 2031-01-01 it ended. [THREAD TH-01 ROW T-0001]"
        )
        got = spine.check_spine_summary(self.db, MATTER, text)
        self.assertEqual(got["status"], "REJECTED")
        kinds = {r["kind"] for r in got["reasons"]}
        self.assertTrue({"NO_TRACE", "GAP_CHANGED", "GAP_NOT_STATED", "PREDICTION", "COUNTED_DATE", "DATE_NOT_IN_PACKET"} <= kinds, kinds)
        self.assert_refused("O7_BAD_TEXT", lambda: spine.check_spine_summary(self.db, MATTER, "  "))
        self.assert_refused("O7_BAD_TEXT", lambda: spine.check_spine_summary(self.db, MATTER, None))
        self.assert_refused("O7_UNKNOWN_CASE", lambda: spine.check_spine_summary(self.db, "MATTER-NOPE", "x"))

    def test_o7_hygiene_names_docstrings_and_calls(self):
        source = Path(spine.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                self.assertFalse(node.name.startswith(("export", "write_", "save", "persist", "serialize", "to_")), node.name)
                self.assertNotEqual(node.name, "dump")
                self.assertIsNotNone(node.returns, node.name)
                self.assertTrue(all(a.annotation is not None for a in node.args.args), node.name)
                for label in ("Inputs:", "Outputs:", "Errors:"):
                    self.assertIn(label, ast.get_docstring(node) or "", node.name)
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                self.assertNotIn(name, {"eval", "exec", "open", "dump", "write_text", "write_bytes"})
        self.assertNotIn("import apccs", source)
        self.assertNotIn("DELETE FROM", source.upper())
        self.assertNotIn("UPDATE SPINE", source.upper())


if __name__ == "__main__":
    unittest.main()
