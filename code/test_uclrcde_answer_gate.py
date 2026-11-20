"""Synthetic offline tests for the search manager and answer gate (Batch BR-1).

Made-up data only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_answer_gate.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_answer_gate as gate
import uclrcde_core as core

MATTER = "MATTER-SYNTH-0101"
DOC_1 = "GOLD-DOC-1"
DOC_2 = "GOLD-DOC-2"
DOC_3 = "GOLD-DOC-3"
TEXT_1 = "Made-up rule 1.\nA reply must be filed within 14 days of service.\nThe registry is open on weekdays."
TEXT_2 = "Made-up rule 2.\nThe response period for a made-up notice is 21 days.\nCount calendar days."
TEXT_3 = "Made-up rule 3.\nA service notice is handed to the other side.\nKeep proof of handing it over."
ROUTE = {"vendor": "Made-up Search Co", "route": "stub", "date": "2026-11-19", "terms": "NOT CHECKED", "checked_by": "JD"}
WEB_ITEM = {"title": "Made-up page", "url": "https://example.com/made-up", "snippet": "Made-up snippet."}


def _term(term, synonyms, doc_id, quote, signer):
    """Build a catalog entry. Inputs: names and sign-off. Outputs: a dict. Errors: none."""
    return {
        "term": term, "meaning": "A made-up meaning for " + term + ".", "synonyms": synonyms,
        "source_doc_id": doc_id, "source_quote": quote, "written_by": "JD", "written_on": "2026-01-05",
        "signed_off_by": signer, "signed_off_on": "2026-01-06" if signer else None,
    }


class UclrcdeBatchBR1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        print("Canary check: ANSWER = LABELLED -> gate")

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_br1_")
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")
        for doc_id, text in ((DOC_1, TEXT_1), (DOC_2, TEXT_2), (DOC_3, TEXT_3)):
            core.ingest_and_lock_legal_source_document(self.db, MATTER, doc_id, "Made-up " + doc_id, text, "MADE_UP")

    def _add_terms(self) -> None:
        gate.record_catalog_term(self.db, _term("reply window", ["response period"], DOC_2, "response period", "JR"))
        gate.record_catalog_term(self.db, _term("service note", ["service notice"], DOC_3, "service notice", None))

    def _search(self, question, phrase, settings=None, web_fn=None) -> dict:
        return gate.run_search_request(self.db, MATTER, {"question": question, "phrases": [phrase]}, settings or {}, web_fn)

    # BR-1-01
    def test_br1_01_records_signed_and_unsigned_terms(self) -> None:
        first = gate.record_catalog_term(self.db, _term("reply window", ["response period"], DOC_2, "response period", "JR"))
        self.assertEqual(first, {"status": "RECORDED", "term_key": "reply window", "version": 1, "review": "SIGNED"})
        second = gate.record_catalog_term(self.db, _term("service note", [], DOC_3, "service notice", None))
        self.assertEqual((second["review"], second["version"]), ("NOT CHECKED", 1))
        again = gate.record_catalog_term(self.db, _term("reply window", ["response period"], DOC_2, "response period", "JR"))
        self.assertEqual(again["status"], "ALREADY_RECORDED")
        changed = gate.record_catalog_term(self.db, _term("Reply  Window", [], DOC_2, "response period", "JR"))
        self.assertEqual((changed["status"], changed["version"]), ("RECORDED", 2))

    def test_br1_01_rejects_unverified_quote_or_self_signoff(self) -> None:
        with self.assertRaisesRegex(ValueError, "^BR_QUOTE_NOT_FOUND"):
            gate.record_catalog_term(self.db, _term("reply window", [], DOC_2, "a sentence that is not there", "JR"))
        entry = _term("reply window", [], DOC_2, "response period", "JD")
        entry["written_by"] = "jd"
        with self.assertRaisesRegex(ValueError, "^BR_BAD_TERM"):
            gate.record_catalog_term(self.db, entry)
        half = _term("reply window", [], DOC_2, "response period", "JR")
        half["signed_off_on"] = None
        with self.assertRaisesRegex(ValueError, "^BR_BAD_TERM"):
            gate.record_catalog_term(self.db, half)
        with self.assertRaisesRegex(ValueError, "^BR_BAD_TERM"):
            gate.record_catalog_term(self.db, {"term": "only a term"})

    # BR-1-02
    def test_br1_02_finds_signed_and_unsigned_terms(self) -> None:
        self._add_terms()
        found = gate.look_up_catalog_terms(self.db, "What is the response period for a service note?")
        self.assertEqual([(m["term_key"], m["review"]) for m in found["matches"]],
                         [("reply window", "SIGNED"), ("service note", "NOT CHECKED")])
        self.assertEqual(found["matches"][0]["matched_text"], "response period")
        self.assertEqual(found["matches"][0]["search_phrases"], ["reply window", "response period"])
        self.assertEqual(found["decision_steps"], [{"step": "catalog_lookup", "made_by": "CODE"}])
        self.assertEqual(gate.look_up_catalog_terms(self.db, "Is a service notebook needed?")["matches"], [])

    def test_br1_02_rejects_blank_question(self) -> None:
        for bad in ("   ", None, "x" * 1001):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "^BR_BAD_QUESTION"):
                gate.look_up_catalog_terms(self.db, bad)

    # BR-1-03
    def test_br1_03_web_step_off_by_default(self) -> None:
        def never(query):
            self.fail("the web adapter must not be called")
        off = gate.run_web_step("reply window rules", {}, never)
        self.assertEqual((off["status"], off["reason"], off["items"]), ("BLOCKED", "the web step is OFF", []))
        on = gate.run_web_step("reply window rules", {"web_step": "ON", "route_record": ROUTE}, lambda q: [WEB_ITEM])
        self.assertEqual(on["status"], "OK")
        self.assertEqual(on["items"][0]["label"], "NEEDS VALIDATION")
        self.assertEqual(on["decision_steps"], [{"step": "web_step", "made_by": "CODE"}])

    def test_br1_03_blocks_private_query_or_missing_route(self) -> None:
        stub = lambda q: [WEB_ITEM]
        self.assertEqual(gate.run_web_step("reply window rules", {"web_step": "ON"}, stub)["status"], "BLOCKED")
        private = gate.run_web_step("write to person@example.com", {"web_step": "ON", "route_record": ROUTE}, stub)
        self.assertEqual(private["status"], "BLOCKED")
        bad_shape = gate.run_web_step("reply window rules", {"web_step": "ON", "route_record": ROUTE}, lambda q: "oops")
        self.assertEqual(bad_shape["reason"], "the web adapter returned a bad shape")
        with self.assertRaisesRegex(ValueError, "^BR_BAD_SETTINGS"):
            gate.run_web_step("reply window rules", {"web_step": "MAYBE"}, stub)

    # BR-1-04
    def test_br1_04_keyword_first_then_catalog_then_web(self) -> None:
        self._add_terms()
        keyword = self._search("Where is the filing deadline?", "14 days")
        self.assertEqual((keyword["status"], [h["found_by"] for h in keyword["hits"]]), ("OK", ["keyword"]))
        self.assertEqual(keyword["steps"][-1]["status"], "SKIPPED")
        self.assertFalse(keyword["ai_used"])
        via_catalog = self._search("What is the reply window?", "no such phrase")
        self.assertEqual([(h["doc_id"], h["found_by"]) for h in via_catalog["hits"]], [(DOC_2, "catalog:SIGNED")])
        nothing = self._search("What about the weather?", "no such phrase")
        self.assertEqual((nothing["status"], nothing["hits"], nothing["web_items"]), ("OK", [], []))
        self.assertEqual(nothing["steps"][-1]["status"], "BLOCKED")
        self.assertEqual([s["step"] for s in nothing["decision_steps"]], ["keyword_search", "catalog_lookup", "web_step"])

    def test_br1_04_stops_on_tampered_source(self) -> None:
        tamper = sqlite3.connect(str(self.db))
        with tamper:
            tamper.execute("UPDATE source_documents SET raw_text = ? WHERE doc_id = ?", (TEXT_1 + " Changed.", DOC_1))
        tamper.close()
        stopped = self._search("Where is the filing deadline?", "14 days")
        self.assertEqual(stopped["status"], "BLOCKED")
        self.assertIn("SHA-256", stopped["reason"])
        self.assertEqual([s["step"] for s in stopped["decision_steps"]], ["keyword_search"])
        with self.assertRaisesRegex(ValueError, "^BR_BAD_REQUEST"):
            gate.run_search_request(self.db, MATTER, {"question": "A question?", "phrases": []}, {})
        with self.assertRaisesRegex(ValueError, "^BR_BAD_SETTINGS"):
            self._search("A question?", "14 days", {"limit": 0})

    # BR-1-05
    def test_br1_05_labels_verified_needs_validation_cant_answer(self) -> None:
        self._add_terms()
        verified = gate.label_answer(self.db, MATTER, self._search("Where is the filing deadline?", "14 days"))
        self.assertEqual(verified["label"], "VERIFIED")
        self.assertEqual(verified["source_doc_ids"], [DOC_1])
        self.assertIn(DOC_1, verified["reasons"][0])
        self.assertEqual([s["step"] for s in verified["decision_steps"][-3:]], ["answer_text", "quote_check", "label"])
        unsigned = gate.label_answer(self.db, MATTER, self._search("What is the service note rule?", "no such phrase"))
        self.assertEqual(unsigned["label"], "NEEDS VALIDATION")
        self.assertTrue(any('term "service note" is NOT CHECKED' in r for r in unsigned["reasons"]))
        prediction = gate.label_answer(self.db, MATTER, self._search("Will I win my made-up claim?", "14 days"))
        self.assertEqual(prediction["label"], "CAN'T ANSWER")
        self.assertIsNone(prediction["answer_text"])
        none_found = gate.label_answer(self.db, MATTER, self._search("What about the weather?", "no such phrase"))
        self.assertEqual(none_found["label"], "CAN'T ANSWER")
        web_only = gate.label_answer(self.db, MATTER, self._search(
            "What about the weather?", "no such phrase", {"web_step": "ON", "route_record": ROUTE}, lambda q: [WEB_ITEM]))
        self.assertEqual((web_only["label"], web_only["quotes"]), ("NEEDS VALIDATION", []))
        self.assertIn(web_only["label"], gate.ANSWER_LABELS)

    def test_br1_05_never_verifies_bad_quote_or_advice(self) -> None:
        search = self._search("Where is the filing deadline?", "14 days")
        bad_quote = {"text": "The reply is due soon.", "quotes": [{"doc_id": DOC_1, "quote": "A reply is due in 30 days"}], "made_by": "AI"}
        flagged = gate.label_answer(self.db, MATTER, search, bad_quote)
        self.assertEqual(flagged["label"], "NEEDS VALIDATION")
        self.assertIn("quote 1 is not in locked document " + DOC_1, flagged["reasons"])
        self.assertEqual(flagged["decision_steps"][-3]["made_by"], "AI")
        advice = {"text": "You should file the form today.", "quotes": [{"doc_id": DOC_1, "quote": "A reply must be filed"}], "made_by": "PERSON"}
        refused = gate.label_answer(self.db, MATTER, search, advice)
        self.assertEqual(refused["label"], "CAN'T ANSWER")
        self.assertIn("LEGAL_ADVICE_WITHHELD", refused["reasons"][0])
        with self.assertRaisesRegex(ValueError, "^BR_BAD_ANSWER"):
            gate.label_answer(self.db, MATTER, search, {**advice, "made_by": "ROBOT"})
        with self.assertRaisesRegex(ValueError, "^BR_BAD_SEARCH"):
            gate.label_answer(self.db, "MATTER-SYNTH-0999", search)
        with self.assertRaisesRegex(ValueError, "^BR_BAD_SEARCH"):
            gate.label_answer(self.db, MATTER, {"status": "OK"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
