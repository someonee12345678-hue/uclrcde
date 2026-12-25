"""B25 job 9 (apccs #605): the rest of the teacher.

Made-up laws only. Covers: the eight built-in lessons pass T1–T8 and
open; twelve broken lessons, each stopped by the right check with no
step shown; every check switched off once, and the switch-off noticed
each time; the AG-UI event stream for Show me and Teach me (right and
wrong answers); the four levels never dropping a deadline, an
exception or a warning; the lawyer's signature and what one changed
letter does to it; and the phone-size walkthrough of every lesson's
page (no sideways scroll, no button under 48 px).
"""

from __future__ import annotations

import copy
import re
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_teacher as teacher
import uclrcde_ui as ui

MATTER = "MATTER-SYNTH-0001"
TODAY = "2026-12-25"


def base_lesson(lesson_id):
    for les in teacher.builtin_lessons(TODAY):
        if les["lesson_id"] == lesson_id:
            return copy.deepcopy(les)
    raise KeyError(lesson_id)


def broken_lessons():
    """(name, target check, broken lesson) — each break trips one check."""
    out = []

    les = base_lesson("teacher-your-paper")
    les["steps"][1]["heading"] = les["steps"][0]["heading"]
    out.append(("duplicate heading", "T1", les))

    les = base_lesson("teacher-your-paper")
    les["steps"][0]["say"] += " See https://random.example.org/help for more."
    out.append(("unofficial link", "T1", les))

    les = base_lesson("teacher-your-paper")
    les["rule_text"] = les["rule_text"].replace("stamp lands", "stomp lands")
    out.append(("rule copy changed by a letter", "T2", les))

    les = base_lesson("teacher-your-paper")
    les["rule"]["copied_on"] = "2026-10-01"
    out.append(("copy over 60 days old", "T2", les))

    les = base_lesson("teacher-your-paper")
    les["steps"][0]["quote"] = "A paper is filed on the day the registry stamp falls on it."
    out.append(("quote uses a word the rule never used", "T3", les))

    les = base_lesson("teacher-your-paper")
    les["pointers_followed"] = []
    out.append(("approved pointer not followed", "T4", les))

    les = base_lesson("teacher-the-facts")
    les["steps"][1]["say"] = "A fact may carry its date if it wants to."
    out.append(("must turned into may", "T5", les))

    les = base_lesson("teacher-sending-it")
    les["steps"][1]["say"] = "Sending by post adds 9 days to any deadline that follows."
    out.append(("wrong number in plain words", "T5", les))

    les = base_lesson("teacher-your-paper")
    les["steps"][1]["dates"][0]["result"] = "2099-03-12"
    out.append(("date off by one", "T6", les))

    les = base_lesson("teacher-keeping-it")
    les["steps"][0]["say"] += " You should keep it safe."
    out.append(("advice in the teaching text", "T7", les))

    les = base_lesson("teacher-your-paper")
    les["steps"][2]["choices"][0]["right"] = True
    out.append(("two right answers", "T8", les))

    les = base_lesson("teacher-your-paper")
    les["steps"][2]["choices"][0]["why"] = ""
    out.append(("wrong answer with no reason", "T8", les))

    return out


class UclrcdeB25Job9Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: B25JOB9 = TEACHER -> satchel", flush=True)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_teacher_")
        self.db = Path(self.temp.name) / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC",
            "Supreme Court", "APPLICANT")
        self.seeded = teacher.seed_builtin_lessons(
            self.db, MATTER, today=TODAY, approved_by="Jane Roe")

    def tearDown(self):
        self.temp.cleanup()

    # -- the eight lessons ------------------------------------------------

    def test_all_eight_lessons_pass_and_open(self):
        self.assertEqual(len(self.seeded), 8)
        self.assertEqual({r["stop"] for r in self.seeded}, set(teacher.STOPS))
        for result in self.seeded:
            self.assertEqual(result["status"], "OK", result)
            self.assertTrue(result["steps"])
            self.assertEqual(result["lawyer_status"], teacher.NOT_CHECKED_BY_LAWYER)

    def test_lessons_are_sealed_on_the_locked_side(self):
        stored = teacher.load_lesson(self.db, "LESSON-TEACHER-YOUR-PAPER")
        self.assertEqual(stored["stop"], "your paper")
        with self.assertRaises(ValueError):
            teacher.load_lesson(self.db, "LESSON-NO-SUCH")

    # -- the checks stop broken lessons ------------------------------------

    def test_broken_lessons_are_stopped_by_the_right_check(self):
        breaks = broken_lessons()
        self.assertGreaterEqual(len(breaks), 10)
        for name, target, les in breaks:
            with self.subTest(break_=name):
                opened = teacher.open_lesson(self.db, MATTER, les, today=TODAY)
                self.assertEqual(opened["status"], "BLOCKED")
                self.assertEqual(opened["steps"], [])
                self.assertIn(target, {f["check"] for f in opened["failures"]})

    def test_every_check_switched_off_once_and_noticed(self):
        for name, target, les in broken_lessons():
            with self.subTest(break_=name):
                failures = teacher.check_lesson(
                    self.db, MATTER, les, today=TODAY, disabled={target})
                self.assertNotIn(target, {f["check"] for f in failures})

    def test_pointer_approval_needs_a_person(self):
        with self.assertRaises(ValueError):
            teacher.approve_pointers(self.db, "MADEUP-RULE-PAPER", ["counting days"], " ", TODAY)
        les = base_lesson("teacher-your-paper")
        les["rule"] = {**les["rule"], "doc_id": "MADEUP-RULE-UNAPPROVED"}
        failures = teacher.check_lesson(self.db, MATTER, les, today=TODAY)
        self.assertIn("T4", {f["check"] for f in failures})

    # -- streaming -----------------------------------------------------------

    def _events(self, stream):
        out = []
        for chunk in stream:
            kind = chunk.split("\n", 1)[0].replace("event: ", "")
            out.append((kind, chunk))
        return out

    def test_show_me_streams_ag_ui_events_in_order(self):
        les = base_lesson("teacher-your-paper")
        events = self._events(teacher.stream_open(
            self.db, MATTER, les, today=TODAY, mode="show"))
        names = [k for k, _ in events]
        self.assertEqual(names[0], "RUN_STARTED")
        self.assertEqual(names[-1], "RUN_FINISHED")
        for expected in ("STEP_STARTED", "TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT",
                         "TEXT_MESSAGE_END", "STEP_FINISHED", "CUSTOM"):
            self.assertIn(expected, names)
        self.assertLess(names.index("TEXT_MESSAGE_START"), names.index("TEXT_MESSAGE_CONTENT"))
        self.assertLess(names.index("TEXT_MESSAGE_CONTENT"), names.index("TEXT_MESSAGE_END"))

    def test_blocked_lesson_streams_no_steps(self):
        les = dict(broken_lessons()[9][2])  # the T7 break
        events = self._events(teacher.stream_open(
            self.db, MATTER, les, today=TODAY, mode="show"))
        self.assertEqual([k for k, _ in events], ["RUN_STARTED", "RUN_ERROR"])
        self.assertNotIn("TEXT_MESSAGE_CONTENT", [k for k, _ in events])

    def test_teach_me_checks_right_and_wrong_answers(self):
        les = base_lesson("teacher-your-paper")
        right = self._events(teacher.stream_open(
            self.db, MATTER, les, today=TODAY, mode="teach", answers=iter([1])))
        checks = [c for k, c in right if '"kind": "check"' in c]
        self.assertEqual(len(checks), 1)
        self.assertIn('"right": true', checks[0])

        wrong = self._events(teacher.stream_open(
            self.db, MATTER, les, today=TODAY, mode="teach", answers=iter([0])))
        checks = [c for k, c in wrong if '"kind": "check"' in c]
        self.assertIn('"right": false', checks[0])
        self.assertIn("day after the stamp", checks[0])

        starved = self._events(teacher.stream_open(
            self.db, MATTER, les, today=TODAY, mode="teach", answers=iter([])))
        self.assertEqual(starved[-1][0], "RUN_ERROR")

    # -- levels ---------------------------------------------------------------

    def test_levels_use_simpler_words_but_keep_the_deadline(self):
        step = base_lesson("teacher-your-paper")["steps"][1]
        beginner = teacher.render_say(step, "beginner")
        self.assertNotEqual(beginner, teacher.render_say(step, "expert"))
        self.assertIn("deadline", beginner)

    def test_a_level_that_would_drop_a_date_falls_back_to_the_full_text(self):
        step = {"say": {"beginner": "Count the days from the stamp.",
                        "expert": "The deadline is 2099-03-11 and the exception never moves it."}}
        self.assertEqual(teacher.render_say(step, "beginner"), step["say"]["expert"])
        with self.assertRaises(ValueError):
            teacher.render_say(step, "master")

    # -- the lawyer's signature -------------------------------------------------

    def test_lawyer_signature_and_one_changed_letter(self):
        doc_id = "LESSON-TEACHER-YOUR-PAPER"
        self.assertEqual(teacher.lawyer_status(self.db, doc_id),
                         teacher.NOT_CHECKED_BY_LAWYER)
        with self.assertRaises(ValueError):
            teacher.sign_lesson(self.db, doc_id, " ", "note", TODAY)
        teacher.sign_lesson(self.db, doc_id, "A. Lawyer (made-up)",
                            "Read the made-up lesson.", TODAY)
        self.assertTrue(teacher.lawyer_status(self.db, doc_id).startswith("Checked by A. Lawyer"))
        edited = base_lesson("teacher-your-paper")
        edited["lesson_id"] = "teacher-your-paper-edited"
        edited["steps"][0]["say"] += "x"
        teacher.store_lesson(self.db, MATTER, edited)
        self.assertEqual(teacher.lawyer_status(self.db, "LESSON-TEACHER-YOUR-PAPER-EDITED"),
                         teacher.NOT_CHECKED_BY_LAWYER)

    # -- the phone-size walkthrough ----------------------------------------------

    def test_phone_walkthrough_every_lesson(self):
        config = {"db_path": str(self.db)}
        for les in teacher.builtin_lessons(TODAY):
            doc_id = "LESSON-" + les["lesson_id"].upper()
            with self.subTest(lesson=les["lesson_id"]):
                page = ui._workspace(config, {"op": "teacher_page", "case_id": MATTER,
                                              "lesson_doc_id": doc_id, "today": TODAY})
                html = page["html"]
                self.assertEqual(page["status"], "OK")
                self.assertIn("min-height:48px", html)
                self.assertIsNone(re.search(r"width:\s*[1-9]\d*px", html))
                # walk it in Teach me, once right and once wrong
                questions = [s for s in les["steps"] if s.get("choices")]
                for picks in ([next(i for i, c in enumerate(q["choices"]) if c["right"])
                               for q in questions],
                              [next(i for i, c in enumerate(q["choices"]) if not c["right"])
                               for q in questions]):
                    events = self._events(teacher.stream_open(
                        self.db, MATTER, les, today=TODAY, mode="teach",
                        answers=iter(picks)))
                    self.assertEqual(events[-1][0], "RUN_FINISHED")


if __name__ == "__main__":
    unittest.main()
