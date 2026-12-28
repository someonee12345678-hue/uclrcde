"""Tests for the shipped law (B32 job 3, apccs #626).

Run standalone from the code/ folder:  python3 test_uclrcde_law.py

The law here is the real shipped text (uclrcde_law_texts): the full
Provincial Court Family Rules and Family Law Act read from the
official consolidations on BC Laws. A fresh app is a fresh database;
the case is started the way a person's case starts (law_start), and
the 40 first-timer questions are asked through the real page, the
issue's own test. The held-out questions (written by someone who had
not seen the word list) are reported separately, as the issue asks.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_core as core
import uclrcde_home as home
import uclrcde_law as law
import uclrcde_law_fetch as fetch
import uclrcde_law_texts as texts
import uclrcde_route as route
import uclrcde_ui as ui

CASE = "MATTER-SYNTH-0001"
TODAY = "2026-12-28"
NAMED_THREE = (
    "my ex took the kids and wont bring them back can i get an urgent hearing",
    "i cant make my court date can i change it or will i lose",
    "i want to move to alberta with my daughter does her dad have to agree",
)


def _score(questions, ask) -> tuple[int, int, list]:
    first = top3 = 0
    misses = []
    for item in questions:
        result = ask(item["question"])
        refs = [a["ref"] for a in result.get("answers", [])]
        if item["right"] and refs and refs[0] in item["right"]:
            first += 1
        if item["right"] and any(ref in item["right"] for ref in refs):
            top3 += 1
        elif item["right"]:
            misses.append((item["question"], item["right"], refs))
    return first, top3, misses


class UclrcdeBatch32LawTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        print("Canary check: T = W -> compass")
        cls.temp = tempfile.TemporaryDirectory()
        cls.db = os.path.join(cls.temp.name, "fresh.db")
        cls.started = law.start_family_case(
            cls.db, CASE, "Synthetic fresh matter", today=TODAY)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def ask(self, question: str, today: str = TODAY) -> dict:
        return home.ask_question(self.db, CASE, question, today=today)

    # ---------------------------------------------------------- point 1: ship the law
    def test_626_shipped_texts_match_their_fingerprints(self) -> None:
        checked = law.verify_texts()
        self.assertEqual(checked["status"], "OK")
        pcfr = fetch.split_shipped_text(texts.PCFR_TEXT, "pcfr")
        fla = fetch.split_shipped_text(texts.FLA_TEXT, "fla")
        print(f"\nshipped law: PCFR {len(pcfr)} rules, FLA {len(fla)} sections")
        self.assertGreaterEqual(len(pcfr), 190)
        self.assertGreaterEqual(len(fla), 280)
        # The shipped words are the official words: Rule 28 (4) and
        # section 233 (2) must carry the locked route extracts' text.
        by_num = {p["num"]: p["text"] for p in pcfr}
        self.assertIn("must be filed by a party within 30 days",
                      by_num["28"])
        self.assertIn("file a reply in Form 6", by_num["28"])
        fla_by_num = {p["num"]: p["text"] for p in fla}
        self.assertIn("The time limit for starting an appeal is 40 days",
                      fla_by_num["233"])
        status = law.law_status(TODAY)
        self.assertEqual(status["laws"][0]["current_to"], "2026-12-22")
        self.assertEqual(status["laws"][1]["current_to"], "2026-12-15")
        self.assertIn("bclaws", status["laws"][0]["source_url"])

    def test_626_tampered_text_is_refused(self) -> None:
        original = law._LAWS[0]
        try:
            law._LAWS = ({**original, "text": original["text"] + "x"},) + law._LAWS[1:]
            with self.assertRaises(ValueError) as caught:
                law.verify_texts()
            self.assertTrue(str(caught.exception).startswith("LAW_TEXT_CHANGED"))
        finally:
            law._LAWS = (original,) + law._LAWS[1:]

    # ---------------------------------------------------------- point 2: loads by itself
    def test_626_case_start_loads_law_words_route_and_map(self) -> None:
        started = self.started
        self.assertEqual(started["status"], "STARTED")
        self.assertEqual(started["law"]["status"], "LOADED")
        indexed = dict()
        for item in started["law"]["indexed"]:
            indexed.update(item)
        print(f"\npassages indexed once for the whole app: {indexed}")
        self.assertGreater(indexed["PCFR-120-2020-FULL"], 190)
        self.assertGreater(indexed["FLA-SBC-2011-FULL"], 280)
        self.assertGreater(started["word_list"]["terms_added"], 0)
        self.assertEqual(len(started["route_locked"]), 2)
        self.assertEqual(started["map_stops"], 12)
        again = law.start_family_case(self.db, CASE, "Synthetic fresh matter",
                                      today=TODAY)
        self.assertEqual(again["status"], "ALREADY_STARTED")
        self.assertEqual(again["law"]["status"], "ALREADY")
        self.assertEqual(again["word_list"]["terms_added"], 0)

    # ---------------------------------------------------------- the issue's page test
    def test_626_forty_questions_through_the_page(self) -> None:
        """A fresh app, the 40 questions, through the page: at
        least 35 with the right rule in the top three (apccs #626)."""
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

        def ask_via_page(question: str) -> dict:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            body = json.dumps({"op": "home_ask", "case_id": CASE,
                               "question": question})
            conn.request("POST", "/api/legal/app/workspace", body, {
                "Content-Type": "application/json",
                "Origin": f"http://127.0.0.1:{port}"})
            reply = conn.getresponse()
            payload = json.loads(reply.read())
            conn.close()
            self.assertEqual(reply.status, 200)
            return payload

        try:
            first, top3, misses = _score(home.QUESTIONS_40, ask_via_page)
            print(f"\n40 questions through the page (shipped law): right "
                  f"rule first {first}/40, in top 3 {top3}/40; misses: {misses}")
            self.assertGreaterEqual(top3, 35)
        finally:
            ready.server.shutdown()
            thread.join(10)

    # ---------------------------------------------------------- point 4: more ways of saying it
    def test_626_held_out_questions_reported_separately(self) -> None:
        scored = [q for q in home.HELD_OUT_QUESTIONS if q["right"]]
        first, top3, misses = _score(
            home.HELD_OUT_QUESTIONS, lambda q: self.ask(q))
        print(f"\nheld-out questions (shipped law): right rule first "
              f"{first}/{len(scored)}, in top 3 {top3}/{len(scored)}; "
              f"misses: {misses}")
        for item in home.HELD_OUT_QUESTIONS:
            result = self.ask(item["question"])
            self.assertIn(result["status"], ("OK", "NO_MATCH", "REFUSED"))
            self.assertLessEqual(len(result.get("answers", [])), 3)
        # The three questions the issue names must land in the top 3.
        for question in NAMED_THREE:
            item = next(q for q in home.HELD_OUT_QUESTIONS
                        if q["question"] == question)
            result = self.ask(question)
            refs = [a["ref"] for a in result.get("answers", [])]
            self.assertTrue(any(ref in item["right"] for ref in refs),
                            (question, refs))
        # The questions with no rule in the set are reported as they
        # fall — printed, never hidden.
        for item in home.HELD_OUT_QUESTIONS:
            if not item["right"]:
                result = self.ask(item["question"])
                print(f"no-rule question -> {result['status']}: "
                      f"{item['question'][:60]} "
                      f"{[a['ref'] for a in result.get('answers', [])]}")

    # ---------------------------------------------------------- point 3: fast
    def test_626_one_question_under_a_second_and_few_opens(self) -> None:
        opens = [0]
        original = core.open_uclrcde_db

        def counting(*args, **kwargs):
            opens[0] += 1
            return original(*args, **kwargs)

        core.open_uclrcde_db = counting
        home.core.open_uclrcde_db = counting
        law.core.open_uclrcde_db = counting
        try:
            start = time.perf_counter()
            result = self.ask("How long do I have to answer the papers I got?")
            seconds = time.perf_counter() - start
        finally:
            core.open_uclrcde_db = original
            home.core.open_uclrcde_db = original
            law.core.open_uclrcde_db = original
        print(f"\none question on the shipped law: {seconds:.2f}s, "
              f"database opened {opens[0]} times")
        self.assertEqual(result["status"], "OK")
        self.assertLess(seconds, 1.0)
        self.assertLessEqual(opens[0], 15)

    # ---------------------------------------------------------- point 5: a weak match is not an answer
    def test_626_weak_match_says_nothing_fits(self) -> None:
        for question in ("how do i renew my drivers licence and pay a parking ticket",
                         "what is the best recipe for pancakes with blueberries"):
            result = self.ask(question)
            self.assertEqual(result["status"], "NO_MATCH", question)
            self.assertEqual(result["answers"], [])
            self.assertEqual(len(result["map"]["stops"]), 12)
            self.assertTrue(result["person"])

    # ---------------------------------------------------------- point 7: the last-compared date
    def test_626_every_answer_shows_when_the_law_was_last_compared(self) -> None:
        result = self.ask("How long do I have to answer the papers I got?")
        self.assertEqual(result["law"]["last_compared"], texts.LAST_COMPARED)
        self.assertFalse(result["law"]["stale"])
        self.assertNotIn("law_warning", result)

    def test_626_sixty_one_days_without_a_check_warns_first(self) -> None:
        stale_day = "2027-03-01"  # 62 days after the 2026-12-28 comparison
        status = law.law_status(stale_day)
        self.assertTrue(status["stale"])
        self.assertGreater(status["days_since_check"], 60)
        for question, expected in (
                ("How long do I have to answer the papers I got?", "OK"),
                ("how do i renew my drivers licence", "NO_MATCH"),
                ("What will the judge decide?", "REFUSED")):
            result = self.ask(question, today=stale_day)
            self.assertEqual(result["status"], expected)
            self.assertEqual(next(iter(result)), "law_warning")
            self.assertIn("last compared with BC Laws", result["law_warning"])
            self.assertTrue(result["law"]["stale"])

    # ---------------------------------------------------------- bad input
    def test_626_bad_inputs(self) -> None:
        with self.assertRaises(ValueError):
            self.ask("   ")
        with self.assertRaises(ValueError) as caught:
            law.law_status("not-a-date")
        self.assertTrue(str(caught.exception).startswith("LAW_BAD_DATE"))


if __name__ == "__main__":
    unittest.main()
