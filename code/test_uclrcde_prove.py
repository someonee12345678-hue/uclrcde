"""Tests for "What do I have to prove?" (B26 job 3a, apccs #608).

Run standalone from the code/ folder:  python3 test_uclrcde_prove.py

Made-up data only. The made-up section used here is invented for these
tests; it is not a real law. The picklist test checks the stored
library entry only: the court's own wording for a kind of order is
not in the stored data, and the screen must say so, never invent it.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_core as core
import uclrcde_home as home
import uclrcde_ui as ui

CASE = "MATTER-SYNTH-0001"
TODAY = "2026-12-25"
DOC = "SYNTH-LAW-1"

SECTION_AND = (
    "Section 99 A made-up section\n"
    "(a) the first made-up thing\n"
    "(b) the second made-up thing, and\n"
    "(c) the third made-up thing\n"
    "unless the made-up exception applies\n"
    "\n"
    "Section 100 Another made-up section\n"
    "(a) not part of section 99\n"
)
SECTION_OR = (
    "Section 98 A made-up choice section\n"
    "(a) the first made-up choice, or\n"
    "(b) the second made-up choice\n"
)


def build_case(db: str) -> None:
    core.init_uclrcde_db_and_register_matter(
        db, CASE, "Synthetic prove matter", "BC", "Provincial Court", "APPLICANT")
    core.ingest_and_lock_legal_source_document(
        db, CASE, DOC, "Made-up law (test only)",
        SECTION_AND + "\n" + SECTION_OR, "ACT")


class UclrcdeProveTests(unittest.TestCase):

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = os.path.join(self.temp.name, "prove.db")
        build_case(self.db)

    def start(self, section="99"):
        return home.start_prove_sheet(
            self.db, CASE, "A made-up order about the blue folder", DOC, section,
            today=TODAY)

    # ------------------------------------------------------- Q1: order
    def test_608_3a_picklist_stored_entry_date_and_cannot_order(self) -> None:
        info = home.prove_order_info()
        self.assertEqual(info["picklist"]["name"], "Family orders picklist (14 July 2026)")
        self.assertEqual(info["picklist"]["date"], "2026-07-14")
        self.assertTrue(info["picklist"]["url"].startswith("https://provincialcourt.bc.ca/"))
        self.assertIn("divorce orders", info["cannot_order"])
        self.assertIn("adoption orders", info["cannot_order"])
        self.assertIn("property-division orders", info["cannot_order"])

    def test_608_3a_picklist_wording_not_in_stored_data_says_so(self) -> None:
        """The full wording list is not published on the page the stored
        entry records, so no wording may be shown: NOT CHECKED only."""
        info = home.prove_order_info()
        self.assertIsNone(info["picklist"]["wording"])
        self.assertEqual(info["picklist"]["wording_status"], "NOT CHECKED")
        self.assertIn("not published", info["picklist"]["wording_note"])

    def test_608_3a_bad_input_order_and_doc(self) -> None:
        with self.assertRaises(ValueError):
            home.start_prove_sheet(self.db, CASE, "", DOC, "99", today=TODAY)
        with self.assertRaises(ValueError):
            home.start_prove_sheet(self.db, CASE, "One order", "NOT-LOCKED", "99", today=TODAY)
        with self.assertRaises(ValueError):
            home.start_prove_sheet(self.db, CASE, "One order", DOC, "77", today=TODAY)

    # ------------------------------------------- Q2/Q3: locked + split
    def test_608_3a_section_opened_from_locked_doc_not_typed(self) -> None:
        view = self.start()
        self.assertIn("(a) the first made-up thing", view["section_text"])
        self.assertNotIn("Section 100", view["section_text"])
        self.assertEqual(view["doc_id"], DOC)
        self.assertEqual(view["check_status"], "NOT CHECKED")
        self.assertIsNone(view["signed_by"])

    def test_608_3a_split_and_unless_four_lines_joining_words_shown(self) -> None:
        """The issue's test: (a), (b) 'and' (c), and an 'unless' make
        four lines, with the joining words shown."""
        view = self.start()
        self.assertEqual([line["line_id"] for line in view["lines"]],
                         ["(a)", "(b)", "(c)", "unless"])
        by_id = {line["line_id"]: line for line in view["lines"]}
        self.assertEqual(by_id["(b)"]["join_to_next"], "and")
        self.assertIn("and", by_id["(b)"]["markers"])
        self.assertIn("unless", by_id["unless"]["markers"])
        printed = home.render_prove_sheet(self.db, CASE, view["sheet_id"])["text"]
        self.assertIn("Joined to the next part by: and", printed)
        self.assertIn("unless the made-up exception applies", printed)

    def test_608_3a_split_marks_must_may_if_words(self) -> None:
        lines = home.split_section_by_code(
            "(a) the court must check the made-up form, and\n"
            "(b) the court may ask if the made-up letter arrived")
        self.assertIn("must", lines[0]["markers"])
        self.assertIn("may", lines[1]["markers"])
        self.assertIn("if", lines[1]["markers"])
        with self.assertRaises(ValueError):
            home.split_section_by_code("")

    def test_608_3a_or_between_parts_needs_one_of_them(self) -> None:
        """The issue's test: 'or' between parts — the person needs one
        of them, and the screen says so."""
        view = self.start("98")
        for line in view["lines"]:
            self.assertEqual(line["needs_one_of"], ["(a)", "(b)"])
        self.assertTrue(any("you need one of them" in note
                            for note in view["holes"]["or_notes"]))
        printed = home.render_prove_sheet(self.db, CASE, view["sheet_id"])["text"]
        self.assertIn("you need one of", printed)

    # ------------------------------------------------ Q4 + the holes
    def _fill(self, view) -> int:
        sheet_id = view["sheet_id"]
        home.record_prove_entry(self.db, CASE, sheet_id, "(a)", position="agreed",
                                why="It is in the made-up letter",
                                fact="Jane Roe kept the blue folder",
                                proof="The made-up letter itself",
                                witness="Jane Roe",
                                other_side_best="The folder was shared",
                                proof_kind="document")
        home.record_prove_entry(self.db, CASE, sheet_id, "(b)", position="disputed",
                                why="The dates differ",
                                fact="The made-up meeting was on Monday",
                                proof="Something John Doe said about Monday",
                                witness="", other_side_best="It was on Tuesday",
                                proof_kind="somebody else said")
        return sheet_id

    def test_608_3a_line_with_no_proof_hole_shown_and_printed(self) -> None:
        """The issue's test: one line has no proof — the hole is shown,
        and the print says so too."""
        view = self.start()
        sheet_id = self._fill(view)
        view = home.prove_sheet_view(self.db, CASE, sheet_id)
        self.assertIn("(c)", view["holes"]["lines_no_proof"])
        self.assertIn("unless", view["holes"]["lines_no_proof"])
        by_id = {line["line_id"]: line for line in view["lines"]}
        self.assertEqual(by_id["(a)"]["status"], "one source")
        self.assertEqual(by_id["(b)"]["status"], "disputed")
        self.assertEqual(by_id["(c)"]["status"], "no proof yet")
        printed = home.render_prove_sheet(self.db, CASE, sheet_id)["text"]
        self.assertIn("Line (c): no proof yet", printed)
        self.assertIn("Holes:", printed)

    def test_608_3a_hearsay_and_fact_with_no_line_holes(self) -> None:
        view = self.start()
        sheet_id = self._fill(view)
        home.record_prove_fact(self.db, CASE, sheet_id,
                               "A fact about the red folder with no line")
        view = home.prove_sheet_view(self.db, CASE, sheet_id)
        self.assertEqual(view["holes"]["hearsay_lines"], ["(b)"])
        self.assertIn("A fact about the red folder with no line",
                      view["holes"]["facts_no_line"])
        printed = home.render_prove_sheet(self.db, CASE, sheet_id)["text"]
        self.assertIn("proof rests on something somebody else said", printed)
        self.assertIn("A fact with no line: A fact about the red folder", printed)

    def test_608_3a_bad_fact_place_and_leaving_one_out_flagged(self) -> None:
        view = self.start()
        sheet_id = view["sheet_id"]
        view = home.prove_sheet_view(self.db, CASE, sheet_id)
        self.assertTrue(view["holes"]["bad_fact_flag"])
        home.record_bad_fact(self.db, CASE, sheet_id,
                             "Jane Roe missed the made-up deadline", True,
                             "The letter arrived late, and here is the postmark date")
        view = home.prove_sheet_view(self.db, CASE, sheet_id)
        self.assertIsNone(view["holes"]["bad_fact_flag"])
        self.assertEqual(view["bad_facts"][0]["is_true"], True)
        printed = home.render_prove_sheet(self.db, CASE, sheet_id)["text"]
        self.assertIn("missed the made-up deadline", printed)
        other = self.start()
        home.declare_no_bad_facts(self.db, CASE, other["sheet_id"])
        view2 = home.prove_sheet_view(self.db, CASE, other["sheet_id"])
        self.assertIsNone(view2["holes"]["bad_fact_flag"])
        with self.assertRaises(ValueError):
            home.record_bad_fact(self.db, CASE, sheet_id, "", True, "x")

    def test_608_3a_ai_suggestion_with_unentered_fact_refused(self) -> None:
        """The issue's test: a suggestion naming a fact the person
        never entered is refused, word for word."""
        view = self.start()
        sheet_id = self._fill(view)
        refused = home.suggest_fact_for_line(
            self.db, CASE, sheet_id, "(a)", "A fact nobody ever entered")
        self.assertEqual(refused["status"], "REFUSED")
        near = home.suggest_fact_for_line(
            self.db, CASE, sheet_id, "(a)", "Jane Roe kept the blue folder.")
        self.assertEqual(near["status"], "REFUSED")  # not word for word
        ok = home.suggest_fact_for_line(
            self.db, CASE, sheet_id, "(c)", "Jane Roe kept the blue folder")
        self.assertEqual(ok["status"], "SUGGESTED")
        # A suggestion is never applied by itself: the person decides.
        view = home.prove_sheet_view(self.db, CASE, sheet_id)
        by_id = {line["line_id"]: line for line in view["lines"]}
        self.assertEqual(by_id["(c)"]["entry"], {})

    def test_608_3a_nothing_predicts_who_will_win(self) -> None:
        """The issue's test: no output says a line is won, strong or
        weak, or predicts an outcome."""
        view = self.start()
        sheet_id = self._fill(view)
        outputs = [
            json.dumps(home.prove_sheet_view(self.db, CASE, sheet_id)),
            home.render_prove_sheet(self.db, CASE, sheet_id)["text"],
            json.dumps(home.prove_order_info()),
        ]
        for text in outputs:
            self.assertIsNone(
                re.search(r"\b(win|wins|won|winning|strong|weak|likely to succeed)\b",
                          text, re.IGNORECASE), text)

    def test_608_3a_split_not_checked_until_a_lawyer_signs(self) -> None:
        view = self.start()
        sheet_id = view["sheet_id"]
        with self.assertRaises(ValueError):
            home.sign_prove_split(self.db, CASE, sheet_id, "")
        signed = home.sign_prove_split(self.db, CASE, sheet_id, "Jane Roe, lawyer")
        self.assertEqual(signed["check_status"], "CHECKED")
        self.assertEqual(signed["signed_by"], "Jane Roe, lawyer")

    def test_608_3a_bad_input_entry(self) -> None:
        view = self.start()
        sheet_id = view["sheet_id"]
        with self.assertRaises(ValueError):
            home.record_prove_entry(self.db, CASE, sheet_id, "(z)")
        with self.assertRaises(ValueError):
            home.record_prove_entry(self.db, CASE, sheet_id, "(a)", position="maybe")
        with self.assertRaises(ValueError):
            home.record_prove_entry(self.db, CASE, sheet_id, "(a)", proof_kind="magic")

    # ------------------------------------------------------ the page
    def test_608_3a_through_the_page(self) -> None:
        """The new ops through the real page over HTTP, the way
        app2.js sends them."""
        config = {"db_path": self.db,
                  "ui_dir": str(Path(__file__).resolve().parent.parent / "ui"),
                  "port": 0}
        ready = threading.Event()
        thread = threading.Thread(
            target=ui.run_legal_server, args=(config, "127.0.0.1", 0, ready),
            daemon=True)
        thread.start()
        self.assertTrue(ready.wait(10))
        port = ready.server_port

        def call(op, **fields):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.request("POST", "/api/legal/app/workspace",
                         json.dumps({"op": op, "case_id": CASE, **fields}), {
                             "Content-Type": "application/json",
                             "Origin": f"http://127.0.0.1:{port}"})
            reply = conn.getresponse()
            payload = json.loads(reply.read())
            conn.close()
            self.assertEqual(reply.status, 200, payload)
            return payload

        try:
            page = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            page.request("GET", "/app2.html")
            reply = page.getresponse()
            html = reply.read().decode("utf-8")
            page.close()
            self.assertEqual(reply.status, 200)
            self.assertIn("What do I have to prove?", html)
            self.assertIn('id="prove-start-go"', html)

            order = call("prove_order")
            self.assertEqual(order["picklist"]["date"], "2026-07-14")
            view = call("prove_start", order_wanted="A made-up order",
                        doc_id=DOC, section_label="99")
            self.assertEqual([line["line_id"] for line in view["lines"]],
                             ["(a)", "(b)", "(c)", "unless"])
            sheet_id = view["sheet_id"]
            view = call("prove_entry", sheet_id=sheet_id, line_id="(a)",
                        position="agreed", why="In the letter",
                        fact="Jane Roe kept the blue folder",
                        proof="The made-up letter", witness="Jane Roe",
                        other_side_best="It was shared", proof_kind="document")
            self.assertEqual(view["lines"][0]["status"], "one source")
            refused = call("prove_suggest", sheet_id=sheet_id, line_id="(c)",
                           suggested_fact="A fact nobody entered")
            self.assertEqual(refused["status"], "REFUSED")
            printed = call("prove_print", sheet_id=sheet_id)
            self.assertIn("Line (c): no proof yet", printed["text"])
        finally:
            ready.server.shutdown()
            thread.join(10)


if __name__ == "__main__":
    unittest.main()
