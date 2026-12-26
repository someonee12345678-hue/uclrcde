"""Tests for uclrcde_home's B26 job 5 layer (apccs #610): be ready
for anything that could happen -- preparation cards with sources
(or an honest no-source and a person to call), get-ready ticks,
the person's own words, fitting picks that hide and never delete,
a practise check against the confirmed facts that keeps nothing
and gives no mark, the two-page print, the after page, and the
practice-guide signing path. Made-up data only.
Run standalone: python3 test_uclrcde_prep.py
"""

import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_core as core
import uclrcde_home as home
import uclrcde_ui as ui

FACT1 = ("Jane Roe paid $250.00 to John Doe on 2026-03-04 for the "
         "school trip deposit.")
FACT2 = "The school trip was on 2026-03-20 in Burnaby."
SIGNER = {"role": "lawyer", "name": "Jane Roe"}
UNIQUE_ANSWER = "The deposit was paid on 2027-01-15, a day nobody recorded."


class UclrcdePrepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "prep.db")
        core.init_uclrcde_db_and_register_matter(
            self.db, "MATTER-SYNTH-0001", "Roe v Doe (made up)",
            "BC", "Provincial Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(
            self.db, "MATTER-SYNTH-0001", "SYNTH-LAW-1",
            "Made-up law (test only)",
            "Section 99 A made-up section\n"
            "(a) the first made-up thing\n"
            "(b) the second made-up thing\n", "ACT")
        self.case = "MATTER-SYNTH-0001"
        sheet = home.start_prove_sheet(
            self.db, self.case, "Repay the school trip deposit",
            "SYNTH-LAW-1", "99", today="2026-12-25")
        self.sheet = sheet["sheet_id"]
        home.record_prove_fact(self.db, self.case, self.sheet, FACT1)
        home.record_prove_fact(self.db, self.case, self.sheet, FACT2)

    def tearDown(self):
        self.tmp.cleanup()

    def cards(self, **kw):
        return home.prep_cards(self.db, self.case, **kw)["cards"]

    def test_610_every_card_has_a_dated_source_or_says_none(self):
        cards = self.cards()
        self.assertEqual(len(cards), 37)
        for card in cards:
            self.assertEqual(card["banner"], "This may never happen.")
            self.assertEqual(card["status"], "NOT CHECKED")
            if card["no_source"]:
                self.assertIsNone(card["source"])
                self.assertIsNotNone(card["person"])
            else:
                self.assertTrue(card["source"]["name"])
                self.assertTrue(card["source"].get("checked")
                                or card["source"].get("reviewed"))
        no_source = home.prep_info()["no_source_cards"]
        self.assertEqual(sorted(no_source),
                         ["case-named", "never-seen",
                          "their-lawyer-questions-you"])

    def test_610_no_you_should_or_predictions_anywhere(self):
        blob = json.dumps(home.prep_info(), sort_keys=True)
        blob += json.dumps(self.cards(), sort_keys=True)
        built = home.prep_print(
            self.db, self.case, "The order Jane Roe asks for.",
            ["Point one.", "Point two.", "Point three."],
            ["Blue folder - tab 1"], "Their best point is timing.")
        blob += "\n".join(built["pages"])
        practised = home.prep_practice(
            self.db, self.case, "When did that happen?",
            "It happened on 2026-03-04.")
        blob += json.dumps(practised, sort_keys=True)
        lowered = blob.lower()
        self.assertNotIn("you should", lowered)
        self.assertNotIn("you will win", lowered)
        self.assertNotIn("you will lose", lowered)
        html = open(os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "..", "ui", "app2.html"),
            encoding="utf-8").read()
        box = html[html.index('id="prepbox"'):]
        box = box[:box.index("</div>\n<form")]
        self.assertNotIn("you should", box.lower())
        self.assertNotIn("you will win", box.lower())

    def test_610_cards_sorted_before_room_after_then_stop(self):
        cards = self.cards()
        keys = [(["before", "room", "after"].index(card["when"]),
                 card["stop_number"]) for card in cards]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(cards[0]["when"], "before")
        self.assertEqual(cards[-1]["when"], "after")

    def test_610_own_words_ticks_and_bad_input(self):
        saved = home.prep_set_own_words(
            self.db, self.case, "opening",
            "I am asking for the deposit back.")
        self.assertEqual(saved["card"]["own_words"],
                         "I am asking for the deposit back.")
        ticked = home.prep_set_tick(self.db, self.case, "opening", 0, True)
        self.assertTrue(ticked["card"]["ticks"][0])
        self.assertFalse(ticked["card"]["ticks"][1])
        with self.assertRaises(ValueError):
            home.prep_set_own_words(self.db, self.case, "no-such-card", "x")
        with self.assertRaises(ValueError):
            home.prep_set_tick(self.db, self.case, "opening", 99, True)
        with self.assertRaises(ValueError):
            home.prep_set_tick(self.db, self.case, "opening", 0, "yes")
        with self.assertRaises(ValueError):
            home.prep_set_own_words(self.db, self.case, "opening", "  ")

    def test_610_fit_hides_and_never_deletes(self):
        home.prep_set_picked(self.db, self.case, "object", True)
        fits = self.cards(only_fits=True)
        self.assertEqual([card["card_id"] for card in fits], ["object"])
        self.assertEqual(len(self.cards()), 37)
        home.prep_set_picked(self.db, self.case, "object", False)
        self.assertEqual(self.cards(only_fits=True), [])

    def test_610_practice_catches_a_date_not_in_the_facts(self):
        result = home.prep_practice(
            self.db, self.case, "When did that happen?", UNIQUE_ANSWER)
        misses = [item["text"] for item in result["not_in_facts"]]
        self.assertIn("2027-01-15", misses)
        self.assertNotIn("score", result)
        self.assertNotIn("mark", result)
        clean = home.prep_practice(
            self.db, self.case, "When did that happen?",
            "It happened on 2026-03-04, and the trip was 2026-03-20.")
        self.assertEqual(clean["not_in_facts"], [])
        self.assertEqual(len(clean["in_facts"]), 2)
        with open(self.db, "rb") as handle:
            self.assertNotIn(UNIQUE_ANSWER.encode(), handle.read())
        with self.assertRaises(ValueError):
            home.prep_practice(self.db, self.case,
                                "A question nobody listed", "An answer.")

    def test_610_print_fits_two_pages_black_and_white(self):
        home.prep_set_picked(self.db, self.case, "opening", True)
        home.prep_set_own_words(self.db, self.case, "opening",
                                "I am asking for the deposit back.")
        built = home.prep_print(
            self.db, self.case, "That the deposit of $250.00 be repaid.",
            ["The deposit was paid.", "The trip was cancelled.",
             "No refund came."],
            ["Blue folder - tab 1: the receipt"],
            "Their best point is that the trip went ahead.")
        self.assertEqual(len(built["pages"]), 2)
        for page in built["pages"]:
            lines = page.split("\n")
            self.assertLessEqual(len(lines), built["page_lines"])
            for line in lines:
                self.assertLessEqual(len(line), built["line_width"])
            page.encode("ascii")
        page1, page2 = built["pages"]
        self.assertIn("deposit of $250.00 be repaid", page1)
        self.assertIn("I am asking for the deposit back.", page1)
        self.assertIn("best point is that the trip went ahead", page1)
        self.assertIn("Your Honour", page2)
        self.assertIn("All rise", page2)
        with self.assertRaises(ValueError):
            home.prep_print(self.db, self.case, "An order.",
                            ["Only one.", "Only two."], [],
                            "Their best point.")

    def test_610_after_notes_and_order(self):
        home.prep_record_note(
            self.db, self.case, "We will adjourn to June.",
            "The judge", "Adjourned to 2026-06-01.", True,
            today="2026-05-01")
        home.prep_record_note(
            self.db, self.case, "Pay $250.00 by June 1.",
            "The judge", "Payment ordered.", False, today="2026-05-01")
        home.prep_record_order(
            self.db, self.case, "John Doe pays Jane Roe $250.00.",
            "From the day it was made.",
            [{"date": "2026-06-01",
              "comes_from": "the judge's words in the room"}],
            today="2026-05-01")
        view = home.prep_after_view(self.db, self.case)
        self.assertEqual(view["notes"][0]["words_kind"], "from memory")
        self.assertEqual(view["notes"][1]["words_kind"], "exact words")
        self.assertEqual(view["orders"][0]["dates"][0]["date"],
                         "2026-06-01")
        self.assertIn("judge's words", view["orders"][0]["dates"][0]
                      ["comes_from"])
        with self.assertRaises(ValueError):
            home.prep_record_order(
                self.db, self.case, "An order.", "Now.",
                [{"date": "2026-02-29", "comes_from": "nowhere"}])

    def test_610_guides_stay_not_checked_until_a_lawyer_signs(self):
        guide = {"title": "Made-up hearing preparation guide",
                 "topic": "ignored, the layer sets its own",
                 "body": "Made-up preparation example.\n",
                 "source_repo": "example/made-up-practice-skill",
                 "commit": "abc123",
                 "path": "skills/bc-family-law/references/prep.md",
                 "licence": "MIT", "credit": "Example Writer"}
        imported = home.prep_import_guide(self.db, guide)
        self.assertEqual(imported["status"], "NOT CHECKED")
        listed = home.prep_guides(self.db)
        self.assertEqual(listed["guides"], [])
        self.assertEqual(listed["unsigned"],
                         ["Made-up hearing preparation guide"])
        self.assertEqual(listed["unsigned_status"], "NOT CHECKED")
        refused = home.prep_sign_guide(
            self.db, imported["guide_id"],
            {"role": "helper", "name": "Jo"}, "2026-11-30")
        self.assertEqual(refused["status"], "REFUSED")
        signed = home.prep_sign_guide(self.db, imported["guide_id"],
                                      SIGNER, "2026-11-30")
        self.assertEqual(signed["status"], "SIGNED")
        listed = home.prep_guides(self.db)
        self.assertEqual(len(listed["guides"]), 1)
        self.assertEqual(listed["guides"][0]["status"], "SIGNED")
        self.assertEqual(listed["unsigned"], [])

    def test_610_through_the_page(self):
        import http.client
        from pathlib import Path
        config = {"db_path": self.db,
                  "ui_dir": str(Path(__file__).resolve().parent.parent
                                / "ui"),
                  "port": 0}
        ready = threading.Event()
        thread = threading.Thread(
            target=ui.run_legal_server,
            args=(config, "127.0.0.1", 0, ready), daemon=True)
        thread.start()
        self.assertTrue(ready.wait(10))
        port = ready.server_port

        def call(op, expect=200, **fields):
            conn = http.client.HTTPConnection("127.0.0.1", port,
                                              timeout=30)
            conn.request(
                "POST", "/api/legal/app/workspace",
                json.dumps({"op": op, "case_id": self.case, **fields}),
                {"Content-Type": "application/json",
                 "Origin": "http://127.0.0.1:%d" % port})
            reply = conn.getresponse()
            payload = json.loads(reply.read())
            conn.close()
            self.assertEqual(reply.status, expect, payload)
            return payload

        page_conn = http.client.HTTPConnection("127.0.0.1", port,
                                               timeout=30)
        page_conn.request("GET", "/app2.html")
        reply = page_conn.getresponse()
        page = reply.read().decode("utf-8")
        page_conn.close()
        self.assertEqual(reply.status, 200)
        self.assertIn("Be ready for anything", page)
        self.assertIn('id="prepbox"', page)
        view = call("prep_cards")
        self.assertEqual(len(view["cards"]), 37)
        saved = call("prep_own_words", card_id="closing",
                     text="The deposit was paid and never repaid.")
        self.assertEqual(saved["card"]["own_words"],
                         "The deposit was paid and never repaid.")
        result = call("prep_practice",
                      question="When did that happen?",
                      answer=UNIQUE_ANSWER)
        self.assertIn("2027-01-15",
                      [i["text"] for i in result["not_in_facts"]])
        built = call("prep_print", order_wanted="Repay the deposit.",
                     points=["One.", "Two.", "Three."],
                     paper_locations=["Blue folder - tab 1"],
                     other_side_best="The trip went ahead.")
        self.assertEqual(len(built["pages"]), 2)
        call("prep_own_words", expect=400, card_id="no-such-card",
             text="x")


if __name__ == "__main__":
    print("Canary check: T = W -> compass")
    unittest.main(verbosity=2)
