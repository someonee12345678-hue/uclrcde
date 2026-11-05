"""Synthetic offline tests for Batch LS-E (document cards).

Made-up data only. No network. Run from code/ with python3 test_uclrcde_cards.py.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_cards as cards
import uclrcde_core as core

MATTER = "MATTER-SYNTH-0001"
TYPES = ["affidavit", "notice_of_hearing", "letter"]

AFFIDAVIT = (
    "AFFIDAVIT #1 OF JANE ROE (made-up)\n"
    "1. I am the applicant in this made-up matter.\n"
    "2. I rented the made-up unit on 3 occasions and paid $3,000 as a deposit.\n"
    "3. A true copy of the made-up lease is Exhibit A to this affidavit.\n"
    "4. I sent the made-up letter marked Exhibit B to John Doe.\n\f"
    "5. John Doe replied. The made-up reply is Exhibit C.\n"
    "6. Nothing else happened that month.\n"
    "7. I asked again, and Exhibit A shows the rent.\n"
    "8. I swear this made-up affidavit is true.\n"
)


class UclrcdeBatchLSETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: CARD = CUSTODY -> seal")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lse_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        self.lock("DOC-AFF-1", AFFIDAVIT)

    def tearDown(self):
        self.temp.cleanup()

    def lock(self, doc_id, text, matter=MATTER):
        core.ingest_and_lock_legal_source_document(self.db, matter, doc_id, "Made-up document", text, "OWN_CASE")

    def card(self, **changes):
        base = {
            "doc_id": "DOC-AFF-1", "matter_id": MATTER, "doc_type": "affidavit",
            "court": "Made-Up Supreme Court Registry", "jurisdiction": "BC",
            "author_or_deponent": "Jane Roe", "date_signed": "2026-03-01",
            "date_received": "2026-03-05", "source": "me", "text_status": "typed", "pages": 2,
        }
        base.update(changes)
        return base

    def make(self, **changes):
        return cards.create_document_card(self.db, self.card(**changes), TYPES)

    def make_notice(self, doc_id="DOC-NOH-1"):
        self.lock(doc_id, "Made-up notice of hearing text.")
        return self.make(doc_id=doc_id, doc_type="notice_of_hearing", author_or_deponent="Made-Up Registry")

    def count(self, table):
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    def refused(self, code, func, *args, **kwargs):
        with self.assertRaises(ValueError) as ctx:
            func(*args, **kwargs)
        self.assertTrue(str(ctx.exception).startswith(code + ":"), str(ctx.exception))

    # LS-E01
    def test_lse01_card_is_sealed_with_the_document_fingerprint(self):
        out = self.make()
        self.assertEqual(out["status"], "SEALED")
        self.assertEqual(out["card_id"], "CARD:DOC-AFF-1")
        self.assertEqual(out["sha256_at_receipt"], core._sha256_text(AFFIDAVIT))
        self.assertEqual(out["private_flag"], 1)
        self.assertEqual(self.count("document_cards"), 1)

    def test_lse01_same_card_again_and_unsigned_document(self):
        self.make()
        again = self.make()
        self.assertEqual(again["status"], "ALREADY_CARDED")
        self.assertEqual(self.count("document_cards"), 1)
        self.lock("DOC-LET-1", "Made-up letter.")
        unsigned = self.make(doc_id="DOC-LET-1", doc_type="letter", date_signed=None, source="other_side")
        self.assertIsNone(unsigned["date_signed"])

    def test_lse01_different_card_for_same_document_is_refused(self):
        self.make()
        self.refused("CARD_EXISTS", self.make, pages=3)
        self.assertEqual(cards.verify_document_custody(self.db, "CARD:DOC-AFF-1", AFFIDAVIT)["status"], "CUSTODY_OK")
        conn = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(conn.execute("SELECT pages FROM document_cards").fetchone()[0], 2)
        finally:
            conn.close()

    def test_lse01_each_bad_field_is_refused_with_its_code(self):
        cases = [
            ("MISSING_REQUIRED_FIELD", {"court": ""}),
            ("MISSING_REQUIRED_FIELD", {"author_or_deponent": "   "}),
            ("INVALID_DOC_TYPE", {"doc_type": "diary"}),
            ("INVALID_ENUM", {"source": "neighbour"}),
            ("INVALID_ENUM", {"text_status": "fax"}),
            ("INVALID_ISO_DATE", {"date_received": "2026-02-30"}),
            ("INVALID_ISO_DATE", {"date_signed": "01/03/2026"}),
            ("INVALID_PAGES", {"pages": 0}),
            ("INVALID_PAGES", {"pages": True}),
            ("INVALID_PAGES", {"pages": "2"}),
            ("UNKNOWN_MATTER", {"matter_id": "MATTER-NOPE"}),
            ("DOC_NOT_LOCKED", {"doc_id": "DOC-MISSING"}),
        ]
        for code, change in cases:
            with self.subTest(change=change):
                self.refused(code, self.make, **change)
        missing = self.card()
        del missing["pages"]
        self.refused("MISSING_REQUIRED_FIELD", cards.create_document_card, self.db, missing, TYPES)
        self.refused("MISSING_REQUIRED_FIELD", cards.create_document_card, self.db, "not a dict", TYPES)
        for bad in (None, [], ["affidavit", ""], "affidavit", [3]):
            with self.subTest(allowed=bad):
                self.refused("INVALID_DOC_TYPE", cards.create_document_card, self.db, self.card(), bad)
        self.assertEqual(self.count("document_cards"), 0)

    def test_lse01_document_of_another_matter_or_with_broken_seal_is_refused(self):
        core.init_uclrcde_db_and_register_matter(self.db, "MATTER-SYNTH-0002", "Other (made-up)", "BC", "Provincial Court", "RESPONDENT")
        self.lock("DOC-OTHER", "Made-up other text.", matter="MATTER-SYNTH-0002")
        self.refused("DOC_NOT_LOCKED", self.make, doc_id="DOC-OTHER")
        conn = sqlite3.connect(str(self.db))
        try:
            with conn:
                conn.execute("UPDATE source_documents SET raw_text = 'tampered' WHERE doc_id = 'DOC-AFF-1'")
        finally:
            conn.close()
        self.refused("DOC_NOT_LOCKED", self.make)

    # LS-E02
    def test_lse02_original_is_ok_and_one_changed_character_is_a_mismatch(self):
        card = self.make()
        ok = cards.verify_document_custody(self.db, card["card_id"], AFFIDAVIT)
        self.assertEqual(ok["status"], "CUSTODY_OK")
        self.assertEqual(ok["candidate_sha256"], ok["sha256_at_receipt"])
        bad = cards.verify_document_custody(self.db, card["card_id"], AFFIDAVIT.replace("JANE", "JAME", 1))
        self.assertEqual(bad["status"], "CUSTODY_MISMATCH")
        self.assertNotEqual(bad["candidate_sha256"], bad["sha256_at_receipt"])
        self.assertEqual(cards.verify_document_custody(self.db, card["card_id"], AFFIDAVIT + " ")["status"], "CUSTODY_MISMATCH")
        self.assertEqual(self.count("custody_checks"), 3)
        conn = sqlite3.connect(str(self.db))
        try:
            columns = [r[1] for r in conn.execute("PRAGMA table_info(custody_checks)")]
        finally:
            conn.close()
        self.assertEqual(columns, ["id", "card_id", "candidate_sha256", "status", "checked_at"])
        self.assertEqual(self.make()["status"], "ALREADY_CARDED")

    def test_lse02_bad_input_is_refused(self):
        card = self.make()
        self.refused("INVALID_CARD_ID", cards.verify_document_custody, self.db, "", "x")
        self.refused("INVALID_CARD_ID", cards.verify_document_custody, self.db, None, "x")
        self.refused("CARD_NOT_FOUND", cards.verify_document_custody, self.db, "CARD:NOPE", "x")
        self.refused("INVALID_TEXT_INPUT", cards.verify_document_custody, self.db, card["card_id"], 123)
        self.refused("INVALID_TEXT_INPUT", cards.verify_document_custody, self.db, card["card_id"], None)
        self.assertEqual(self.count("custody_checks"), 0)

    # LS-E03
    def test_lse03_eight_paragraphs_get_pages_offsets_and_pinpoints(self):
        card = self.make()
        out = cards.index_paragraph_anchors(self.db, card["card_id"], "Affidavit #1 of Jane Roe", {"A": "EXH-A-1", "B": "EXH-B-1", "C": "EXH-C-1"})
        self.assertEqual(out["status"], "INDEXED")
        anchors = out["anchors"]
        self.assertEqual([a["para_num"] for a in anchors], list(range(1, 9)))
        self.assertEqual([a["page_num"] for a in anchors], [1, 1, 1, 1, 2, 2, 2, 2])
        self.assertEqual(anchors[4]["pinpoint"], "Affidavit #1 of Jane Roe, para 5")
        self.assertEqual(anchors[4]["anchor_id"], "CARD:DOC-AFF-1:para5")
        for a in anchors:
            self.assertTrue(AFFIDAVIT[a["char_offset"]:].startswith(f"{a['para_num']}. "))
            self.assertEqual(a["snippet"], AFFIDAVIT[a["char_offset"]:a["char_offset"] + 80])
        self.assertEqual(anchors[0]["end_offset"], anchors[1]["char_offset"])
        self.assertEqual(anchors[7]["end_offset"], len(AFFIDAVIT))
        self.assertEqual(self.count("paragraph_anchors"), 8)

    def test_lse03_numbers_inside_sentences_are_not_paragraphs(self):
        text = "1. First, on 3 occasions I paid $3,000.\n2. Second.\n   3. Third, indented.\n3 occasions and 4 more.\n"
        self.lock("DOC-LET-1", text)
        card = self.make(doc_id="DOC-LET-1", doc_type="letter")
        out = cards.index_paragraph_anchors(self.db, card["card_id"], "Letter", {})
        self.assertEqual([a["para_num"] for a in out["anchors"]], [1, 2, 3])
        self.assertEqual(out["status"], "INDEXED")

    def test_lse03_exhibits_link_to_stamps_and_unstamped_ones_need_a_person(self):
        card = self.make()
        out = cards.index_paragraph_anchors(self.db, card["card_id"], "Affidavit #1 of Jane Roe", {"A": "EXH-A-1", "B": "EXH-B-1"})
        self.assertEqual(out["status"], "NEEDS_A_PERSON")
        self.assertEqual(out["unstamped_exhibits"], ["C"])
        by_num = {a["para_num"]: a for a in out["anchors"]}
        self.assertEqual(by_num[3]["exhibits"], [{"exhibit_letter": "A", "exhibit_id": "EXH-A-1"}])
        self.assertEqual(by_num[5]["exhibits"], [{"exhibit_letter": "C", "exhibit_id": ""}])
        self.assertEqual(self.count("anchor_exhibits"), 4)

    def test_lse03_repeat_returns_stored_anchors_and_changes_nothing(self):
        card = self.make()
        first = cards.index_paragraph_anchors(self.db, card["card_id"], "Affidavit #1 of Jane Roe", {"A": "EXH-A-1"})
        again = cards.index_paragraph_anchors(self.db, card["card_id"], "A different label", {})
        self.assertEqual(again["status"], "ALREADY_INDEXED")
        self.assertEqual(again["anchors"], first["anchors"])
        self.assertEqual(again["unstamped_exhibits"], ["B", "C"])
        self.assertEqual(self.count("paragraph_anchors"), 8)

    def test_lse03_bad_input_is_refused(self):
        card = self.make()
        cid = card["card_id"]
        self.refused("CARD_NOT_FOUND", cards.index_paragraph_anchors, self.db, "CARD:NOPE", "L", {})
        for label in ("", "  ", None, 5):
            self.refused("INVALID_DOC_LABEL", cards.index_paragraph_anchors, self.db, cid, label, {})
        for stamps in (None, [], {"A": ""}, {"": "x"}, {"A": 1}):
            self.refused("INVALID_EXHIBIT_STAMPS", cards.index_paragraph_anchors, self.db, cid, "L", stamps)
        self.lock("DOC-LET-1", "A made-up letter with no numbered paragraphs, only 3 occasions.")
        self.lock("DOC-LET-2", "1. One.\n2. Two.\n1. One again.\n")
        none = self.make(doc_id="DOC-LET-1", doc_type="letter")
        dup = self.make(doc_id="DOC-LET-2", doc_type="letter")
        self.refused("NO_PARAGRAPHS_FOUND", cards.index_paragraph_anchors, self.db, none["card_id"], "L", {})
        self.refused("DUPLICATE_PARAGRAPH_NUMBER", cards.index_paragraph_anchors, self.db, dup["card_id"], "L", {})
        self.assertEqual(self.count("paragraph_anchors"), 0)

    # LS-E04
    def hearing(self, **changes):
        base = {"hearing_date": "2026-12-01", "hearing_time": "09:30", "place": "Made-Up Courtroom 1",
                "relief_sought": "Made-up order about the made-up deposit", "prepared_by": "Jane Roe"}
        base.update(changes)
        return base

    def test_lse04_made_up_notice_is_recorded_once(self):
        card = self.make_notice()
        out = cards.record_notice_of_hearing(self.db, card["card_id"], self.hearing())
        self.assertEqual(out["status"], "RECORDED")
        self.assertEqual(out["hearing_time"], "09:30")
        self.assertEqual(self.count("hearing_notices"), 1)
        self.refused("ALREADY_RECORDED", cards.record_notice_of_hearing, self.db, card["card_id"], self.hearing(place="Elsewhere"))
        conn = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(conn.execute("SELECT place FROM hearing_notices").fetchone()[0], "Made-Up Courtroom 1")
        finally:
            conn.close()
        self.assertEqual(cards.record_notice_of_hearing(self.db, self.make_notice("DOC-NOH-2")["card_id"], self.hearing(hearing_time="00:00"))["status"], "RECORDED")

    def test_lse04_bad_input_is_refused(self):
        card = self.make_notice()
        cid = card["card_id"]
        wrong = self.make()
        self.refused("NOT_A_HEARING_NOTICE", cards.record_notice_of_hearing, self.db, wrong["card_id"], self.hearing())
        self.refused("CARD_NOT_FOUND", cards.record_notice_of_hearing, self.db, "CARD:NOPE", self.hearing())
        for field in ("hearing_date", "hearing_time", "place", "relief_sought", "prepared_by"):
            missing = self.hearing()
            del missing[field]
            with self.subTest(missing=field):
                self.refused("MISSING_HEARING_FIELD", cards.record_notice_of_hearing, self.db, cid, missing)
        self.refused("MISSING_HEARING_FIELD", cards.record_notice_of_hearing, self.db, cid, self.hearing(place=" "))
        self.refused("MISSING_HEARING_FIELD", cards.record_notice_of_hearing, self.db, cid, "nope")
        self.refused("INVALID_DATETIME", cards.record_notice_of_hearing, self.db, cid, self.hearing(hearing_date="2026-02-30"))
        for bad_time in ("25:00", "9:30", "12:60", "24:00", 930):
            with self.subTest(time=bad_time):
                self.refused("INVALID_DATETIME", cards.record_notice_of_hearing, self.db, cid, self.hearing(hearing_time=bad_time))
        self.assertEqual(self.count("hearing_notices"), 0)

    # LS-E05
    def test_lse05_local_destinations_return_the_summary(self):
        card = self.make()
        for kind in ("local_screen", "local_sqlite"):
            out = cards.guard_card_destination(self.db, card["card_id"], kind)
            self.assertEqual(out["status"], "LOCAL_OK")
            self.assertEqual(out["sha256_at_receipt"], card["sha256_at_receipt"])
            self.assertEqual(out["author_or_deponent"], "Jane Roe")
            self.assertEqual(out["pages"], 2)
            self.assertNotIn("court", out)
        self.assertEqual(self.count("card_destination_refusals"), 0)

    def test_lse05_off_phone_destinations_are_refused_and_logged(self):
        card = self.make()
        for kind in ("network", "cloud", "email", "external_ai", "Local_Screen"):
            with self.subTest(kind=kind):
                out = cards.guard_card_destination(self.db, card["card_id"], kind)
                self.assertEqual(out, {"card_id": card["card_id"], "destination_kind": kind, "status": "CASE_FILE_OFF_PHONE_REFUSED"})
        self.assertEqual(self.count("card_destination_refusals"), 5)
        conn = sqlite3.connect(str(self.db))
        try:
            columns = [r[1] for r in conn.execute("PRAGMA table_info(card_destination_refusals)")]
            row = conn.execute("SELECT sha256_at_receipt FROM card_destination_refusals").fetchone()
        finally:
            conn.close()
        self.assertEqual(columns, ["id", "card_id", "destination_kind", "sha256_at_receipt", "refused_at"])
        self.assertEqual(row[0], card["sha256_at_receipt"])

    def test_lse05_bad_input_is_refused(self):
        card = self.make()
        self.refused("CARD_NOT_FOUND", cards.guard_card_destination, self.db, "CARD:NOPE", "local_screen")
        for bad in ("", "  ", None, 7):
            self.refused("INVALID_DESTINATION", cards.guard_card_destination, self.db, card["card_id"], bad)
        self.assertEqual(self.count("card_destination_refusals"), 0)


if __name__ == "__main__":
    unittest.main()
