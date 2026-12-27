"""Tests for "Does this count?" (B26 job 4a, apccs #609).

Run standalone from the code/ folder:  python3 test_uclrcde_proof_check.py

Made-up data only. The flags are checked against the stored sources:
the court's own hearsay page (stored library entry), the BC Society
of Transition Houses page on authenticating digital evidence in BC
courts, Rule 171 (5) of the Provincial Court Family Rules and
Practice Direction FAM 13 direction 2. A flag is never a ruling.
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
)


def build_case(db: str) -> None:
    core.init_uclrcde_db_and_register_matter(
        db, CASE, "Synthetic proof-check matter", "BC", "Provincial Court",
        "APPLICANT")
    core.ingest_and_lock_legal_source_document(
        db, CASE, DOC, "Made-up law (test only)", SECTION, "ACT")


def answers(**over):
    base = {"made_by": "Jane Roe", "made_on": "2026-12-01",
            "saw_it": "me", "can_come": "yes", "whole": "yes",
            "fact_or_opinion": "fact", "sheet_id": None, "line_id": ""}
    base.update(over)
    return base


class UclrcdeProofCheckTests(unittest.TestCase):

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = os.path.join(self.temp.name, "proof_check.db")
        build_case(self.db)
        sheet = home.start_prove_sheet(
            self.db, CASE, "A made-up order about the blue folder", DOC,
            "99", today=TODAY)
        self.sheet_id = sheet["sheet_id"]

    # ------------------------------------------------------ sources
    def test_609_4a_info_shows_stored_sources_not_checked(self) -> None:
        info = home.proof_check_info()
        self.assertEqual(len(info["questions"]), 5)
        hearsay = info["sources"]["hearsay"]
        self.assertEqual(hearsay["name"], "Hearsay evidence")
        self.assertEqual(hearsay["owner"], "BC Provincial Court")
        self.assertTrue(hearsay["url"].startswith(
            "https://provincialcourt.bc.ca/"))
        self.assertEqual(hearsay["status"], "NOT CHECKED")
        digital = info["sources"]["digital"]
        self.assertEqual(digital["owner"],
                         "BC Society of Transition Houses")
        self.assertEqual(digital["status"], "NOT CHECKED")
        self.assertEqual(digital["checked"], "2026-12-25")
        self.assertIn("Only a judge", info["ruling_line"])

    # ------------------------------------------------------- hearsay
    def test_609_4a_mothers_letter_hearsay_flag(self) -> None:
        """The issue's own example: 'Can my mother write a letter
        instead of coming?' The letter is flagged with the court's
        own hearsay page; nothing is ruled on."""
        item = home.record_proof_item(
            self.db, CASE, "A letter from my mother", "letter",
            answers(made_by="Jane Roe's mother", saw_it="Jane Roe's mother",
                    can_come="no"), today=TODAY)
        codes = [flag["code"] for flag in item["flags"]]
        self.assertIn("HEARSAY", codes)
        flag = item["flags"][codes.index("HEARSAY")]
        self.assertIn("something somebody else said", flag["text"])
        self.assertIn("usually can't rely on it", flag["text"])
        self.assertEqual(flag["source"]["name"], "Hearsay evidence")
        self.assertTrue(flag["source"]["url"].startswith(
            "https://provincialcourt.bc.ca/"))
        # the answers are kept beside the paper
        view = home.proof_items_view(self.db, CASE)
        kept = view["items"][0]
        self.assertEqual(kept["answers"]["made_by"], "Jane Roe's mother")
        self.assertEqual(kept["answers"]["can_come"], "no")
        self.assertEqual(kept["flags"], item["flags"])

    def test_609_4a_witness_who_can_come_no_hearsay_flag(self) -> None:
        item = home.record_proof_item(
            self.db, CASE, "A note my neighbour wrote", "note",
            answers(made_by="A made-up neighbour", saw_it="A made-up neighbour",
                    can_come="yes"), today=TODAY)
        self.assertNotIn("HEARSAY",
                         [flag["code"] for flag in item["flags"]])

    # ---------------------------------------------- texts and photos
    def test_609_4a_partial_conversation_flagged_whole_not(self) -> None:
        part = home.record_proof_item(
            self.db, CASE, "Two texts out of a long conversation",
            "text messages", answers(whole="no"), today=TODAY)
        codes = [flag["code"] for flag in part["flags"]]
        self.assertIn("NOT_WHOLE", codes)
        self.assertIn("AUTHENTICATION", codes)
        flag = part["flags"][codes.index("NOT_WHOLE")]
        self.assertIn("complete, not in pieces", flag["text"])
        self.assertEqual(flag["source"]["owner"],
                         "BC Society of Transition Houses")
        whole = home.record_proof_item(
            self.db, CASE, "The whole conversation, start to finish",
            "text messages", answers(whole="yes"), today=TODAY)
        self.assertNotIn("NOT_WHOLE",
                         [flag["code"] for flag in whole["flags"]])

    def test_609_4a_my_own_photo_authentication_only(self) -> None:
        item = home.record_proof_item(
            self.db, CASE, "A photo I took of the blue folder", "photo",
            answers(), today=TODAY)
        codes = [flag["code"] for flag in item["flags"]]
        self.assertEqual(codes, ["AUTHENTICATION"])
        self.assertIn("what it claims to be", item["flags"][0]["text"])

    def test_609_4a_recording_gets_fam13_flag(self) -> None:
        item = home.record_proof_item(
            self.db, CASE, "A recording of the phone call", "recording",
            answers(), today=TODAY)
        codes = [flag["code"] for flag in item["flags"]]
        self.assertIn("RECORDING_FORMAT", codes)
        flag = item["flags"][codes.index("RECORDING_FORMAT")]
        self.assertIn("USB stick", flag["text"])
        self.assertEqual(flag["source"]["owner"],
                         "Provincial Court of British Columbia")

    # ------------------------------------------------------- opinion
    def test_609_4a_opinion_flagged_with_rule_171(self) -> None:
        item = home.record_proof_item(
            self.db, CASE, "My note saying the folder proves he is careless",
            "note", answers(fact_or_opinion="opinion"), today=TODAY)
        codes = [flag["code"] for flag in item["flags"]]
        self.assertIn("OPINION", codes)
        flag = item["flags"][codes.index("OPINION")]
        self.assertEqual(flag["source"]["id"], "pcfr-171")
        self.assertIn("Rule 171 (5)", flag["more"])

    # -------------------------------------------------- prove lines
    def test_609_4a_line_checked_against_the_prove_sheet(self) -> None:
        item = home.record_proof_item(
            self.db, CASE, "The delivery note", "document",
            answers(sheet_id=self.sheet_id, line_id="(b)"), today=TODAY)
        self.assertEqual(item["answers"]["line_id"], "(b)")
        with self.assertRaises(ValueError):
            home.record_proof_item(
                self.db, CASE, "A mystery paper", "document",
                answers(sheet_id=self.sheet_id, line_id="(z)"), today=TODAY)
        with self.assertRaises(ValueError):
            home.record_proof_item(
                self.db, CASE, "A line with no sheet", "document",
                answers(line_id="(a)"), today=TODAY)

    # ----------------------------------------------------- bad input
    def test_609_4a_bad_input(self) -> None:
        with self.assertRaises(ValueError):
            home.record_proof_item(self.db, CASE, "", "letter", answers(),
                                   today=TODAY)
        with self.assertRaises(ValueError):
            home.record_proof_item(self.db, CASE, "A thing", "hologram",
                                   answers(), today=TODAY)
        with self.assertRaises(ValueError):
            home.record_proof_item(self.db, CASE, "A thing", "letter",
                                   answers(can_come="maybe"), today=TODAY)
        with self.assertRaises(ValueError):
            home.record_proof_item(self.db, CASE, "A thing", "letter",
                                   answers(fact_or_opinion="both"),
                                   today=TODAY)
        with self.assertRaises(ValueError):
            home.record_proof_item(self.db, "MATTER-SYNTH-9999", "A thing",
                                   "letter", answers(), today=TODAY)

    # ------------------------------------------------------ the page
    def test_609_4a_through_the_page(self) -> None:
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
            self.assertIn("Does this count?", html)
            self.assertIn('id="proof-record-go"', html)

            info = call("proof_info")
            self.assertEqual(info["sources"]["hearsay"]["name"],
                             "Hearsay evidence")
            item = call("proof_record", title="A letter from my mother",
                        kind="letter",
                        answers=answers(made_by="Jane Roe's mother",
                                        saw_it="Jane Roe's mother",
                                        can_come="no"))
            self.assertEqual(item["status"], "RECORDED")
            self.assertIn("HEARSAY",
                          [flag["code"] for flag in item["flags"]])
            view = call("proof_view")
            self.assertEqual(len(view["items"]), 1)
            self.assertEqual(view["items"][0]["title"],
                             "A letter from my mother")

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.request("POST", "/api/legal/app/workspace",
                         json.dumps({"op": "proof_record", "case_id": CASE,
                                     "title": "A thing", "kind": "hologram",
                                     "answers": answers()}),
                         {"Content-Type": "application/json",
                          "Origin": f"http://127.0.0.1:{port}"})
            reply = conn.getresponse()
            payload = json.loads(reply.read())
            conn.close()
            self.assertEqual(reply.status, 400, payload)
        finally:
            ready.server.shutdown()
            thread.join(10)


if __name__ == "__main__":
    unittest.main()
