"""Tests for code/uclrcde_core.py, the UCLRCDE legal engine.

Every name, matter number and document here is made up. Each test works in its
own temporary folder. Run from the code/ folder: python3 test_uclrcde_core.py
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core


class UclrcdeBatch29Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: T = W -> compass")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_b29_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"

    def tearDown(self):
        self.temp.cleanup()

    def register(self, matter_id="MATTER-SYNTH-0001"):
        return core.init_uclrcde_db_and_register_matter(
            self.db, matter_id, "Jane Roe v. John Doe (synthetic)", "bc", "Provincial Court", "respondent"
        )

    def test_141_init_db_registers_matter_in_wal_mode(self):
        result = self.register()
        self.assertEqual(result["matter_id"], "MATTER-SYNTH-0001")
        self.assertEqual(result["jurisdiction"], "BC")
        self.assertEqual(result["filing_role"], "RESPONDENT")
        self.assertEqual(result["journal_mode"], "wal")
        conn = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            rows = conn.execute("SELECT matter_id, jurisdiction, court_level FROM matters").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("MATTER-SYNTH-0001", "BC", "Provincial Court")])
        second = self.register("MATTER-SYNTH-0002")
        self.assertEqual(second["matter_id"], "MATTER-SYNTH-0002")

    def test_141_authorizer_denies_drop_and_alter_table(self):
        self.assertEqual(core._uclrcde_authorizer(sqlite3.SQLITE_DROP_TABLE, "matters", None, "main", None), sqlite3.SQLITE_DENY)
        self.assertEqual(core._uclrcde_authorizer(sqlite3.SQLITE_ALTER_TABLE, "main", "matters", None, None), sqlite3.SQLITE_DENY)
        self.assertEqual(core._uclrcde_authorizer(sqlite3.SQLITE_INSERT, "matters", None, "main", None), sqlite3.SQLITE_OK)
        self.assertEqual(core._uclrcde_authorizer(sqlite3.SQLITE_SELECT, None, None, None, None), sqlite3.SQLITE_OK)
        self.register()
        conn = core.open_uclrcde_db(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM matters").fetchone()[0], 1)
        finally:
            conn.close()

    def test_141_rejects_bad_input_and_duplicate_overwrite(self):
        self.register()
        with self.assertRaisesRegex(ValueError, "already registered"):
            core.init_uclrcde_db_and_register_matter(self.db, "MATTER-SYNTH-0001", "Overwrite attempt", "BC", "Provincial Court", "APPLICANT")
        bad_calls = [
            ("", "Title", "BC", "Provincial Court", "APPLICANT"),
            ("   ", "Title", "BC", "Provincial Court", "APPLICANT"),
            ("MATTER-SYNTH-0003", "Title", "Atlantis", "Provincial Court", "APPLICANT"),
            ("MATTER-SYNTH-0003", "Title", "BC", "Provincial Court", "WIZARD"),
            ("MATTER-SYNTH-0003", "", "BC", "Provincial Court", "APPLICANT"),
            ("MATTER-SYNTH-0003", "Title", "BC", "", "APPLICANT"),
            (None, "Title", "BC", "Provincial Court", "APPLICANT"),
        ]
        for args in bad_calls:
            with self.subTest(args=args), self.assertRaises(ValueError):
                core.init_uclrcde_db_and_register_matter(self.db, *args)
        with self.assertRaises(ValueError):
            core.init_uclrcde_db_and_register_matter("", "MATTER-SYNTH-0004", "Title", "BC", "Provincial Court", "APPLICANT")
        conn = sqlite3.connect(str(self.db))
        try:
            rows = conn.execute("SELECT matter_id, title FROM matters").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("MATTER-SYNTH-0001", "Jane Roe v. John Doe (synthetic)")])

    def test_142_docket_timeline_is_date_ordered_and_deduplicated(self):
        self.register()
        core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-03-15", "Reply", "Synthetic reply filed", "DOC-SYNTH-2")
        core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-01-05", "Notice of Claim", "Synthetic claim filed", "DOC-SYNTH-1")
        result = core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-02-10", "Response", "Synthetic response filed", None)
        self.assertTrue(result["added"])
        self.assertEqual([e["event_date"] for e in result["timeline"]], ["2026-01-05", "2026-02-10", "2026-03-15"])
        self.assertEqual(len(result["entry_sha256"]), 64)
        again = core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-01-05", "Notice of Claim", "Synthetic claim filed", "DOC-SYNTH-1")
        self.assertFalse(again["added"])
        self.assertEqual(len(again["timeline"]), 3)
        self.assertEqual(again["timeline"][0]["quote_ref"], "DOC-SYNTH-1")
        different_ref = core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-01-05", "Notice of Claim", "Synthetic claim filed", "DOC-SYNTH-9")
        self.assertTrue(different_ref["added"])
        self.assertEqual(len(different_ref["timeline"]), 4)

    def test_142_rejects_bad_dates_unknown_cases_and_empty_titles(self):
        self.register()
        for bad_date in ["2026-13-01", "2026-02-30", "15/01/2026", "2026-1-5", "", None, 20260105]:
            with self.subTest(date=bad_date), self.assertRaises(ValueError):
                core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", bad_date, "Notice", "Title", "")
        with self.assertRaisesRegex(ValueError, "not a registered matter"):
            core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-9999", "2026-01-05", "Notice", "Title", "")
        for bad_title in ["", "   ", None]:
            with self.subTest(title=bad_title), self.assertRaises(ValueError):
                core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-01-05", "Notice", bad_title, "")
        with self.assertRaises(ValueError):
            core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-01-05", "Notice", "Title", 42)
        conn = core.open_uclrcde_db(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM docket_events").fetchone()[0], 0)
        finally:
            conn.close()

    def exhibits(self):
        return [
            {"exhibit_id": "EX-SYNTH-1", "title": "Synthetic lease", "pages": 3, "linked_point": 1},
            {"exhibit_id": "EX-SYNTH-2", "title": "Synthetic receipt", "pages": 1, "linked_point": 2},
            {"exhibit_id": "EX-SYNTH-3", "title": "Synthetic letter", "pages": 4, "linked_point": 1},
        ]

    def test_143_pairs_points_and_stamps_exhibits_sequentially(self):
        self.register()
        claims = ["The respondent never paid the synthetic deposit.", "The respondent left the unit damaged."]
        answers = ["The deposit was paid on the made-up date shown.", "The unit was returned in good order."]
        result = core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", claims, answers, self.exhibits())
        self.assertEqual(result["draft_number"], 1)
        stamps = [e["stamp"] for e in result["exhibits"]]
        self.assertEqual(stamps, ["Exhibit A (Page 1 to 3)", "Exhibit B (Page 4 to 4)", "Exhibit C (Page 5 to 8)"])
        self.assertEqual(result["total_pages"], 8)
        self.assertEqual(result["points"][0]["exhibits"], ["Exhibit A (Page 1 to 3)", "Exhibit C (Page 5 to 8)"])
        self.assertEqual(result["points"][1]["claim"], claims[1])
        self.assertEqual(result["points"][1]["response"], answers[1])
        self.assertIn("## Point 2", result["text"])
        self.assertIn(core.LEGAL_INFORMATION_NOTICE, result["text"])
        second = core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", claims, answers, self.exhibits())
        self.assertEqual(second["draft_number"], 2)
        self.assertEqual(second["exhibits"], result["exhibits"])
        self.assertEqual([core._exhibit_label(i) for i in (0, 1, 25, 26, 27, 51, 52)], ["A", "B", "Z", "AA", "AB", "AZ", "BA"])

    def test_143_rejects_mismatched_bad_pages_and_unlinked_exhibits(self):
        self.register()
        claims = ["Synthetic claim one.", "Synthetic claim two."]
        answers = ["Synthetic answer one.", "Synthetic answer two."]
        with self.assertRaisesRegex(ValueError, "differ in length"):
            core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", claims, answers[:1], [])
        with self.assertRaises(ValueError):
            core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", [], [], [])
        with self.assertRaises(ValueError):
            core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", claims, ["Answer", ""], [])
        for pages in [0, -2, 1.5, "3", True]:
            bad = self.exhibits()
            bad[1]["pages"] = pages
            with self.subTest(pages=pages), self.assertRaisesRegex(ValueError, "pages"):
                core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", claims, answers, bad)
        for linked in [0, 3, None, "1"]:
            bad = self.exhibits()
            bad[0]["linked_point"] = linked
            with self.subTest(linked=linked), self.assertRaisesRegex(ValueError, "not linked"):
                core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", claims, answers, bad)
        duplicate = self.exhibits()
        duplicate[2]["exhibit_id"] = "EX-SYNTH-1"
        with self.assertRaisesRegex(ValueError, "twice"):
            core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0001", claims, answers, duplicate)
        with self.assertRaisesRegex(ValueError, "not a registered matter"):
            core.draft_point_by_point_response(self.db, "MATTER-SYNTH-0404", claims, answers, self.exhibits())
        conn = core.open_uclrcde_db(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM response_drafts").fetchone()[0], 0)
        finally:
            conn.close()

    def test_144_triage_brief_is_one_page_with_levels_and_notice(self):
        self.register()
        core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", "DOC-SYNTH-1", "Synthetic notice of claim", "Line one.\nJane Roe says the deposit was unpaid.", "pleading")
        core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-01-05", "Notice of Claim", "Synthetic claim filed", "DOC-SYNTH-1")
        core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", "2026-02-10", "Reply", "Synthetic reply filed", "DOC-SYNTH-MISSING")
        core.draft_point_by_point_response(
            self.db, "MATTER-SYNTH-0001", ["Claim one.", "Claim two."], ["Answer one.", "Answer two."],
            [{"exhibit_id": "EX-SYNTH-1", "title": "Synthetic receipt", "pages": 2, "linked_point": 1}],
        )
        briefs = {level: core.export_lawyer_triage_brief(self.db, "MATTER-SYNTH-0001", level) for level in ("BEGINNER", "novice", "EXPERT")}
        beginner = briefs["BEGINNER"]
        self.assertEqual(beginner["level"], "BEGINNER")
        self.assertEqual(briefs["novice"]["level"], "NOVICE")
        self.assertLessEqual(beginner["line_count"], core.TRIAGE_BRIEF_MAX_LINES)
        self.assertIn(core.LEGAL_INFORMATION_NOTICE, beginner["text"])
        self.assertIn("not legal advice", beginner["text"])
        self.assertLess(beginner["text"].index("2026-01-05"), beginner["text"].index("2026-02-10"))
        self.assertEqual(beginner["verified_citations"], ["DOC-SYNTH-1"])
        self.assertIn("## Verified quote citations", beginner["text"])
        self.assertTrue(any("DOC-SYNTH-MISSING" in p for p in beginner["open_points"]))
        self.assertTrue(any("Point 2 has no supporting exhibit" in p for p in beginner["open_points"]))
        self.assertIn("Exhibit A (Page 1 to 2)", beginner["text"])
        self.assertGreater(len(beginner["text"]), len(briefs["EXPERT"]["text"]))
        self.assertIn("Procedural checklist (EXPERT)", briefs["EXPERT"]["text"])
        for day in range(1, 29):
            core.add_and_list_legal_docket_events(self.db, "MATTER-SYNTH-0001", f"2026-04-{day:02d}", "Letter", f"Synthetic letter {day}", "")
        busy = core.export_lawyer_triage_brief(self.db, "MATTER-SYNTH-0001")
        self.assertLessEqual(busy["line_count"], core.TRIAGE_BRIEF_MAX_LINES)
        self.assertIn("earlier events not shown", busy["text"])

    def test_144_rejects_unknown_case_and_invalid_level(self):
        self.register()
        with self.assertRaisesRegex(ValueError, "not a registered matter"):
            core.export_lawyer_triage_brief(self.db, "MATTER-SYNTH-0404")
        for level in ["MASTER", "", None, 3]:
            with self.subTest(level=level), self.assertRaisesRegex(ValueError, "BEGINNER, NOVICE or EXPERT"):
                core.export_lawyer_triage_brief(self.db, "MATTER-SYNTH-0001", level)
        empty = core.export_lawyer_triage_brief(self.db, "MATTER-SYNTH-0001")
        self.assertIn("No docket events recorded yet.", empty["text"])
        self.assertEqual(empty["verified_citations"], [])
        self.assertNotIn("## Verified quote citations", empty["text"])

    def test_145_locks_document_and_finds_exact_lines_and_offsets(self):
        self.register()
        text = "Synthetic affidavit of Jane Roe.\nThe rent was paid in full.\nJohn Doe agreed the rent was paid in full."
        locked = core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", "DOC-SYNTH-1", "Synthetic affidavit", text, "affidavit")
        self.assertFalse(locked["already_locked"])
        self.assertEqual(locked["sha256"], core._sha256_text(text))
        self.assertEqual(locked["line_count"], 3)
        hits = core.find_literal_in_locked_document(self.db, "DOC-SYNTH-1", "the rent was paid in full")
        self.assertEqual(hits, [{"line": 3, "column": 17, "char_offset": text.index("the rent"), "end_offset": text.index("the rent") + 25}])
        both = core.find_literal_in_locked_document(self.db, "DOC-SYNTH-1", "rent was paid in full")
        self.assertEqual([h["line"] for h in both], [2, 3])
        for h in both:
            self.assertEqual(text[h["char_offset"]:h["end_offset"]], "rent was paid in full")
        self.assertEqual(core.find_literal_in_locked_document(self.db, "DOC-SYNTH-1", "rent was not paid"), [])
        spanning = core.find_literal_in_locked_document(self.db, "DOC-SYNTH-1", "Roe.\nThe rent")
        self.assertEqual(spanning[0]["line"], 1)
        self.assertEqual(core.search_locked_documents(self.db, "MATTER-SYNTH-0001", "paid in full"), ["DOC-SYNTH-1"])
        self.assertEqual(core.search_locked_documents(self.db, "MATTER-SYNTH-0001", 'unclosed "quote'), [])
        again = core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", "DOC-SYNTH-1", "Synthetic affidavit", text, "affidavit")
        self.assertTrue(again["already_locked"])

    def test_145_rejects_tampered_reuploads_empty_documents_and_altered_storage(self):
        self.register()
        text = "Synthetic order.\nThe hearing is adjourned."
        core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", "DOC-SYNTH-1", "Synthetic order", text, "order")
        with self.assertRaisesRegex(ValueError, "re-upload rejected"):
            core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", "DOC-SYNTH-1", "Synthetic order", text + " Altered.", "order")
        for empty in ["", "   \n  ", None]:
            with self.subTest(raw_text=empty), self.assertRaisesRegex(ValueError, "non-empty document"):
                core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", "DOC-SYNTH-2", "Empty", empty, "order")
        with self.assertRaisesRegex(ValueError, "not a registered matter"):
            core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0404", "DOC-SYNTH-3", "Synthetic", "Some text.", "order")
        with self.assertRaises(ValueError):
            core.find_literal_in_locked_document(self.db, "DOC-SYNTH-404", "hearing")
        with self.assertRaises(ValueError):
            core.find_literal_in_locked_document(self.db, "DOC-SYNTH-1", "")
        conn = sqlite3.connect(str(self.db))
        try:
            with conn:
                conn.execute("UPDATE source_documents SET raw_text = ? WHERE doc_id = ?", ("Synthetic order.\nThe hearing is cancelled.", "DOC-SYNTH-1"))
        finally:
            conn.close()
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            core.find_literal_in_locked_document(self.db, "DOC-SYNTH-1", "hearing")


if __name__ == "__main__":
    unittest.main(verbosity=2)
