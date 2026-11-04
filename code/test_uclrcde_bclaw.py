"""Synthetic offline tests for Batch LS-D (BC licence statement, currency, pending changes).

Made-up data only. No network. Run from code/ with python3 test_uclrcde_bclaw.py.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_sources as sources

TLC = "https://www.bclaws.gov.bc.ca/civix/content/tlc"


class UclrcdeBatchLSDTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: CREDIT = VERBATIM -> anchor")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsd_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, "MATTER-SYNTH-0001", "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        sources._ensure_tables(self.db)
        self.bc = self.lock("BC-SYNTH-ACT-1", "Made-Up Tenancy Fairness Act", "Section 1 of the made-up Act.", "LEGISLATION-BC")
        self.fed = self.lock("FED-SYNTH-1", "Made-Up Federal Act", "Made-up federal text.", "synthetic-law-set")
        self.lock("OWN-SYNTH-1", "My made-up notes", "My own made-up notes.", None)

    def tearDown(self):
        self.temp.cleanup()

    def lock(self, doc_id, title, text, dataset):
        core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", doc_id, title, text, "PUBLIC_LAW")
        if dataset is not None:
            conn = core.open_uclrcde_db(self.db)
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license, "
                        "license_layers, noncommercial, label, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (doc_id, "[RSBC 2099] c. 999", dataset, "https://www.bclaws.gov.bc.ca/made-up", "Made-up terms",
                         "{}", 0, "Unofficial copy (made-up)", "2099-01-16T00:00:00+00:00"),
                    )
            finally:
                conn.close()
        return doc_id

    def count(self, table):
        conn = sqlite3.connect(str(self.db))
        try:
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if exists else 0
        finally:
            conn.close()

    def currency(self, date="2026-10-27", today="2026-11-04"):
        return oracle.record_bc_law_currency(
            self.db, self.bc, date, "https://www.bclaws.gov.bc.ca/", "Jane Roe", today
        )

    # LS-D01 ---------------------------------------------------------------

    def test_lsd01_statement_matches_its_fingerprint_and_wording(self):
        s = oracle.BC_KPL_STATEMENT
        self.assertEqual(hashlib.sha256(s.encode("utf-8")).hexdigest(), oracle.BC_KPL_STATEMENT_SHA256)
        self.assertTrue(s.endswith("THESE MATERIALS ARE NOT AN OFFICIAL VERSION."))
        self.assertIn("at: http://www.bclaws.gov.bc.ca and", s)
        self.assertIn("https://www.bclaws.gov.bc.ca/standards/Licence.html.", s)
        self.assertNotIn("Contains public sector Data", s)
        self.assertEqual((oracle.BC_KPL_VERSION, oracle.BC_KPL_CHECKED_ON), ("1.1", "2026-11-04"))
        self.assertEqual(oracle.BC_KPL_LICENCE_URL, "https://free.bcpublications.ca/standards/Licence.html")

    def test_lsd01_a_changed_copy_gives_a_different_fingerprint(self):
        s = oracle.BC_KPL_STATEMENT
        for bad in (s.replace("Province", "Provinse", 1), s.replace("King's", "King’s"), s.replace("–", "-")):
            with self.subTest(bad=bad[:0]):
                self.assertNotEqual(bad, s)
                self.assertNotEqual(hashlib.sha256(bad.encode("utf-8")).hexdigest(), oracle.BC_KPL_STATEMENT_SHA256)

    # LS-D02 ---------------------------------------------------------------

    def test_lsd02_records_currency_and_a_later_date_becomes_latest(self):
        self.assertIsNone(oracle.latest_bc_law_currency(self.db, self.bc))
        self.assertTrue(self.currency("2026-10-27"))
        self.assertEqual(oracle.latest_bc_law_currency(self.db, self.bc),
                         {"current_to": "2026-10-27", "source_url": "https://www.bclaws.gov.bc.ca/"})
        self.assertTrue(self.currency("2026-11-01"))
        self.assertEqual(oracle.latest_bc_law_currency(self.db, self.bc)["current_to"], "2026-11-01")
        self.assertEqual(self.count("bc_law_currency"), 2)
        self.assertFalse(self.currency("2026-11-01"))
        self.assertEqual(self.count("bc_law_currency"), 2)

    def test_lsd02_bad_input_raises_and_stores_nothing(self):
        ok = (self.bc, "2026-10-27", "https://www.bclaws.gov.bc.ca/", "Jane Roe", "2026-11-04")
        bad_cases = [
            (self.fed,) + ok[1:],
            ("OWN-SYNTH-1",) + ok[1:],
            ("NOT-LOCKED-SYNTH",) + ok[1:],
            (self.bc, "2026-11-05") + ok[2:],
            (self.bc, "27-10-2026") + ok[2:],
            (self.bc, "2026-13-40") + ok[2:],
            (self.bc, ok[1], "http://www.bclaws.gov.bc.ca/", "Jane Roe", ok[4]),
            (self.bc, ok[1], "https://example.com/", "Jane Roe", ok[4]),
            (self.bc, ok[1], ok[2], "  ", ok[4]),
            (self.bc, ok[1], ok[2], "Jane Roe", "not-a-date"),
        ]
        for args in bad_cases:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    oracle.record_bc_law_currency(self.db, *args)
        self.assertEqual(self.count("bc_law_currency"), 0)

    # LS-D03 ---------------------------------------------------------------

    def pending(self, section="5", change="repealed", cite="2099-99-31", rule="by regulation", url=TLC, doc=None):
        return oracle.record_bc_pending_change(self.db, doc or self.bc, section, change, cite, rule, url)

    def test_lsd03_lists_pending_changes_in_order_and_filters(self):
        self.pending("7", "amended", "2099-98-12")
        self.pending("5", "repealed", "2099-99-31")
        self.assertFalse(self.pending("5", "repealed", "2099-99-31"))
        self.pending("5", "added", "2099-97-3", rule="2099-06-01")
        rows = oracle.list_bc_pending_changes(self.db, self.bc)
        self.assertEqual([(r["section_ref"], r["amending_citation"]) for r in rows],
                         [("5", "2099-97-3"), ("5", "2099-99-31"), ("7", "2099-98-12")])
        self.assertEqual(len(oracle.list_bc_pending_changes(self.db, self.bc, "7")), 1)
        self.assertEqual(oracle.list_bc_pending_changes(self.db, self.bc, "99"), [])
        self.assertEqual(self.count("bc_pending_changes"), 3)

    def test_lsd03_bad_input_raises_and_stores_nothing(self):
        bad_cases = [
            dict(change="deleted"),
            dict(cite="2099-99"),
            dict(cite="99-99-31"),
            dict(rule="someday"),
            dict(rule="2099-13-01"),
            dict(doc=self.fed),
            dict(url="http://www.bclaws.gov.bc.ca/tlc"),
            dict(url="https://example.com/tlc"),
            dict(section=" "),
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    self.pending(**kwargs)
        self.assertEqual(self.count("bc_pending_changes"), 0)

    # LS-D04 ---------------------------------------------------------------

    def test_lsd04_bc_notice_has_statement_and_currency(self):
        self.currency("2026-10-27")
        notice = oracle.source_notice_for(self.db, self.bc)
        self.assertEqual(notice, oracle.BC_KPL_STATEMENT + "\nCurrent to 2026-10-27 (from BC Laws).")
        self.assertNotIn(oracle.BC_LAW_CREDIT, notice)
        self.assertNotIn("Contains public sector Data", notice)

    def test_lsd04_pending_change_adds_the_warning_line(self):
        self.currency("2026-10-27")
        self.pending()
        lines = oracle.source_notice_for(self.db, self.bc).split("\n")
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[2], "Changes to this law have been passed but are not yet in force. "
                                   "See the Table of Legislative Changes.")

    def test_lsd04_stale_line_appears_after_200_days_only(self):
        self.currency("2026-01-01", today="2026-01-01")
        stale = "This copy may be out of date. Check BC Laws for a newer version."
        at_200 = oracle.source_notice_for(self.db, self.bc, today="2026-07-20")
        at_201 = oracle.source_notice_for(self.db, self.bc, today="2026-07-21")
        self.assertNotIn(stale, at_200)
        self.assertEqual(at_201.split("\n")[2], stale)

    def test_lsd04_no_currency_recorded_says_so(self):
        notice = oracle.source_notice_for(self.db, self.bc, today="2026-11-04")
        self.assertEqual(notice.split("\n")[1], "Currency date not recorded. Check BC Laws before relying on this text.")
        self.assertEqual(len(notice.split("\n")), 2)

    def test_lsd04_other_documents_and_bad_input_follow_the_old_rule(self):
        for doc in (self.fed, "OWN-SYNTH-1"):
            self.assertEqual(oracle.source_notice_for(self.db, doc), oracle._source_notice_for_lsc(self.db, doc))
        self.assertEqual(oracle.source_notice_for(self.db, "OWN-SYNTH-1"), "Your own document")
        with self.assertRaises(ValueError):
            oracle.source_notice_for(self.db, "NOT-LOCKED-SYNTH")
        with self.assertRaises(ValueError):
            oracle.source_notice_for(self.db, self.bc, today="yesterday")

    # LS-D05 ---------------------------------------------------------------

    def record(self, **changes):
        rec = {"licence_version": "1.1", "checked_on": "2026-10-25", "checked_by": "Jane Roe",
               "statement_sha256": oracle.BC_KPL_STATEMENT_SHA256}
        rec.update(changes)
        return rec

    def test_lsd05_correct_recent_record_passes(self):
        self.assertEqual(oracle.check_bc_licence_release(self.record(checked_on="2026-10-25"), "2026-11-04"),
                         {"status": "PASS", "reasons": []})
        self.assertEqual(oracle.check_bc_licence_release(self.record(checked_on="2026-10-05"), "2026-11-04")["status"], "PASS")

    def test_lsd05_each_problem_fails_with_its_reason(self):
        today = "2026-11-04"
        cases = {
            "licence may have changed": self.record(licence_version="1.2"),
            "fingerprint": self.record(statement_sha256="0" * 64),
            "more than 30 days": self.record(checked_on="2026-10-04"),
            "future": self.record(checked_on="2026-11-05"),
            "who checked": self.record(checked_by=""),
        }
        for fragment, rec in cases.items():
            with self.subTest(fragment=fragment):
                result = oracle.check_bc_licence_release(rec, today)
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(len(result["reasons"]), 1)
                self.assertIn(fragment, result["reasons"][0])
        for field in ("licence_version", "checked_on", "checked_by", "statement_sha256"):
            rec = self.record()
            del rec[field]
            with self.subTest(missing=field):
                self.assertEqual(oracle.check_bc_licence_release(rec, today)["status"], "FAIL")

    def test_lsd05_several_problems_give_several_reasons(self):
        rec = self.record(licence_version="2.0", statement_sha256="bad", checked_on="2026-01-01", checked_by=" ")
        result = oracle.check_bc_licence_release(rec, "2026-11-04")
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(len(result["reasons"]), 4)
        self.assertEqual(oracle.check_bc_licence_release("not a dict", "2026-11-04")["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
