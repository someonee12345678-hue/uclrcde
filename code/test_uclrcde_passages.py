"""Synthetic offline tests + the keep-only-if-it-wins evaluation for B22
passage retrieval (apccs #595).

Made-up data only. The evaluation prints both scores (today's
search_locked_documents vs the new passage search) on the extended gold
set and on 20 new questions whose answers sit inside long documents.
"""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_gold_set as gold
import uclrcde_passages as psg
import uclrcde_sources as sources

MATTER = "MATTER-SYNTH-0001"

FILLER = ("The registry keeps a copy of every form. The clerk stamps the cover page. "
          "Parties must keep their own records. The office opens on weekdays. "
          "A notice may be sent by mail or by hand. Keep proof of every step. ")

LONG_DOCS = {
    "LONG-1": [
        ("1", "Applications start at the registry counter."), ("2", FILLER),
        ("3", "A widget inspection must be booked within 9 days of the first notice."),
        ("4", FILLER), ("5", "The hearing fee is forty dollars and is paid at the counter."),
        ("6", FILLER), ("7", "A party may ask for an interpreter at no cost."),
        ("8", FILLER), ("9", "Adjournments need the other side's consent in writing."),
        ("10", FILLER), ("11", "The decision is mailed within 30 days of the hearing."),
        ("12", FILLER),
    ],
    "LONG-2": [
        ("1", "Appeals are filed on the blue form."), ("2", FILLER),
        ("3", "The appeal window closes 21 days after the decision letter is posted."),
        ("4", FILLER), ("5", "A transcript of the hearing costs twelve dollars per page."),
        ("6", FILLER), ("7", "New evidence needs permission from the panel before it is filed."),
        ("8", FILLER), ("9", "The panel sits in the harbour city on Tuesdays."),
        ("10", FILLER), ("11", "A withdrawn appeal must be confirmed by letter."),
        ("12", FILLER),
    ],
    "LONG-3": [
        ("1", "Rent deposits are recorded on the ledger card."), ("2", FILLER),
        ("3", "The landlord must return the deposit within 15 days of the keys being returned."),
        ("4", FILLER), ("5", "Interest on a deposit is calculated at two percent per year."),
        ("6", FILLER), ("7", "A damage claim must list each item with its cost."),
        ("8", FILLER), ("9", "Photographs of the unit should be taken on the first day."),
        ("10", FILLER), ("11", "The ledger card is signed by both parties."),
        ("12", FILLER),
    ],
    "LONG-4": [
        ("1", "Ferry permits are renewed at the dock office."), ("2", FILLER),
        ("3", "A mooring permit expires on the last day of March each year."),
        ("4", FILLER), ("5", "Life jackets are inspected every spring by the harbour master."),
        ("6", FILLER), ("7", "A lost permit is replaced for a five dollar fee."),
        ("8", FILLER), ("9", "Night sailing requires a working lantern on the stern."),
        ("10", FILLER), ("11", "The waiting list is posted on the dock notice board."),
        ("12", FILLER),
    ],
}

# (question, phrase handed to today's exact-phrase search, expected doc, expected section)
NEW_QUESTIONS = [
    ("How soon must I book the widget inspection?", "book the widget inspection", "LONG-1", "3"),
    ("What does the hearing fee cost?", "hearing fee cost", "LONG-1", "5"),
    ("Can I get an interpreter for free?", "interpreter for free", "LONG-1", "7"),
    ("Do I need written consent to adjourn?", "consent to adjourn", "LONG-1", "9"),
    ("When is the decision mailed after the hearing?", "decision mailed after", "LONG-1", "11"),
    ("How long do I have to appeal after the letter?", "appeal after the letter", "LONG-2", "3"),
    ("What is the price of a transcript page?", "price of a transcript", "LONG-2", "5"),
    ("Must the panel allow new evidence first?", "panel allow new evidence", "LONG-2", "7"),
    ("Which day does the panel sit in the harbour city?", "panel sit in the harbour", "LONG-2", "9"),
    ("How is a withdrawn appeal confirmed?", "withdrawn appeal confirmed", "LONG-2", "11"),
    ("When must the landlord give the deposit back?", "landlord give the deposit", "LONG-3", "3"),
    ("How much interest is paid on a deposit?", "interest is paid on", "LONG-3", "5"),
    ("What must a damage claim list?", "damage claim list", "LONG-3", "7"),
    ("When should photographs of the unit be taken?", "photographs of the unit be taken", "LONG-3", "9"),
    ("Who signs the ledger card?", "signs the ledger card", "LONG-3", "11"),
    ("When does a mooring permit expire?", "mooring permit expire", "LONG-4", "3"),
    ("Who inspects the life jackets each spring?", "inspects the life jackets", "LONG-4", "5"),
    ("What does a replacement permit cost?", "replacement permit cost", "LONG-4", "7"),
    ("What must a night sailing boat carry on the stern?", "night sailing boat carry", "LONG-4", "9"),
    ("Where is the waiting list posted?", "waiting list is posted", "LONG-4", "11"),
]


def long_text(sections) -> str:
    return "".join(f"Rule {number}. {text}\n" for number, text in sections)


class UclrcdeB22PassageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: PASSAGES_B22 = FIND_THE_PASSAGE -> gavel")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_psg_")
        self.db = Path(self.temp.name) / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")
        for doc_id, sections in LONG_DOCS.items():
            core.ingest_and_lock_legal_source_document(
                self.db, MATTER, doc_id, f"Made-up long document {doc_id}",
                long_text(sections), "PUBLIC_LAW")
            psg.index_document(self.db, MATTER, doc_id)

    def tearDown(self):
        self.temp.cleanup()

    # -- chunking -----------------------------------------------------------
    def test_offsets_map_back_to_locked_text_exactly(self):
        text = long_text(LONG_DOCS["LONG-1"])
        for passage in psg.split_passages(text):
            chunk = text[passage["start"]:passage["end"]]
            self.assertTrue(chunk.strip())
            self.assertEqual(passage["section"].isdigit() or passage["section"] == "", True)
        result = psg.search_passages(self.db, MATTER, "widget inspection booked days")
        top = result["results"][0]
        self.assertEqual(top["doc_id"], "LONG-1")
        self.assertEqual(top["section"], "3")
        self.assertIn("widget inspection", top["text"])
        self.assertEqual(top["text"], long_text(LONG_DOCS["LONG-1"])[top["start"]:top["end"]])

    def test_passages_carry_tags(self):
        result = psg.search_passages(self.db, MATTER, "mooring permit expires March")
        top = result["results"][0]
        self.assertEqual(top["jurisdiction"], "BC")
        self.assertEqual(top["doc_type"], "PUBLIC_LAW")
        self.assertEqual(top["pinpoint"], "LONG-4 section 3")

    def test_bad_input_is_refused(self):
        for bad in ("", "  ", "!!!"):
            with self.assertRaises(ValueError):
                psg.search_passages(self.db, MATTER, bad)
        with self.assertRaises(ValueError):
            psg.index_document(self.db, MATTER, "")
        with self.assertRaises(ValueError):
            psg.index_document(self.db, MATTER, "NO-SUCH-DOC")

    # -- tamper guard ---------------------------------------------------------
    def test_tampered_document_is_never_searched(self):
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute("UPDATE source_documents SET raw_text = raw_text || ' smuggled words' "
                             "WHERE doc_id = 'LONG-4'")
        finally:
            conn.close()
        result = psg.search_passages(self.db, MATTER, "mooring permit expires March")
        self.assertNotIn("LONG-4", [row["doc_id"] for row in result["results"]])
        self.assertIn("LONG-4", result["tampered_excluded"])
        refused = psg.index_document(self.db, MATTER, "LONG-4")
        self.assertEqual(refused["status"], "REFUSED")

    # -- filters ---------------------------------------------------------------
    def test_primary_only_refuses_secondary_sources(self):
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, "NOTE-1", "Made-up private note",
            "Rule 1. The widget inspection note mentions mooring permits and deposits.\n", "OWN_CASE")
        psg.index_document(self.db, MATTER, "NOTE-1")
        open_result = psg.search_passages(self.db, MATTER, "widget inspection note")
        self.assertIn("NOTE-1", [row["doc_id"] for row in open_result["results"]])
        primary = psg.search_passages(self.db, MATTER, "widget inspection note", primary_only=True)
        self.assertNotIn("NOTE-1", [row["doc_id"] for row in primary["results"]])

    def test_jurisdiction_filter(self):
        result = psg.search_passages(self.db, MATTER, "widget inspection", jurisdiction="YT")
        self.assertEqual(result["results"], [])
        result = psg.search_passages(self.db, MATTER, "widget inspection", jurisdiction="BC")
        self.assertTrue(result["results"])

    def test_in_force_filter_uses_recorded_dates(self):
        sources.record_law_section_dates(self.db, "LONG-1", "3", "2099-01-01", "2099-12-31",
                                         "https://law.example.invalid/long1", "Jane Roe")
        psg.index_document(self.db, MATTER, "LONG-1")
        inside = psg.search_passages(self.db, MATTER, "widget inspection booked", on_date="2099-06-01")
        self.assertIn("LONG-1", [row["doc_id"] for row in inside["results"]])
        outside = psg.search_passages(self.db, MATTER, "widget inspection booked", on_date="2101-06-01")
        self.assertNotIn("LONG-1", [row["doc_id"] for row in outside["results"]])

    # -- term catalog ------------------------------------------------------------
    def test_term_catalog_certify_is_person_only(self):
        found = psg.search_passages(self.db, MATTER, "widget inspection booked")
        passage_id = found["results"][0]["passage_id"]
        added = psg.add_term(self.db, "widget inspection", ["gadget check"], passage_id)
        self.assertEqual(added["shown_as"], "not checked")
        with self.assertRaises(ValueError):
            psg.certify_term(self.db, "widget inspection", "")
        with self.assertRaises(ValueError):
            psg.certify_term(self.db, "widget inspection", None)
        certified = psg.certify_term(self.db, "widget inspection", "Jane Roe")
        self.assertEqual(certified["status"], "CERTIFIED")
        via_synonym = psg.search_passages(self.db, MATTER, "gadget check")
        self.assertEqual(via_synonym["results"][0]["passage_id"], passage_id)
        self.assertEqual(via_synonym["results"][0]["terms"][0]["shown_as"], "certified")

    # -- the keep-only-if-it-wins evaluation --------------------------------------
    def test_evaluation_gold_set_and_new_questions(self):
        gold_db = Path(self.temp.name) / "gold.db"
        fixture = gold.extended_gold_fixture(gold_db)
        run = gold.run_gold_set(gold_db, fixture, {})
        self.assertEqual(run["totals"]["both_correct"], 30)  # today's 30/30 kept
        for doc_id, _text in gold._FIXTURE_DOCS:
            psg.index_document(gold_db, gold.GOLD_CASE_ID, doc_id)
        gold_today = gold_new = scored = 0
        for item in fixture["items"]:
            expected = item["expected_doc_id"]
            if expected is None:
                continue
            scored += 1
            today_hits = set()
            for phrase in item["phrases"]:
                today_hits.update(core.search_locked_documents(gold_db, gold.GOLD_CASE_ID, phrase))
            gold_today += expected in today_hits
            found = psg.search_passages(gold_db, gold.GOLD_CASE_ID, item["question"], limit=3)
            gold_new += bool(found["results"]) and found["results"][0]["doc_id"] == expected
        new_today = new_new = 0
        for question, phrase, doc_id, section in NEW_QUESTIONS:
            today_hits = core.search_locked_documents(self.db, MATTER, phrase)
            new_today += doc_id in today_hits
            found = psg.search_passages(self.db, MATTER, question, limit=3)
            top = found["results"][0] if found["results"] else {}
            new_new += top.get("doc_id") == doc_id and top.get("section") == section
        print(f"EVAL gold doc-hit: today {gold_today}/{scored}, passage top-1 {gold_new}/{scored}")
        print(f"EVAL new questions: today {new_today}/20, passage top-1 (doc+section) {new_new}/20")
        self.assertGreaterEqual(gold_new, gold_today)
        self.assertGreater(new_new, new_today)


if __name__ == "__main__":
    unittest.main()
