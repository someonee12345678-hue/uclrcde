"""Tests for say what it is, and the small ones (apccs #612, B26 job 7).

Run standalone from the code/ folder:  python3 test_uclrcde_say.py

The label test is the issue's own: take the label off one made-up
screen and the walk fails and names the screen. The feedback test is
the issue's: a made-up name, phone number and file number all come
out before sending. The screen-reader walk runs over the real page.
All data is made up.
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
import uclrcde_say as say
import uclrcde_teacher as teacher
import uclrcde_ui as ui

TODAY = "2026-12-26"
CASE = "MATTER-SYNTH-0001"
UI_DIR = Path(__file__).resolve().parent.parent / "ui"
PAGE = (UI_DIR / "app2.html").read_text(encoding="utf-8")


class SayTests(unittest.TestCase):

    def test_612_label_on_every_page_screen(self) -> None:
        result = say.check_labels(PAGE)
        self.assertTrue(result["ok"], result["problems"])
        self.assertEqual(len(result["checked"]), 3)

    def test_612_label_removed_from_one_screen_fails_and_names_it(self) -> None:
        """The issue's test: remove the label from one made-up screen;
        the walk fails and names that screen."""
        doctored = PAGE.replace(
            '<p class="ai-label">' + say.AI_LABEL + "</p>\n<h2>Ask in your own words</h2>",
            "<h2>Ask in your own words</h2>", 1)
        self.assertNotEqual(doctored, PAGE)
        result = say.check_labels(doctored)
        self.assertFalse(result["ok"])
        self.assertTrue(any("Ask in your own words" in problem
                            for problem in result["problems"]), result["problems"])

    def test_612_checker_disagreement_words(self) -> None:
        closed = say.annotate_gate({"gate": {"status": "CLOSED", "failed": []}})
        self.assertEqual(closed["gate"]["checker_line"],
                         "Another AI program disagrees.")
        self.assertNotIn("reviewed", closed["gate"]["checker_note"].lower()
                         .replace("reviewed or approved", ""))
        opened = say.annotate_gate({"gate": {"status": "OPEN"}})
        self.assertNotIn("checker_line", opened["gate"])

    def test_612_lawyer_list_has_reasons_and_sources(self) -> None:
        view = say.lawyer_list()
        self.assertGreaterEqual(len(view["entries"]), 5)
        for entry in view["entries"]:
            self.assertTrue(entry["reason"])
            self.assertTrue(entry["who"])
            self.assertIn(entry["source"]["owner"],
                          ("Provincial Court of British Columbia",
                           "People's Law School (Unbundled Legal Services)"))
            self.assertTrue(entry["source"]["url"].startswith("https://"))
            self.assertEqual(entry["source"]["checked"], TODAY)

    def test_612_ai_in_court_line(self) -> None:
        view = say.ai_in_court()
        self.assertTrue(view["show_before_printing"])
        self.assertIn("disclose", view["must"])
        self.assertIn("I used an AI program", view["line_you_can_use"])
        self.assertEqual(view["source"]["owner"],
                         "Provincial Court of British Columbia")

    def test_612_trust_checks_on_a_stored_entry(self) -> None:
        import uclrcde_library_data as library_data

        by_id = {entry["id"]: entry for entry in library_data.LIBRARY_SEED}
        view = say.trust_checks(by_id["scc-self"])
        answers = {row["check"]: row["answer"] for row in view["checks"]}
        self.assertEqual(answers["Is it about BC?"], "NO")
        self.assertEqual(answers["Who wrote it?"], "Supreme Court of Canada")
        self.assertEqual(answers["What is its date?"], "2026-12-25")
        with self.assertRaises(ValueError):
            say.trust_checks({"name": "no id"})

    def test_612_feedback_takes_out_name_phone_and_file_number(self) -> None:
        """The issue's test: a feedback message with a made-up name,
        phone number and file number shows all three taken out."""
        text = ("I am Jane Roe and my number is 604-555-0134. "
                "My court file is SC-2026-011335 and the print button is hard to find.")
        view = say.feedback_preview(text, ["Jane Roe"], ["SC-2026-011335"])
        sent = view["send_text"]
        self.assertNotIn("Jane Roe", sent)
        self.assertNotIn("604-555-0134", sent)
        self.assertNotIn("SC-2026-011335", sent)
        self.assertIn("print button is hard to find", sent)
        self.assertGreaterEqual(view["removed"].get("NAME", 0), 1)
        self.assertGreaterEqual(view["removed"].get("PHONE", 0), 1)
        self.assertGreaterEqual(view["removed"].get("TERM", 0), 1)

    def test_612_translation_is_a_draft_and_english_counts(self) -> None:
        view = say.translation_view("The hearing is on Friday.",
                                    "L'audience est vendredi.", "French")
        self.assertTrue(view["draft"])
        self.assertFalse(view["for_court"])
        self.assertIn("English is what counts", view["banner"])
        self.assertEqual(view["english"], "The hearing is on Friday.")
        with self.assertRaises(ValueError):
            say.translation_view("", "x", "French")

    def test_612_screen_reader_walk_over_the_real_page(self) -> None:
        """The issue's test: a walk through every screen with the names
        a screen reader would say."""
        walk = say.screen_reader_walk(PAGE)
        self.assertTrue(walk["ok"], walk["problems"])
        self.assertGreater(len(walk["controls"]), 100)
        self.assertTrue(all(control["name"] for control in walk["controls"]))
        for screen in ("askbox", "answerbox", "prepbox", "drivebox", "saybox"):
            self.assertIn(screen, walk["screens"])


class SayPageTests(unittest.TestCase):
    """The say ops, and the lesson-page label, through the real page."""

    def test_612_through_the_page(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = str(root / "workspace.db")
            core.init_uclrcde_db_and_register_matter(
                db, CASE, "Jane Roe v. John Doe (made-up)", "BC",
                "Provincial Court", "RESPONDENT")
            teacher.seed_builtin_lessons(
                db, CASE, today=TODAY, approved_by="Jane Roe")
            first = teacher.builtin_lessons(TODAY)[0]
            lesson_doc = "LESSON-" + str(first["lesson_id"]).upper()
            config = {"db_path": db, "ui_dir": str(UI_DIR), "port": 0}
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
                             json.dumps({"op": op, "case_id": CASE, **fields}),
                             {"Content-Type": "application/json",
                              "Origin": f"http://127.0.0.1:{port}"})
                reply = conn.getresponse()
                body = json.loads(reply.read().decode("utf-8"))
                conn.close()
                return reply.status, body

            status, view = call("say_lawyer")
            self.assertEqual(status, 200, view)
            self.assertGreaterEqual(len(view["entries"]), 5)
            status, view = call("say_ai_court")
            self.assertEqual(status, 200, view)
            self.assertTrue(view["show_before_printing"])
            status, view = call("say_trust", entry_id="scc-self")
            self.assertEqual(status, 200, view)
            self.assertEqual(len(view["checks"]), 4)
            status, view = call("say_feedback",
                                text="I am Jane Roe, 604-555-0134, file SC-2026-011335.",
                                names="Jane Roe", terms="SC-2026-011335")
            self.assertEqual(status, 200, view)
            self.assertNotIn("Jane Roe", view["send_text"])
            self.assertNotIn("604-555-0134", view["send_text"])
            self.assertNotIn("SC-2026-011335", view["send_text"])
            status, view = call("say_translation", english="The hearing is on Friday.",
                                translated="L'audience est vendredi.", language="French")
            self.assertEqual(status, 200, view)
            self.assertTrue(view["draft"])
            status, view = call("say_screens")
            self.assertEqual(status, 200, view)
            self.assertTrue(view["labels"]["ok"], view["labels"])
            self.assertTrue(view["walk"]["ok"], view["walk"]["problems"][:3])
            if lesson_doc:
                status, view = call("teacher_page", lesson_doc_id=lesson_doc,
                                    today=TODAY)
                self.assertEqual(status, 200, view)
                self.assertIn(say.AI_LABEL, view["html"])


if __name__ == "__main__":
    unittest.main()
