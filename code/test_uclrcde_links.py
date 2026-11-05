"""Synthetic offline tests for Batch LS-G (case links and the BC licence statement check).

Made-up data only. No network. Run from code/ with python3 test_uclrcde_links.py.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_cards as cards
import uclrcde_core as core
import uclrcde_evidence as ev
import uclrcde_oracle as oracle

MATTER = "MATTER-SYNTH-0001"
OTHER = "MATTER-SYNTH-0002"
TYPES = ["Form 1", "Form 2", "Form 3"]
HEADER = "from,link,to,rule,exact_words,checked_by,checked_on\n"
GOOD_CSV = (
    HEADER
    + "Form 2,responds to,Form 1,made-up rule,made-up words,JR,2026-03-01\n"
    + "Form 3,supports,Form 2,made-up rule,made-up words,,\n"
)


class UclrcdeBatchLSGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: LINKS = HISTORY -> ledger")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsg_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        for m in (MATTER, OTHER):
            core.init_uclrcde_db_and_register_matter(self.db, m, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")

    def tearDown(self):
        self.temp.cleanup()

    def card(self, doc_id, doc_type, received, matter=MATTER, text=None):
        core.ingest_and_lock_legal_source_document(
            self.db, matter, doc_id, "Made-up document", text or f"Made-up text of {doc_id}.", "OWN_CASE")
        return cards.create_document_card(self.db, {
            "doc_id": doc_id, "matter_id": matter, "doc_type": doc_type, "court": "Made-Up Registry",
            "jurisdiction": "BC", "author_or_deponent": "Jane Roe", "date_signed": "2026-03-01",
            "date_received": received, "source": "me", "text_status": "typed", "pages": 1,
        }, TYPES)["card_id"]

    def reviewed(self):
        return ev.load_reviewed_link_table_csv(GOOD_CSV)["reviewed_rows"]

    def refused(self, code, fn, *args):
        with self.assertRaises(ValueError) as ctx:
            fn(*args)
        self.assertTrue(str(ctx.exception).startswith(code), str(ctx.exception))
        return str(ctx.exception)

    def count(self, table):
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    # LS-G01
    def test_lsg01_load_reviewed_link_table_csv_splits_reviewed_and_unreviewed(self):
        out = ev.load_reviewed_link_table_csv(GOOD_CSV)
        self.assertEqual(out["status"], "LOADED")
        self.assertEqual([r["row_number"] for r in out["reviewed_rows"]], [2])
        self.assertEqual(out["reviewed_rows"][0]["checked_by"], "JR")
        self.assertEqual([r["from"] for r in out["not_reviewed_yet"]], ["Form 3"])
        self.assertEqual(out["not_reviewed_yet"][0]["review_status"], "not reviewed yet")

    def test_lsg01_load_reviewed_link_table_csv_refuses_bad_link_word(self):
        bad = HEADER + "Form 2,responds to,Form 1,r,w,JR,2026-03-01\nForm 2,cites,Form 1,r,w,JR,2026-03-01\n"
        self.assertIn("row 3", self.refused("INVALID_LINK_WORD", ev.load_reviewed_link_table_csv, bad))
        self.refused("INVALID_CSV_HEADER", ev.load_reviewed_link_table_csv, "from,to\n")
        self.refused("INVALID_CSV_HEADER", ev.load_reviewed_link_table_csv, "")
        self.refused("INVALID_CSV_HEADER", ev.load_reviewed_link_table_csv, None)
        self.assertIn("row 2", self.refused("INVALID_COLUMN_COUNT", ev.load_reviewed_link_table_csv, HEADER + "a,supports,b\n"))
        self.assertIn("row 2", self.refused("INVALID_DATE", ev.load_reviewed_link_table_csv, HEADER + "a,supports,b,r,w,JR,03/01/2026\n"))

    # LS-G02
    def test_lsg02_suggest_procedural_document_links_newest_first(self):
        old = self.card("DOC-F1A", "Form 1", "2026-03-01")
        new = self.card("DOC-F1B", "Form 1", "2026-03-09")
        self.card("DOC-X", "Form 1", "2026-03-20", matter=OTHER)
        reply = self.card("DOC-F2", "Form 2", "2026-03-15")
        out = ev.suggest_procedural_document_links(self.db, MATTER, reply, self.reviewed())
        self.assertEqual([s["to_card_id"] for s in out["suggestions"]], [new, old])
        self.assertTrue(all(s["status"] == "UNVERIFIED" and s["action"] == "suggest" for s in out["suggestions"]))
        self.assertEqual(out["suggestions"][0]["source_note"], "link table row 2, reviewed by JR")
        again = ev.suggest_procedural_document_links(self.db, MATTER, reply, self.reviewed())
        self.assertEqual(again["suggestions"], [])
        self.assertEqual(self.count("case_link_history"), 2)

    def test_lsg02_suggest_procedural_document_links_refuses_unreviewed_row(self):
        reply = self.card("DOC-F2", "Form 2", "2026-03-15")
        rows = ev.load_reviewed_link_table_csv(GOOD_CSV)
        self.refused("UNREVIEWED_RULE_ROW", ev.suggest_procedural_document_links, self.db, MATTER, reply, rows["not_reviewed_yet"])
        self.refused("CARD_NOT_FOUND", ev.suggest_procedural_document_links, self.db, MATTER, "CARD:NONE", rows["reviewed_rows"])
        self.refused("INVALID_MATTER_ID", ev.suggest_procedural_document_links, self.db, "MATTER-NONE", reply, rows["reviewed_rows"])
        self.assertEqual(self.count("case_link_history"), 0)

    # LS-G03
    def test_lsg03_handle_amended_document_links_marks_replaced_and_suggests(self):
        f1 = self.card("DOC-F1", "Form 1", "2026-03-01")
        old = self.card("DOC-F2A", "Form 2", "2026-03-05")
        new = self.card("DOC-F2B", "Form 2", "2026-03-20")
        added = ev.edit_case_link_append_only(self.db, {
            "action": "add", "matter_id": MATTER, "from_card_id": old, "link_word": "responds to",
            "to_card_id": f1, "initials": "JR", "action_date": "2026-03-06"})
        ev.edit_case_link_append_only(self.db, {
            "action": "confirm", "matter_id": MATTER, "replaces_row_id": added["row_id"],
            "initials": "JR", "action_date": "2026-03-07"})
        out = ev.handle_amended_document_links(self.db, MATTER, new, old, "JR", "2026-03-21")
        self.assertEqual(out["prior_version_status"], "replaced")
        self.assertEqual([(s["from_card_id"], s["to_card_id"], s["status"]) for s in out["suggested_links"]],
                         [(new, f1, "UNVERIFIED")])
        conn = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(conn.execute("SELECT version_status, replaced_by FROM document_card_versions").fetchall(),
                             [("replaced", new)])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM document_cards WHERE card_id = ?", (old,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM case_link_history WHERE link_word = 'amends' AND status = 'CONFIRMED'").fetchone()[0], 1)
        finally:
            conn.close()
        ev.handle_amended_document_links(self.db, MATTER, new, old, "JR", "2026-03-21")
        self.assertEqual(self.count("document_card_versions"), 1)

    def test_lsg03_handle_amended_document_links_refuses_matter_mismatch(self):
        a = self.card("DOC-A", "Form 2", "2026-03-05")
        b = self.card("DOC-B", "Form 2", "2026-03-06", matter=OTHER)
        self.refused("MATTER_MISMATCH", ev.handle_amended_document_links, self.db, MATTER, a, b, "JR", "2026-03-21")
        self.refused("CARD_NOT_FOUND", ev.handle_amended_document_links, self.db, MATTER, a, "CARD:NONE", "JR", "2026-03-21")
        c = self.card("DOC-C", "Form 2", "2026-03-07")
        self.refused("MISSING_INITIALS", ev.handle_amended_document_links, self.db, MATTER, a, c, " ", "2026-03-21")
        self.refused("INVALID_ISO_DATE", ev.handle_amended_document_links, self.db, MATTER, a, c, "JR", "21/03/2026")
        self.assertEqual(self.count("document_card_versions"), 0)

    # LS-G04
    def edit(self, **changes):
        base = {"matter_id": MATTER, "initials": "JR", "action_date": "2026-03-10"}
        base.update(changes)
        return ev.edit_case_link_append_only(self.db, base)

    def test_lsg04_edit_case_link_append_only_preserves_history(self):
        f1 = self.card("DOC-F1", "Form 1", "2026-03-01")
        f2 = self.card("DOC-F2", "Form 2", "2026-03-05")
        first = self.edit(action="add", from_card_id=f2, link_word="supports", to_card_id=f1, pinpoint="para 1")
        self.assertEqual(first["link_status"], "UNVERIFIED")
        second = self.edit(action="edit", replaces_row_id=first["row_id"], link_word="responds to")
        third = self.edit(action="confirm", replaces_row_id=second["row_id"])
        self.assertEqual(third["link_status"], "CONFIRMED")
        self.assertEqual([h["link_word"] for h in third["history"]], ["supports", "responds to", "responds to"])
        self.assertEqual([h["replaces_row_id"] for h in third["history"]], [None, first["row_id"], second["row_id"]])
        self.assertEqual(len(third["active"]), 1)
        self.assertEqual(third["active"][0]["status"], "CONFIRMED")
        retired = self.edit(action="retire", replaces_row_id=third["row_id"])
        self.assertEqual(retired["active"][0]["status"], "RETIRED")
        self.assertEqual(self.count("case_link_history"), 4)
        for code, change in (
            ("INVALID_LINK_WORD", {"action": "add", "from_card_id": f2, "link_word": "cites", "to_card_id": f1}),
            ("INVALID_AUDIT_METADATA", {"action": "add", "from_card_id": f2, "link_word": "supports", "to_card_id": f1, "initials": ""}),
            ("INVALID_AUDIT_METADATA", {"action": "add", "from_card_id": f2, "link_word": "supports", "to_card_id": f1, "action_date": "March 10"}),
            ("PRIOR_ROW_NOT_FOUND", {"action": "edit", "replaces_row_id": 999, "link_word": "supports"}),
            ("INVALID_ACTION", {"action": "delete"}),
            ("CARD_NOT_FOUND", {"action": "add", "from_card_id": "CARD:NONE", "link_word": "supports", "to_card_id": f1}),
        ):
            self.refused(code, lambda: self.edit(**change))
        self.assertEqual(self.count("case_link_history"), 4)

    def test_lsg04_edit_case_link_append_only_flags_fingerprint_change(self):
        f1 = self.card("DOC-F1", "Form 1", "2026-03-01", text="Made-up original text.")
        f2 = self.card("DOC-F2", "Form 2", "2026-03-05")
        added = self.edit(action="add", from_card_id=f2, link_word="responds to", to_card_id=f1)
        cards.verify_document_custody(self.db, f1, "Made-up changed text.")
        out = self.edit(action="confirm", replaces_row_id=added["row_id"])
        self.assertEqual(out["link_status"], "CHECK_AGAIN")
        other = self.edit(action="add", from_card_id=f1, link_word="results in", to_card_id=f2)
        self.assertEqual(self.edit(action="confirm", replaces_row_id=other["row_id"])["link_status"], "CHECK_AGAIN")
        cards.verify_document_custody(self.db, f1, "Made-up original text.")
        again = self.edit(action="confirm", replaces_row_id=added["row_id"])
        self.assertEqual(again["link_status"], "CONFIRMED")

    # LS-G05
    def test_lsg05_check_kpl_statement_accepts_exact_and_reports_curly(self):
        ok = ev.check_kpl_statement(oracle.BC_KPL_STATEMENT)
        self.assertEqual((ok["status"], ok["sha256"]), ("VERBATIM_OK", oracle.BC_KPL_STATEMENT_SHA256))
        curly = ev.check_kpl_statement(oracle.BC_KPL_STATEMENT.replace("King's", "King’s"))
        self.assertEqual((curly["status"], curly["differences"]), ("NOT_VERBATIM", ["CURLY_APOSTROPHE"]))
        text = oracle.BC_KPL_STATEMENT
        many = ev.check_kpl_statement(text.replace("–", "-").replace("http://", "https://").replace(" and this", "  and this"))
        self.assertEqual(many["differences"], ["EXTRA_WHITESPACE", "HTTPS_FIRST_ADDRESS", "HYPHEN_NOT_EN_DASH"])

    def test_lsg05_check_kpl_statement_refuses_altered_words(self):
        altered = ev.check_kpl_statement(oracle.BC_KPL_STATEMENT.replace("NOT AN OFFICIAL", "AN OFFICIAL"))
        self.assertEqual((altered["status"], altered["differences"]), ("NOT_VERBATIM", ["OTHER_WORDING"]))
        self.assertNotEqual(altered["sha256"], oracle.BC_KPL_STATEMENT_SHA256)
        for bad in ("", "   ", None, 5, b"bytes"):
            self.refused("INVALID_TEXT_INPUT", ev.check_kpl_statement, bad)


if __name__ == "__main__":
    unittest.main()
