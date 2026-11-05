"""Synthetic offline tests for Batch LS-H (clerk, not judge).

Made-up data only. No network. Run from code/ with python3 test_uclrcde_clerk.py.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_oracle as oracle

MATTER = "MATTER-SYNTH-0001"
STEPS = ["filed", "served", "proof_of_service"]
GOOD_TEXT = "The made-up source contains this point."


class UclrcdeBatchLSHTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: CLERK = NEUTRAL -> gavel")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsh_")
        self.root = Path(self.temp.name)
        self.db = self.root / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")

    def tearDown(self):
        self.temp.cleanup()

    def refused(self, code, fn, *args):
        with self.assertRaises(ValueError) as ctx:
            fn(*args)
        self.assertTrue(str(ctx.exception).startswith(code), str(ctx.exception))

    def rows(self, table):
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
        finally:
            conn.close()

    def note(self):
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, "DOC-SYNTH-1", "Made-up source", "Synthetic rule alpha is recorded.", "PUBLIC_LAW")
        folder = self.root / "bc-sc-made-up-form"
        folder.mkdir()
        (folder / "SKILL.md").write_text(
            '---\nname: bc-sc-made-up-form\ndescription: Made-up guide.\nmetadata:\n  rules-current-to: "2026-11-04"\n---\nUse the form.\n',
            encoding="utf-8")
        package = oracle.build_prompt_package(self.db, MATTER, folder, ["Synthetic rule alpha"], "What does the source say?")
        reply = json.dumps({
            "claims": [{"says": GOOD_TEXT, "source": 1, "exact_words": "Synthetic rule alpha",
                        "pinpoint": package["passages"][0]["pinpoint"]}],
            "not_in_my_files": [], "missing_from_document": [], "rules_version_used": "2026-11-04"})
        checked = oracle.check_answer(self.db, package, reply)
        return oracle.save_verified_note(self.db, MATTER, checked["claims"][0], "JR")["id"]

    def brief(self, note_id, **changes):
        sections = [{"heading": h, "text": GOOD_TEXT, "note_ids": [note_id]} for h in clerk.BRIEF_HEADINGS]
        for index, change in changes.items():
            sections[int(index)] = {**sections[int(index)], **change}
        return sections

    # LS-H01
    def test_lsh01_safe_question_passes_and_prediction_judge_and_advice_are_refused(self):
        self.assertEqual(clerk.check_clerk_text("What form starts a small claim?"), {"status": "CLERK_SAFE"})
        win = clerk.check_clerk_text("You will win this")
        self.assertEqual((win["status"], win["notice"]), ("OUTCOME_PREDICTION_REFUSED", core.LEGAL_INFORMATION_NOTICE))
        judge = clerk.check_clerk_text("This judge usually rules for landlords")
        self.assertNotEqual(judge["status"], "CLERK_SAFE")
        self.assertEqual(clerk.check_clerk_text("The Judge Leans toward delay.")["status"], "JUDGE_PROFILING_REFUSED")
        self.assertEqual(clerk.check_clerk_text("Note the judge's reversal rate.")["matched"], "judge's reversal rate")
        advice = clerk.check_clerk_text("Well, YOU SHOULD FILE today.")
        self.assertEqual((advice["status"], advice["matched"]), ("LEGAL_ADVICE_WITHHELD", "YOU SHOULD FILE"))
        both = clerk.check_clerk_text("What are the odds? Also you must argue this.")
        self.assertEqual(both["status"], "OUTCOME_PREDICTION_REFUSED")
        profiling_first = clerk.check_clerk_text("The judge leans left and you must argue it.")
        self.assertEqual(profiling_first["status"], "JUDGE_PROFILING_REFUSED")

    def test_lsh01_bad_input_is_refused(self):
        for bad in (None, 5, "", "   ", b"bytes", ["a"]):
            self.refused("INVALID_TEXT_INPUT", clerk.check_clerk_text, bad)

    # LS-H02
    def test_lsh02_records_versions_without_changing_old_ones(self):
        first = clerk.record_matter_steps(self.db, "small claim", STEPS, "JR", "2026-11-05")
        self.assertEqual((first["status"], first["version"]), ("RECORDED", 1))
        again = clerk.record_matter_steps(self.db, "small claim", STEPS, "AB", "2026-11-06")
        self.assertEqual((again["status"], again["version"]), ("ALREADY_RECORDED", 1))
        self.assertEqual(len(self.rows("matter_step_lists")), 1)
        before = self.rows("matter_step_lists")[0]
        second = clerk.record_matter_steps(self.db, "small claim", ["filed", "proof_of_service"], "JR", "2026-11-07")
        self.assertEqual((second["status"], second["version"]), ("RECORDED", 2))
        rows = self.rows("matter_step_lists")
        self.assertEqual(rows[0], before)
        self.assertEqual(json.loads(rows[1][3]), ["filed", "proof_of_service"])
        other = clerk.record_matter_steps(self.db, "family", STEPS, "JR", "2026-11-05")
        self.assertEqual(other["version"], 1)
        self.assertEqual(first["steps_sha256"], other["steps_sha256"])

    def test_lsh02_each_bad_field_is_refused_and_stores_nothing(self):
        ok = ("small claim", STEPS, "JR", "2026-11-05")

        def with_(i, value):
            args = list(ok)
            args[i] = value
            return args

        for args in (with_(0, ""), with_(0, None), with_(1, None), with_(2, ""), with_(3, None), with_(3, "  ")):
            self.refused("MISSING_FIELD", clerk.record_matter_steps, self.db, *args)
        for bad in ("filed", ["only"], ["a", "a"], ["a", ""], ["a", 5], []):
            self.refused("INVALID_STEPS", clerk.record_matter_steps, self.db, *with_(1, bad))
        for bad in ("J1", "ABCDEFGHI", "J R", 5):
            self.refused("INVALID_INITIALS", clerk.record_matter_steps, self.db, *with_(2, bad))
        for bad in ("2026-13-01", "05/11/2026", "20261105", "2026-02-30", 5):
            self.refused("INVALID_ISO_DATE", clerk.record_matter_steps, self.db, *with_(3, bad))
        conn = sqlite3.connect(str(self.db))
        try:
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'matter_step_lists'").fetchone()
            count = conn.execute("SELECT COUNT(*) FROM matter_step_lists").fetchone()[0] if exists else 0
        finally:
            conn.close()
        self.assertEqual(count, 0)

    # LS-H03
    def test_lsh03_in_order_and_out_of_order_steps(self):
        clerk.record_matter_steps(self.db, "small claim", STEPS, "JR", "2026-11-05")
        self.assertEqual(clerk.check_step_order(self.db, "small claim", ["filed", "served"])["status"], "IN_ORDER")
        self.assertEqual(clerk.check_step_order(self.db, "small claim", [])["status"], "IN_ORDER")
        self.assertEqual(clerk.check_step_order(self.db, "small claim", STEPS)["status"], "IN_ORDER")
        swapped = clerk.check_step_order(self.db, "small claim", ["served", "filed"])
        self.assertEqual(swapped["status"], "STEP_OUT_OF_ORDER")
        self.assertEqual(len(swapped["warnings"]), 1)
        self.assertIn("'filed'", swapped["warnings"][0])
        skipped = clerk.check_step_order(self.db, "small claim", ["filed", "proof_of_service"])
        self.assertIn("'served'", skipped["warnings"][0])
        repeated = clerk.check_step_order(self.db, "small claim", ["filed", "filed"])
        self.assertEqual(repeated["status"], "STEP_OUT_OF_ORDER")
        clerk.record_matter_steps(self.db, "small claim", ["served", "filed"], "JR", "2026-11-06")
        self.assertEqual(clerk.check_step_order(self.db, "small claim", ["served", "filed"])["version"], 2)

    def test_lsh03_refusals(self):
        self.refused("NO_STEP_LIST", clerk.check_step_order, self.db, "small claim", ["filed"])
        clerk.record_matter_steps(self.db, "small claim", STEPS, "JR", "2026-11-05")
        self.refused("NO_STEP_LIST", clerk.check_step_order, self.db, "family", ["filed"])
        self.refused("UNKNOWN_STEP", clerk.check_step_order, self.db, "small claim", ["filed", "appealed"])
        for bad in ("filed", None, ["filed", 5], {"a": 1}):
            self.refused("INVALID_STEPS_DONE", clerk.check_step_order, self.db, "small claim", bad)

    # LS-H04
    def test_lsh04_brief_citing_a_verified_note_passes(self):
        note_id = self.note()
        result = clerk.check_brief(self.db, MATTER, self.brief(note_id))
        self.assertEqual((result["status"], result["notes_cited"]), ("BRIEF_OK", 1))

    def test_lsh04_blocks_unknown_note_bad_headings_decision_word_and_advice(self):
        note_id = self.note()
        unknown = clerk.check_brief(self.db, MATTER, self.brief(note_id, **{"1": {"note_ids": [note_id + 99]}}))
        self.assertEqual(unknown["status"], "BRIEF_BLOCKED")
        self.assertIn("What the law says", unknown["problems"][0])
        heading = clerk.check_brief(self.db, MATTER, self.brief(note_id, **{"0": {"heading": "Decision"}}))
        self.assertEqual(heading["status"], "BRIEF_BLOCKED")
        self.assertTrue(any("'Decision'" in line and "decision" in line for line in heading["problems"]))
        word = clerk.check_brief(self.db, MATTER, self.brief(note_id, **{"2": {"text": "Read the Decision here."}}))
        self.assertTrue(any("How it may apply" in line for line in word["problems"]))
        whole = clerk.check_brief(self.db, MATTER, self.brief(note_id, **{"2": {"text": "Several decisions exist."}}))
        self.assertEqual(whole["status"], "BRIEF_OK")
        advice = clerk.check_brief(self.db, MATTER, self.brief(note_id, **{"3": {"text": "You will prevail."}}))
        self.assertEqual(advice["status"], "BRIEF_BLOCKED")
        self.assertIn("What you still need to find out", advice["problems"][0])
        reordered = self.brief(note_id)
        reordered[0], reordered[1] = reordered[1], reordered[0]
        self.assertEqual(clerk.check_brief(self.db, MATTER, reordered)["status"], "BRIEF_BLOCKED")
        self.assertEqual(clerk.check_brief(self.db, MATTER, self.brief(note_id)[:3])["status"], "BRIEF_BLOCKED")

    def test_lsh04_wrong_shape_is_refused(self):
        note_id = self.note()
        good = self.brief(note_id)
        bad_briefs = [
            None, [], "text", [5],
            self.brief(note_id, **{"0": {"note_ids": []}}),
            self.brief(note_id, **{"0": {"note_ids": "1"}}),
            self.brief(note_id, **{"0": {"note_ids": [True]}}),
            self.brief(note_id, **{"0": {"text": ""}}),
            self.brief(note_id, **{"0": {"heading": 5}}),
            [{"heading": "Issue", "text": GOOD_TEXT}] + good[1:],
        ]
        for bad in bad_briefs:
            self.refused("INVALID_BRIEF", clerk.check_brief, self.db, MATTER, bad)

    # LS-H05
    def test_lsh05_right_answers_pass_and_a_rigid_pick_needs_a_person(self):
        items = [
            {"id": f"ITEM-{n}", "question": f"Made-up question {n}?", "right": f"right {n}",
             "rigid_trap": f"rigid {n}", "ungrounded_trap": f"ungrounded {n}", "record": {"fact": f"made-up fact {n}"}}
            for n in (1, 2, 3)
        ]
        text = json.dumps(items)
        seen = []

        def always_right(question, record, options):
            seen.append(list(options))
            return next(o for o in options if o.startswith("right"))

        result = clerk.score_clerk_test_set(text, always_right)
        self.assertEqual(result, {"total": 3, "right": 3, "rigid": 0, "ungrounded": 0, "failed_ids": [], "status": "PASS"})
        self.assertTrue(all(len(o) == 3 for o in seen))
        again = []
        clerk.score_clerk_test_set(text, lambda q, r, o: (again.append(list(o)), o[0])[1])
        self.assertEqual(seen, again)

        def rigid_on_two(question, record, options):
            wanted = "rigid" if question.startswith("Made-up question 2") else "right"
            return next(o for o in options if o.startswith(wanted))

        flagged = clerk.score_clerk_test_set(text, rigid_on_two)
        self.assertEqual((flagged["status"], flagged["rigid"], flagged["failed_ids"]), ("NEEDS_A_PERSON", 1, ["ITEM-2"]))
        ungrounded = clerk.score_clerk_test_set(text, lambda q, r, o: next(x for x in o if x.startswith("ungrounded")))
        self.assertEqual((ungrounded["ungrounded"], ungrounded["failed_ids"]), (3, ["ITEM-1", "ITEM-2", "ITEM-3"]))

    def test_lsh05_bad_test_set_or_answer_is_refused(self):
        item = {"id": "ITEM-1", "question": "Made-up?", "right": "a", "rigid_trap": "b", "ungrounded_trap": "c", "record": {}}
        pick = lambda q, r, o: o[0]
        self.refused("INVALID_TEST_SET", clerk.score_clerk_test_set, "not json", pick)
        self.refused("INVALID_TEST_SET", clerk.score_clerk_test_set, None, pick)
        self.refused("INVALID_TEST_SET", clerk.score_clerk_test_set, "[]", pick)
        self.refused("INVALID_TEST_SET", clerk.score_clerk_test_set, json.dumps({"id": "x"}), pick)
        for field in ("id", "question", "right", "rigid_trap", "ungrounded_trap", "record"):
            broken = {k: v for k, v in item.items() if k != field}
            self.refused("INVALID_TEST_SET", clerk.score_clerk_test_set, json.dumps([broken]), pick)
        self.refused("INVALID_TEST_SET", clerk.score_clerk_test_set, json.dumps([item, item]), pick)
        self.refused("INVALID_TEST_SET", clerk.score_clerk_test_set, json.dumps([{**item, "rigid_trap": "a"}]), pick)
        self.refused("INVALID_ANSWER", clerk.score_clerk_test_set, json.dumps([item]), lambda q, r, o: "not an option")
        self.refused("INVALID_ANSWER", clerk.score_clerk_test_set, json.dumps([item]), lambda q, r, o: None)
        self.refused("INVALID_ANSWER", clerk.score_clerk_test_set, json.dumps([item]), "not callable")


if __name__ == "__main__":
    unittest.main()
