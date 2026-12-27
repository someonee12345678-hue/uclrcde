"""Tests for the home page ask box (B26 job 2a, apccs #607).

Run standalone from the code/ folder:  python3 test_uclrcde_home.py

The corpus is built in the open, the same way the issue's experiment
was: two locked documents whose passages are the rules the questions
point at. Five rules (PCFR 28, 29, 110, 118 and FLA 233) carry their
real text, from uclrcde_route's locked extracts. Every other rule's
passage is the law's-words text of the plain-word entries that point
at it, copied from the issue — a stand-in corpus, because the real
481-rule corpus lives in a private copy of the engine, not in this
repository. Scores on the real texts are NOT CHECKED here; the
issue records Claude's private-copy measurement (31 of 40 in the
top 3 with the list). What these tests prove is the pipeline through
the page: pattern match, translation shown as not checked, top three,
plain refusal, honest no-match.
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
import uclrcde_passages as passages
import uclrcde_route as route
import uclrcde_ui as ui

CASE = "MATTER-SYNTH-0001"
TODAY = "2026-12-25"
_REAL_TEXT_REFS = {"pcfr-028", "pcfr-029", "pcfr-110", "pcfr-118", "fla-233"}


def build_corpus(db: str) -> None:
    """Lock the two test documents into a fresh case and index them."""
    core.init_uclrcde_db_and_register_matter(
        db, CASE, "Synthetic home matter", "BC", "Provincial Court", "RESPONDENT")
    words_by_ref: dict[str, list[str]] = {}
    for entry in home.PLAIN_WORD_ENTRIES:
        for ref in entry["targets"]:
            words_by_ref.setdefault(ref, []).append(entry["words"])
    pcfr_parts = [route.PCFR_EXTRACT_TEXT]
    fla_parts = [route.FLA_EXTRACT_TEXT]
    for ref in sorted(words_by_ref):
        if ref in _REAL_TEXT_REFS:
            continue
        family, section = home._ref_parts(ref)
        text = " ".join(words_by_ref[ref])
        if family == "pcfr":
            pcfr_parts.append(f"Rule {section}\n{text}")
        else:
            fla_parts.append(f"Section {section}\n{text}")
    core.ingest_and_lock_legal_source_document(
        db, CASE, "PCFR-120-2020-HOME-TEST",
        "Provincial Court Family Rules (test corpus)",
        "\n\n".join(pcfr_parts), "REGULATION")
    core.ingest_and_lock_legal_source_document(
        db, CASE, "FLA-SBC-2011-HOME-TEST", "Family Law Act (test corpus)",
        "\n\n".join(fla_parts), "ACT")
    passages.index_document(db, CASE, "PCFR-120-2020-HOME-TEST")
    passages.index_document(db, CASE, "FLA-SBC-2011-HOME-TEST")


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


class UclrcdeHomeTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.db = os.path.join(cls.temp.name, "home.db")
        build_corpus(cls.db)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def ask(self, question: str) -> dict:
        return home.ask_in_your_own_words(self.db, CASE, question, today=TODAY)

    # ---------------------------------------------------------- 2a core
    def test_607_2a_forty_questions_top_three(self) -> None:
        """The issue's bar: at least 30 of the 40 questions have the
        right rule in the top 3. The number is reported whatever it is."""
        first, top3, misses = _score(
            home.QUESTIONS_40, lambda q: self.ask(q))
        print(f"\n40 questions (stand-in corpus): right rule first {first}/40, "
              f"in top 3 {top3}/40; misses: {misses}")
        self.assertGreaterEqual(top3, 30)

    def test_607_2a_held_out_questions_reported_separately(self) -> None:
        """Twenty questions written by someone who had not seen the
        list. No bar is set here — the numbers are reported as they
        fall — but every answer must be well-formed: at most three
        rules, each with a guide and a person, or an honest no-match
        with the map and a person."""
        first, top3, misses = _score(
            home.HELD_OUT_QUESTIONS, lambda q: self.ask(q))
        scored = [q for q in home.HELD_OUT_QUESTIONS if q["right"]]
        print(f"\nheld-out questions (stand-in corpus): right rule first "
              f"{first}/{len(scored)} scored, in top 3 {top3}/{len(scored)}; "
              f"misses: {misses}")
        for item in home.HELD_OUT_QUESTIONS:
            result = self.ask(item["question"])
            self.assertIn(result["status"], ("OK", "NO_MATCH", "REFUSED"))
            self.assertLessEqual(len(result.get("answers", [])), 3)
            for answer in result.get("answers", []):
                self.assertTrue(answer["guide"], answer)
                self.assertTrue(answer["person"], answer)
            if result["status"] == "NO_MATCH":
                self.assertEqual(len(result["map"]["stops"]), 12)
                self.assertTrue(result["person"])

    def test_607_2a_answer_shape_and_not_checked(self) -> None:
        result = self.ask("How long do I have to answer the papers I got?")
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["answers"][0]["ref"], "pcfr-028")
        self.assertIn("Form 6", result["answers"][0]["text"])
        self.assertLessEqual(len(result["answers"]), 3)
        self.assertTrue(result["matched"])
        for shown in result["matched"]:
            self.assertEqual(shown["shown_as"], "not checked")
            self.assertFalse(shown["certified"])
        for answer in result["answers"]:
            self.assertTrue(answer["guide"]["url"].startswith("https://"))
            self.assertTrue(answer["person"]["name"])
            self.assertIn("not legal advice", result["notice"])

    def test_607_2a_list_loads_uncertified_until_a_person_certifies(self) -> None:
        loaded = home.load_plain_word_list(self.db, CASE)
        self.assertEqual(loaded["shown_as"], "not checked")
        entry = home.PLAIN_WORD_ENTRIES[0]
        self.assertFalse(home._entry_certified(self.db, entry))
        with self.assertRaises(ValueError):
            passages.certify_term(self.db, entry["words"], "")
        passages.certify_term(self.db, entry["words"], "Jane Roe")
        self.assertTrue(home._entry_certified(self.db, entry))
        result = self.ask("How long do I have to answer the papers I got?")
        shown = {m["laws_words"]: m["shown_as"] for m in result["matched"]}
        self.assertEqual(shown[entry["words"]], "certified")

    def test_607_2a_outcome_question_refused_in_plain_words(self) -> None:
        result = self.ask("What will the judge decide?")
        self.assertEqual(result["status"], "REFUSED")
        self.assertIn("can't say what a judge will decide", result["message"])
        self.assertTrue(result["person"])
        kept = home.unanswered_questions(self.db, CASE)["questions"]
        self.assertIn("What will the judge decide?",
                      [item["question"] for item in kept])

    def test_607_2a_no_match_says_so_and_keeps_the_question(self) -> None:
        result = self.ask("What is the weather like in July?")
        self.assertEqual(result["status"], "NO_MATCH")
        self.assertIn("Nothing in the rules stored on this phone fits",
                      result["message"])
        self.assertEqual(len(result["map"]["stops"]), 12)
        self.assertEqual(result["person"]["name"], "Family Justice Centres")
        kept = home.unanswered_questions(self.db, CASE)["questions"]
        self.assertIn("What is the weather like in July?",
                      [item["question"] for item in kept])

    def test_607_2a_feedback_leaves_private_details_out(self) -> None:
        self.ask("What is the weather like in July?")
        self.ask("call me at 604-555-1234 about the weather")
        payload = home.feedback_payload(self.db, CASE)
        self.assertIn("What is the weather like in July?", payload["send"])
        self.assertEqual(len(payload["left_out"]), 1)
        self.assertIn("names and private details out first",
                      payload["left_out"][0]["reason"])

    # ------------------------------------------------------- word list
    def test_607_2a_glossary_first_three_and_sources(self) -> None:
        result = home.glossary()
        words = [entry["word"] for entry in result["words"]]
        self.assertEqual(words[:3], ["served", "applicant", "hearsay"])
        for entry in result["words"]:
            self.assertTrue(entry["meaning"])
            self.assertTrue(entry["source_url"].startswith("https://"))
            self.assertEqual(entry["status"], "NOT CHECKED")

    def test_607_2a_whos_who_can_and_cannot(self) -> None:
        people = home.whos_who()["people"]
        self.assertEqual([p["role"] for p in people], [
            "judge", "clerk", "registry", "sheriff", "duty counsel",
            "family justice counsellor", "the other side's lawyer"])
        for person in people:
            self.assertTrue(person["can_tell_you"])
            self.assertTrue(person["cannot_tell_you"])

    # ------------------------------------------------------ the page
    def test_607_2a_questions_through_the_page(self) -> None:
        """The 40 questions through the real page: the app served on
        127.0.0.1, each question POSTed to the workspace the way
        app2.js sends it. Same bar as the direct run: 30 in top 3."""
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
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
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
            print(f"\n40 questions through the page: right rule first "
                  f"{first}/40, in top 3 {top3}/40; misses: {misses}")
            self.assertGreaterEqual(top3, 30)
            refused = ask_via_page("What will the judge decide?")
            self.assertEqual(refused["status"], "REFUSED")
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.request("POST", "/api/legal/app/workspace",
                         json.dumps({"op": "home_glossary", "case_id": CASE}), {
                             "Content-Type": "application/json",
                             "Origin": f"http://127.0.0.1:{port}"})
            reply = conn.getresponse()
            payload = json.loads(reply.read())
            conn.close()
            self.assertEqual(reply.status, 200)
            self.assertEqual(payload["words"][0]["word"], "served")
        finally:
            ready.server.shutdown()
            thread.join(10)


# ------------------------------------------------------------- job 2b
import uclrcde_case_spine as spine
import uclrcde_packet as packet
import uclrcde_route as route
import uclrcde_ui_route as ui_route


def build_rich_case(db: str) -> None:
    """A case with the route loaded, one paper, a timeline row with a
    checked quote, one done step and one open question."""
    core.init_uclrcde_db_and_register_matter(
        db, CASE, "Synthetic home matter", "BC", "Provincial Court", "RESPONDENT")
    route.load_route(db, CASE)
    core.ingest_and_lock_legal_source_document(
        db, CASE, "DOC-SYNTH-1", "Made-up letter",
        "The blue folder is closed. I paid the made-up deposit on Monday.",
        "OWN_CASE")
    spine.add_thread(db, CASE, "TH-01", "claim", "The made-up deposit")
    spine.add_timeline_row(db, CASE, {
        "event_date": "2026-12-20", "date_certainty": "exact",
        "doc_date": "2026-12-19", "source_ref": "DOC-SYNTH-1 para 1",
        "verbatim_quote": "I paid the made-up deposit", "doc_type": "affidavit",
        "parties": ["respondent"], "threads": ["TH-01"],
        "significance": "Deposit paid.", "links": []})
    core.ingest_and_lock_legal_source_document(
        db, CASE, "MSG-SYNTH-1", "Incoming message",
        "Where is the blue folder?", packet._MESSAGE_TYPE)
    packet.sort_incoming_message(
        db, CASE, {"text": "Where is the blue folder?",
                   "message_id": "MSG-SYNTH-1"}, "QUESTION")
    ui_route.record_done_step(
        db, CASE, route.MAP_ID,
        {"kind": "DONE", "step_id": "safety-first", "done_on": "2026-12-24",
         "proof_doc_id": None, "proof_quote": None},
        "2026-12-24T09:00:00+00:00")


class UclrcdeHomePageTests(unittest.TestCase):

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = os.path.join(self.temp.name, "home2b.db")
        build_rich_case(self.db)

    def test_607_2b_overview_you_are_here(self) -> None:
        overview = home.home_overview(self.db, CASE)
        self.assertEqual(overview["status"], "OK")
        self.assertEqual(overview["stop"]["title"], "Which court and which law")
        self.assertEqual(overview["next_step"]["title"], "Before you file")
        self.assertIsInstance(overview["missing"], list)
        self.assertTrue(overview["missing"])
        self.assertFalse(overview["closed"])
        self.assertEqual(overview["deadlines_status"], "NOT CHECKED")

    def test_607_2b_cases_close_and_reopen_deletes_nothing(self) -> None:
        import sqlite3

        def paper_count(db):
            conn = sqlite3.connect(db)
            try:
                return conn.execute(
                    "SELECT COUNT(*) FROM source_documents WHERE case_id = ?",
                    (CASE,)).fetchone()[0]
            finally:
                conn.close()

        before = paper_count(self.db)
        cases = home.list_cases(self.db)["cases"]
        self.assertEqual([c["case_id"] for c in cases], [CASE])
        self.assertFalse(cases[0]["closed"])
        home.close_case(self.db, CASE, today=TODAY)
        self.assertTrue(home.list_cases(self.db)["cases"][0]["closed"])
        self.assertTrue(home.home_overview(self.db, CASE)["closed"])
        self.assertEqual(paper_count(self.db), before)
        home.reopen_case(self.db, CASE, today=TODAY)
        self.assertFalse(home.list_cases(self.db)["cases"][0]["closed"])
        self.assertEqual(paper_count(self.db), before)

    def test_607_2b_restart_file_rebuilds_the_case(self) -> None:
        """The issue's test: the restart file rebuilds the case on an
        empty phone, and the two match."""
        restart = home.build_restart_file(self.db, CASE, today=TODAY)
        self.assertEqual(restart["format"], "uclrcde-restart")
        self.assertTrue(restart["route"]["loaded"])
        self.assertEqual(len(restart["route"]["done_steps"]), 1)
        self.assertEqual(restart["stop_on_map"], "Which court and which law")
        self.assertEqual(len(restart["open_questions"]), 1)
        other = os.path.join(self.temp.name, "empty-phone.db")
        rebuilt = home.rebuild_case(other, restart, today=TODAY)
        self.assertEqual(rebuilt["status"], "REBUILT")
        self.assertEqual(rebuilt["problems"], [])
        again = home.build_restart_file(other, CASE, today=TODAY)
        self.assertEqual(
            sorted((p["doc_id"], p["sha256"]) for p in again["papers"]),
            sorted((p["doc_id"], p["sha256"]) for p in restart["papers"]))
        self.assertEqual(again["facts"], restart["facts"])
        self.assertEqual(again["open_questions"], restart["open_questions"])
        self.assertEqual(again["stop_on_map"], restart["stop_on_map"])
        self.assertEqual(again["timeline"], restart["timeline"])

    def test_607_2b_chat_length_warning_and_fresh_packet(self) -> None:
        small = home.check_chat_length(self.db, CASE, "a short chat")
        self.assertFalse(small["warning"])
        self.assertIsNone(small["fresh_packet"])
        copied = "\n".join(
            f"line {i} about the case and the papers and the hearing"
            for i in range(600))
        big = home.check_chat_length(
            self.db, CASE, copied, question="What is the next date?")
        self.assertTrue(big["warning"])
        self.assertGreaterEqual(big["chars"], home.CHAT_WARN_CHARS)
        self.assertEqual(big["forgotten_first"][0],
                         "line 0 about the case and the papers and the hearing")
        fresh = big["fresh_packet"]
        self.assertLess(fresh.index("RULES FIRST"), fresh.index("YOUR CASE"))
        self.assertLess(fresh.index("YOUR CASE"), fresh.index("YOUR QUESTION LAST"))
        self.assertIn("Rule 28", fresh)
        self.assertTrue(fresh.rstrip().endswith("What is the next date?"))

    def test_607_2b_research_branch_one_finding_with_source(self) -> None:
        started = home.start_research_branch(
            self.db, CASE, "Check whether the deposit rule changed", today=TODAY)
        self.assertEqual(started["branch_id"], "BRANCH-1")
        with self.assertRaises(ValueError):
            home.finish_research_branch(self.db, CASE, "BRANCH-1", "A finding.", "")
        recorded = home.finish_research_branch(
            self.db, CASE, "BRANCH-1", "It did not change.",
            "Made-up registry page, read 2026-12-25", today=TODAY)
        self.assertEqual(recorded["status"], "RECORDED")
        again = home.finish_research_branch(
            self.db, CASE, "BRANCH-1", "A different finding.",
            "Another source", today=TODAY)
        self.assertEqual(again["status"], "ALREADY_RECORDED")
        self.assertEqual(again["finding"], "It did not change.")
        findings = home.research_findings(self.db, CASE)["findings"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["source"], "Made-up registry page, read 2026-12-25")
        with self.assertRaises(ValueError):
            home.finish_research_branch(self.db, CASE, "BRANCH-99", "X.", "Y.")

    def test_607_2b_home_page_ops_through_the_page(self) -> None:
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
            overview = call("home_overview")
            self.assertEqual(overview["stop"]["title"], "Which court and which law")
            self.assertEqual(call("home_cases")["cases"][0]["case_id"], CASE)
            self.assertTrue(call("home_close")["closed"])
            self.assertFalse(call("home_reopen")["closed"])
            restart = call("home_restart")
            self.assertEqual(restart["format"], "uclrcde-restart")
            started = call("home_branch_start", note_text="A side note")
            finished = call("home_branch_finish", branch_id=started["branch_id"],
                            finding="Found it.", source="A made-up page")
            self.assertEqual(finished["status"], "RECORDED")
            self.assertEqual(len(call("home_findings")["findings"]), 1)
            chat = call("home_chat_check", copied_text="x" * (home.CHAT_WARN_CHARS + 1),
                        question="What is the next date?")
            self.assertTrue(chat["warning"])
            self.assertTrue(chat["fresh_packet"].rstrip().endswith("What is the next date?"))
        finally:
            ready.server.shutdown()
            thread.join(10)


if __name__ == "__main__":
    unittest.main()
