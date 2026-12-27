"""Tests for "The package" (B26 job 4b, apccs #609).

Run standalone from the code/ folder:  python3 test_uclrcde_package.py

Made-up data only. The package is checked against the issue's tests:
a made-up package with one missing exhibit, one unused exhibit and
one wrong date has all three caught; a fact marked STATED BY YOU (the
person's own fact) can go in the person's own affidavit, and a fact
marked as somebody else's can't go in as first-hand; and a changed
page after the read-back closes the package again. The rules are the
stored sources: Rule 171 and Rule 173 of the Provincial Court Family
Rules and Practice Direction FAM 13, all NOT CHECKED.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_core as core
import uclrcde_document as document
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

FACT1 = "On 2026-12-01, I saw the blue folder on the kitchen table."
FACT2 = "The rent of $500 was paid on 2026-12-03."
FACT3 = "The letter arrived in a torn envelope."

DEPONENT = {"name": "Jane Roe",
            "address": "123 Example Street, Burnaby, British Columbia",
            "occupation": "shopkeeper", "relationship": "applicant"}


def build_case(db: str) -> None:
    core.init_uclrcde_db_and_register_matter(
        db, CASE, "Synthetic package matter", "BC", "Provincial Court",
        "APPLICANT")
    core.ingest_and_lock_legal_source_document(
        db, CASE, DOC, "Made-up law (test only)", SECTION, "ACT")


def proof_answers(**over):
    base = {"made_by": "Jane Roe", "made_on": "2026-12-01",
            "saw_it": "me", "can_come": "yes", "whole": "yes",
            "fact_or_opinion": "fact", "sheet_id": None, "line_id": ""}
    base.update(over)
    return base


class UclrcdePackageTests(unittest.TestCase):

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = os.path.join(self.temp.name, "package.db")
        build_case(self.db)
        sheet = home.start_prove_sheet(
            self.db, CASE, "A made-up order about the blue folder", DOC,
            "99", today=TODAY)
        self.sheet_id = sheet["sheet_id"]
        for fact in (FACT1, FACT2, FACT3):
            home.record_prove_fact(self.db, CASE, self.sheet_id, fact)
        photo = home.record_proof_item(
            self.db, CASE, "A photo of the blue folder", "photo",
            proof_answers(), today=TODAY)
        self.photo_id = photo["item_id"]
        letter = home.record_proof_item(
            self.db, CASE, "A letter from my mother", "letter",
            proof_answers(made_by="Jane Roe's mother",
                          saw_it="Jane Roe's mother", can_come="no"),
            today=TODAY)
        self.letter_id = letter["item_id"]

    def start(self) -> int:
        started = home.start_package(self.db, CASE, self.sheet_id,
                                     dict(DEPONENT), today=TODAY)
        return started["package_id"]

    # ------------------------------------------------------ the rules
    def test_609_4b_info_locks_the_rules_first(self) -> None:
        info = home.package_info()
        self.assertEqual(info["page_limit"], 25)
        for key in ("rule_171", "fam_13", "rule_173"):
            self.assertEqual(info["sources"][key]["status"],
                             "NOT CHECKED")
        self.assertIn("25 pages", info["sources"]["fam_13"]["note"])
        self.assertIn("never signs, swears, files or sends",
                      info["never_line"])
        self.assertEqual(info["registry_line"],
                         "The registry has the last word.")

    def test_609_4b_start_needs_the_whole_opening(self) -> None:
        for missing in ("name", "address", "occupation", "relationship"):
            bad = dict(DEPONENT)
            bad[missing] = "  "
            with self.assertRaises(ValueError):
                home.start_package(self.db, CASE, self.sheet_id, bad,
                                   today=TODAY)
        with self.assertRaises(ValueError):
            home.start_package(self.db, "MATTER-SYNTH-9999",
                               self.sheet_id, dict(DEPONENT),
                               today=TODAY)

    # ------------------------------------------------------ the affidavit
    def test_609_4b_affidavit_from_confirmed_facts_only(self) -> None:
        package_id = self.start()
        with self.assertRaises(ValueError):
            home.record_package_fact(
                self.db, CASE, package_id,
                "A fact I never entered anywhere.", "first-hand")
        home.record_package_fact(self.db, CASE, package_id, FACT1,
                                 "first-hand")
        with self.assertRaises(ValueError):
            home.record_package_fact(self.db, CASE, package_id, FACT1,
                                     "first-hand")
        built = home.build_package(self.db, CASE, package_id, 2,
                                   today=TODAY)
        self.assertEqual(built["status"], "BUILT")
        self.assertEqual(built["readback"], "MATCH")
        view = home.package_view(self.db, CASE, package_id)
        texts = [p["text"] for p in view["paragraphs"]]
        opening = [t for t in texts if t.startswith("I, Jane Roe")][0]
        self.assertIn("123 Example Street", opening)
        self.assertIn("shopkeeper", opening)
        self.assertIn("the applicant in this matter", opening)
        numbered = [p["text"] for p in view["paragraphs"]
                    if p["kind"] == "NUMBERED"]
        # A fact marked STATED BY YOU -- the person's own entered
        # fact -- goes in as their own, word for word.
        self.assertEqual(numbered, [FACT1])

    def test_609_4b_somebody_else_goes_in_as_information_and_belief(self) -> None:
        package_id = self.start()
        with self.assertRaises(ValueError):
            home.record_package_fact(self.db, CASE, package_id, FACT2,
                                     "somebody else")
        with self.assertRaises(ValueError):
            home.record_package_fact(self.db, CASE, package_id, FACT2,
                                     "somebody else",
                                     source_name="John Doe")
        home.record_package_fact(
            self.db, CASE, package_id, FACT2, "somebody else",
            source_name="John Doe",
            belief="he showed me the receipt")
        home.build_package(self.db, CASE, package_id, 2, today=TODAY)
        view = home.package_view(self.db, CASE, package_id)
        numbered = [p["text"] for p in view["paragraphs"]
                    if p["kind"] == "NUMBERED"]
        self.assertEqual(len(numbered), 1)
        self.assertTrue(numbered[0].startswith("I am told by John Doe"))
        self.assertIn("he showed me the receipt", numbered[0])
        self.assertIn(FACT2, numbered[0])

    def test_609_4b_somebody_else_cannot_go_in_as_first_hand(self) -> None:
        package_id = self.start()
        with self.assertRaises(ValueError):
            home.record_package_fact(
                self.db, CASE, package_id, FACT2, "somebody else",
                source_name="John Doe", belief="he showed me the receipt",
                first_hand=True)
        view = home.package_view(self.db, CASE, package_id)
        self.assertEqual(view["facts"], [])

    # ------------------------------------------------------ exhibits
    def test_609_4b_exhibits_lettered_in_mention_order(self) -> None:
        package_id = self.start()
        # The exhibits are added letter-first, photo-second, but the
        # affidavit mentions the letter second: mention order wins.
        home.record_package_exhibit(self.db, CASE, package_id,
                                    self.photo_id, 2)
        home.record_package_exhibit(self.db, CASE, package_id,
                                    self.letter_id, 3)
        home.record_package_fact(self.db, CASE, package_id, FACT1,
                                 "first-hand",
                                 exhibit_item_id=self.photo_id)
        home.record_package_fact(self.db, CASE, package_id, FACT3,
                                 "first-hand",
                                 exhibit_item_id=self.letter_id)
        built = home.build_package(self.db, CASE, package_id, 2,
                                   today=TODAY)
        self.assertEqual(built["flags"], [])
        self.assertEqual(built["letters"],
                         {str(self.photo_id): "A",
                          str(self.letter_id): "B"})
        ranges = {r["letter"]: r for r in built["page_ranges"]}
        self.assertEqual((ranges["A"]["page_start"],
                          ranges["A"]["page_end"]), (3, 4))
        self.assertEqual((ranges["B"]["page_start"],
                          ranges["B"]["page_end"]), (5, 7))
        self.assertEqual(built["total_pages"], 7)
        view = home.package_view(self.db, CASE, package_id)
        texts = [p["text"] for p in view["paragraphs"]]
        self.assertIn("Exhibit A — A photo of the blue folder: "
                      "pages 3 to 4.", texts)
        self.assertIn("Exhibit B — A letter from my mother: "
                      "pages 5 to 7.", texts)
        numbered = [p["text"] for p in view["paragraphs"]
                    if p["kind"] == "NUMBERED"]
        self.assertTrue(numbered[0].endswith(
            "This is shown in Exhibit A."))
        certificates = [t for t in texts
                        if t.startswith("This is Exhibit")]
        self.assertEqual(len(certificates), 2)
        self.assertIn("sworn (or affirmed) before me",
                      certificates[0])

    def test_609_4b_missing_and_unused_exhibits_are_flagged(self) -> None:
        package_id = self.start()
        # An exhibit in the package the affidavit never mentions.
        home.record_package_exhibit(self.db, CASE, package_id,
                                    self.photo_id, 2)
        # A mention of a piece of proof that is not in the package.
        home.record_package_fact(self.db, CASE, package_id, FACT3,
                                 "first-hand",
                                 exhibit_item_id=self.letter_id)
        built = home.build_package(self.db, CASE, package_id, 2,
                                   today=TODAY)
        codes = [flag["code"] for flag in built["flags"]]
        self.assertIn("EXHIBIT_NOT_MENTIONED", codes)
        self.assertIn("MENTION_WITHOUT_EXHIBIT", codes)
        view = home.package_view(self.db, CASE, package_id)
        self.assertEqual(view["exhibits_not_mentioned"],
                         [self.photo_id])
        self.assertEqual(view["mentions_without_exhibit"],
                         [self.letter_id])
        checklist = home.package_checklist(self.db, CASE, package_id)
        by_key = {i["key"]: i for i in checklist["items"]}
        self.assertFalse(by_key["exhibits_match"]["ok"])

    def test_609_4b_exhibit_bad_input(self) -> None:
        package_id = self.start()
        with self.assertRaises(ValueError):
            home.record_package_exhibit(self.db, CASE, package_id,
                                        9999, 2)
        with self.assertRaises(ValueError):
            home.record_package_exhibit(self.db, CASE, package_id,
                                        self.photo_id, 0)
        home.record_package_exhibit(self.db, CASE, package_id,
                                    self.photo_id, 2)
        with self.assertRaises(ValueError):
            home.record_package_exhibit(self.db, CASE, package_id,
                                        self.photo_id, 2)

    # ------------------------------------------------------ read-back
    def test_609_4b_wrong_date_is_caught_by_the_readback(self) -> None:
        package_id = self.start()
        home.record_package_fact(self.db, CASE, package_id, FACT1,
                                 "first-hand")
        home.build_package(self.db, CASE, package_id, 2, today=TODAY)
        view = home.package_view(self.db, CASE, package_id)
        corpus = "\n".join([FACT1, FACT2, FACT3,
                            "A photo of the blue folder",
                            "A letter from my mother",
                            *DEPONENT.values()])
        good = document.build_docx(view["paragraphs"])
        self.assertEqual(
            home.verify_package_bytes(good, view["paragraphs"],
                                      corpus)["status"], "MATCH")
        tampered = [dict(p) for p in view["paragraphs"]]
        for paragraph in tampered:
            if "2026-12-01" in paragraph["text"]:
                paragraph["text"] = paragraph["text"].replace(
                    "2026-12-01", "2026-12-02")
        data = document.build_docx(tampered)
        checked = home.verify_package_bytes(data, tampered, corpus)
        self.assertEqual(checked["status"], "DIFFERENT")
        self.assertIn("date not in the locked paper",
                      [p["check"] for p in checked["problems"]])
        self.assertIn("2026-12-02",
                      [p["detail"] for p in checked["problems"]])

    def test_609_4b_changed_page_after_readback_closes_package(self) -> None:
        package_id = self.start()
        home.record_package_fact(self.db, CASE, package_id, FACT1,
                                 "first-hand")
        home.build_package(self.db, CASE, package_id, 2, today=TODAY)
        self.assertEqual(
            home.package_view(self.db, CASE, package_id)["status"],
            "BUILT")
        # A change after the read-back: the package closes again.
        home.record_package_fact(self.db, CASE, package_id, FACT3,
                                 "first-hand")
        view = home.package_view(self.db, CASE, package_id)
        self.assertEqual(view["status"], "CLOSED")
        self.assertIsNone(view["docx_sha256"])
        # Rebuild, then change the stored file itself: also closed.
        home.build_package(self.db, CASE, package_id, 2, today=TODAY)
        self.assertEqual(
            home.package_view(self.db, CASE, package_id)["status"],
            "BUILT")
        conn = sqlite3.connect(self.db)
        conn.execute(
            "UPDATE affidavit_packages SET docx_b64 = ?"
            " WHERE package_id = ?",
            (base64.b64encode(document.build_docx(
                [{"kind": "PLAIN", "text": "A changed page."}]))
             .decode("ascii"), package_id))
        conn.commit()
        conn.close()
        view = home.package_view(self.db, CASE, package_id)
        self.assertEqual(view["status"], "CLOSED")

    # ------------------------------------------------------ the list
    def test_609_4b_ready_to_hand_in_list(self) -> None:
        package_id = self.start()
        home.record_package_fact(self.db, CASE, package_id, FACT1,
                                 "first-hand")
        home.build_package(self.db, CASE, package_id, 2, today=TODAY)
        checklist = home.package_checklist(self.db, CASE, package_id)
        by_key = {i["key"]: i for i in checklist["items"]}
        for key in ("blanks_filled", "pages_all_there",
                    "exhibits_match", "page_limit", "readback_ok"):
            self.assertTrue(by_key[key]["ok"], key)
            self.assertEqual(by_key[key]["checked_by"], "code")
        self.assertFalse(by_key["who_gets_one"]["ok"])
        self.assertFalse(checklist["ready"])
        self.assertEqual(checklist["registry_line"],
                         "The registry has the last word.")
        checklist = home.package_checklist(
            self.db, CASE, package_id,
            recipients=["The other party", "The court file"],
            ticks={"signed_in_front": True,
                   "copies_enough": True, "proof_they_got_it": True})
        self.assertTrue(checklist["ready"])
        self.assertEqual(checklist["total_pages"], 2)
        with self.assertRaises(ValueError):
            home.package_checklist(self.db, CASE, package_id,
                                   ticks={"teleported": True})

    def test_609_4b_over_the_page_limit_is_flagged(self) -> None:
        package_id = self.start()
        home.record_package_exhibit(self.db, CASE, package_id,
                                    self.photo_id, 30)
        home.record_package_fact(self.db, CASE, package_id, FACT1,
                                 "first-hand",
                                 exhibit_item_id=self.photo_id)
        built = home.build_package(self.db, CASE, package_id, 2,
                                   today=TODAY)
        self.assertTrue(built["over_page_limit"])
        self.assertIn("OVER_PAGE_LIMIT",
                      [flag["code"] for flag in built["flags"]])
        checklist = home.package_checklist(self.db, CASE, package_id)
        by_key = {i["key"]: i for i in checklist["items"]}
        self.assertFalse(by_key["page_limit"]["ok"])
        self.assertFalse(checklist["ready"])

    def test_609_4b_build_needs_facts_and_real_pages(self) -> None:
        package_id = self.start()
        with self.assertRaises(ValueError):
            home.build_package(self.db, CASE, package_id, 2,
                               today=TODAY)
        home.record_package_fact(self.db, CASE, package_id, FACT1,
                                 "first-hand")
        with self.assertRaises(ValueError):
            home.build_package(self.db, CASE, package_id, 0,
                               today=TODAY)

    # ------------------------------------------------------ the page
    def test_609_4b_through_the_page(self) -> None:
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
            self.assertIn("The package", html)
            self.assertIn('id="package-build-go"', html)

            info = call("package_info")
            self.assertEqual(info["page_limit"], 25)
            started = call("package_start", sheet_id=self.sheet_id,
                           deponent=dict(DEPONENT))
            package_id = started["package_id"]
            call("package_exhibit", package_id=package_id,
                 item_id=self.photo_id, pages=2)
            call("package_fact", package_id=package_id, fact=FACT1,
                 source="first-hand", exhibit_item_id=self.photo_id)
            built = call("package_build", package_id=package_id,
                         affidavit_pages=2)
            self.assertEqual(built["status"], "BUILT")
            self.assertEqual(built["letters"],
                             {str(self.photo_id): "A"})
            view = call("package_view", package_id=package_id)
            self.assertEqual(view["status"], "BUILT")
            checklist = call("package_checklist", package_id=package_id)
            self.assertFalse(checklist["ready"])

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.request("POST", "/api/legal/app/workspace",
                         json.dumps({"op": "package_fact",
                                     "case_id": CASE,
                                     "package_id": package_id,
                                     "fact": "A fact I never entered.",
                                     "source": "first-hand"}),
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
