"""Tests for "Answer their paper, one point at a time" (B26 job 3b,
apccs #608).

Run standalone from the code/ folder:  python3 test_uclrcde_answer.py

Made-up data only. The made-up section and the made-up paper used
here are invented for these tests; they are not a real law or a real
filing.
"""

from __future__ import annotations

import http.client
import json
import os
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

SECTION = (
    "Section 99 A made-up section\n"
    "(a) the first made-up thing\n"
    "(b) the second made-up thing, and\n"
    "(c) the third made-up thing\n"
    "unless the made-up exception applies\n"
)

PARAGRAPHS = [
    "The blue folder was never returned to Jane Roe.",
    "Section 99 says the court must always give the folder to John Doe.",
    "The green pen is the best pen in the building.",
]


def build_case(db: str) -> None:
    core.init_uclrcde_db_and_register_matter(
        db, CASE, "Synthetic answer matter", "BC", "Provincial Court", "APPLICANT")
    core.ingest_and_lock_legal_source_document(
        db, CASE, DOC, "Made-up law (test only)", SECTION, "ACT")


class UclrcdeAnswerTests(unittest.TestCase):

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = os.path.join(self.temp.name, "answer.db")
        build_case(self.db)
        sheet = home.start_prove_sheet(
            self.db, CASE, "A made-up order about the blue folder", DOC, "99",
            today=TODAY)
        self.sheet_id = sheet["sheet_id"]

    def start(self):
        return home.start_answer_paper(
            self.db, CASE, self.sheet_id, "John Doe's made-up paper",
            PARAGRAPHS, today=TODAY)

    # ------------------------------------------------- opening the paper
    def test_608_3b_paper_opens_one_paragraph_at_a_time(self) -> None:
        view = self.start()
        self.assertEqual([p["n"] for p in view["paragraphs"]], [1, 2, 3])
        self.assertEqual(view["paragraphs"][0]["text"], PARAGRAPHS[0])
        self.assertEqual(view["order_wanted"],
                         "A made-up order about the blue folder")
        self.assertEqual(view["line_ids"], ["(a)", "(b)", "(c)", "unless"])
        self.assertTrue(all(not p["answered"] for p in view["paragraphs"]))

    def test_608_3b_bad_input_paper(self) -> None:
        with self.assertRaises(ValueError):
            home.start_answer_paper(self.db, CASE, self.sheet_id, "", PARAGRAPHS,
                                    today=TODAY)
        with self.assertRaises(ValueError):
            home.start_answer_paper(self.db, CASE, self.sheet_id, "A paper", [],
                                    today=TODAY)
        with self.assertRaises(ValueError):
            home.start_answer_paper(self.db, CASE, self.sheet_id, "A paper",
                                    ["One point", "  "], today=TODAY)
        with self.assertRaises(ValueError):
            home.start_answer_paper(self.db, CASE, 9999, "A paper", PARAGRAPHS,
                                    today=TODAY)

    # --------------------------------------- the other side's best first
    def test_608_3b_other_sides_best_answer_comes_first(self) -> None:
        """The app asks for the other side's best answer first: an
        answer of your own, with no best answer written, is refused
        and nothing is recorded."""
        view = self.start()
        paper_id = view["paper_id"]
        with self.assertRaises(ValueError):
            home.record_answer_point(self.db, CASE, paper_id, 1,
                                     answer="It was returned on Tuesday.")
        view = home.answer_paper_view(self.db, CASE, paper_id)
        self.assertFalse(view["paragraphs"][0]["answered"])
        view = home.record_answer_point(
            self.db, CASE, paper_id, 1,
            other_side_best="The folder was shared, so keeping it was agreed.",
            position="disagree", line_id="(a)",
            answer="It was returned on Tuesday.",
            proof="The made-up delivery note")
        entry = view["paragraphs"][0]["entry"]
        self.assertEqual(entry["other_side_best"],
                         "The folder was shared, so keeping it was agreed.")
        self.assertEqual(entry["position"], "disagree")
        self.assertEqual(entry["line_id"], "(a)")
        self.assertEqual(entry["proof"], "The made-up delivery note")

    def test_608_3b_bad_input_point(self) -> None:
        view = self.start()
        paper_id = view["paper_id"]
        with self.assertRaises(ValueError):
            home.record_answer_point(self.db, CASE, paper_id, 9,
                                     other_side_best="x")
        with self.assertRaises(ValueError):
            home.record_answer_point(self.db, CASE, paper_id, 1,
                                     other_side_best="x", position="maybe")
        with self.assertRaises(ValueError):
            home.record_answer_point(self.db, CASE, paper_id, 1,
                                     other_side_best="x", line_id="(z)")

    # -------------------------------------- they say X, the paper says Y
    def test_608_3b_said_vs_paper_two_facts_two_sources_never_a_lie(self) -> None:
        view = self.start()
        paper_id = view["paper_id"]
        result = home.record_said_vs_paper(
            self.db, CASE, paper_id,
            "The folder was returned in March", "John Doe, in the hallway",
            "The folder was returned in April",
            "The made-up delivery note, page 2")
        pair = result["conflict"]
        self.assertEqual(pair["they_say"]["source"], "John Doe, in the hallway")
        self.assertEqual(pair["paper_says"]["source"],
                         "The made-up delivery note, page 2")
        self.assertNotIn("lied", json.dumps(result).lower())
        self.assertNotIn("lie", pair["they_say"]["text"].lower())
        with self.assertRaises(ValueError):
            home.record_said_vs_paper(self.db, CASE, paper_id,
                                      "One side", "", "Other side", "A paper")

    # --------------------------------------- their claims about the law
    def test_608_3b_law_claim_found_and_same(self) -> None:
        result = home.check_law_claim(
            self.db, CASE, DOC, "99", "(b) the second made-up thing, and")
        self.assertEqual(result["status"], "FOUND_SAME")

    def test_608_3b_law_claim_found_and_different(self) -> None:
        result = home.check_law_claim(
            self.db, CASE, DOC, "99",
            "the second made-up thing must always be given first")
        self.assertEqual(result["status"], "FOUND_DIFFERENT")
        self.assertIn("(b) the second made-up thing", result["section_text"])

    def test_608_3b_law_claim_not_found(self) -> None:
        result = home.check_law_claim(
            self.db, CASE, DOC, "99",
            "purple elephants must be registered every spring")
        self.assertEqual(result["status"], "NOT_FOUND")
        with self.assertRaises(ValueError):
            home.check_law_claim(self.db, CASE, "NOT-LOCKED", "99", "anything")

    # ------------------------------------------------- the short response
    def _answer_all(self, paper_id) -> None:
        home.record_answer_point(
            self.db, CASE, paper_id, 1, other_side_best="It was shared.",
            position="disagree", line_id="(a)", answer="It came back Tuesday.",
            proof="The made-up delivery note")
        home.record_answer_point(
            self.db, CASE, paper_id, 2, other_side_best="The words are plain.",
            position="partly", line_id="(b)",
            answer="The section says no such thing; see the law check.",
            proof="Locked section 99")
        home.record_answer_point(
            self.db, CASE, paper_id, 3, other_side_best="Green is a fine colour.",
            position="agree", answer="Noted.", relevant=False)

    def test_608_3b_response_needs_every_point_answered(self) -> None:
        view = self.start()
        with self.assertRaises(ValueError):
            home.build_short_response(self.db, CASE, view["paper_id"])

    def test_608_3b_short_response_order_disputed_proof_one_line(self) -> None:
        view = self.start()
        paper_id = view["paper_id"]
        self._answer_all(paper_id)
        built = home.build_short_response(self.db, CASE, paper_id)
        self.assertEqual(built["order_wanted"],
                         "A made-up order about the blue folder")
        self.assertEqual([d["n"] for d in built["disputed"]], [1, 2])
        self.assertEqual(built["disputed"][0]["my_proof"],
                         "The made-up delivery note")
        self.assertEqual(built["disputed"][0]["line_id"], "(a)")
        self.assertEqual(built["not_relevant"],
                         [{"n": 3,
                           "line": "This point is not relevant to the order "
                                   "asked for."}])
        text = built["draft"]["text"]
        self.assertIn("The blue folder was never returned", text)
        self.assertIn("This point is not relevant to the order asked for.", text)
        self.assertNotIn("lied", text.lower())

    # ------------------------------------------------------ the page
    def test_608_3b_through_the_page(self) -> None:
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
            self.assertIn("Answer their paper, one point at a time", html)
            self.assertIn('id="answer-start-go"', html)

            view = call("answer_start", sheet_id=self.sheet_id,
                        title="John Doe's made-up paper", paragraphs=PARAGRAPHS)
            paper_id = view["paper_id"]
            view = call("answer_point", paper_id=paper_id, n=1,
                        other_side_best="It was shared.", position="disagree",
                        line_id="(a)", answer="It came back Tuesday.",
                        proof="The made-up delivery note", relevant=True)
            self.assertTrue(view["paragraphs"][0]["answered"])
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.request("POST", "/api/legal/app/workspace",
                         json.dumps({"op": "answer_point", "case_id": CASE,
                                     "paper_id": paper_id, "n": 2,
                                     "answer": "An answer with no best "
                                               "answer first"}),
                         {"Content-Type": "application/json",
                          "Origin": f"http://127.0.0.1:{port}"})
            reply = conn.getresponse()
            payload = json.loads(reply.read())
            conn.close()
            self.assertEqual(reply.status, 400, payload)
            self.assertIn("other side's best answer first", payload["reason"])
            view = call("answer_view", paper_id=paper_id)
            self.assertFalse(view["paragraphs"][1]["answered"])
            pair = call("answer_conflict", paper_id=paper_id,
                        they_say="Returned in March", they_source="John Doe",
                        paper_says="Returned in April",
                        paper_source="The made-up delivery note, page 2")
            self.assertEqual(pair["status"], "RECORDED")
            law = call("answer_law_check", doc_id=DOC, section_label="99",
                       claim_text="(a) the first made-up thing")
            self.assertEqual(law["status"], "FOUND_SAME")
        finally:
            ready.server.shutdown()
            thread.join(10)


if __name__ == "__main__":
    unittest.main()
