"""B25 job 8 (apccs #604), idea 1: the with/without evaluation as a test.

Made-up data only. Runs the same 24 new questions as
code/uclrcde_b25_job8.py through both arms — today's exact-phrase
search and passage search — and checks the passage arm finds the
right passage more often than the exact-phrase arm finds the right
document, with the pair compared by uclrcde_position_bias.compare_arms.
Everything runs from code/ alone: the source registry's clean-copy
proof (SR-4) runs every test in a copy holding only code/ and ui/, so
this file imports nothing from eval/. Ideas 2–6 need an AI lane and
are not run here (see eval/B25_JOB8_RESULTS.md).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import uclrcde_b25_job8 as job8
import uclrcde_passages as psg


class UclrcdeB25Job8Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: B25JOB8 = SIX_IDEAS -> passage", flush=True)

    def test_questions_are_new_and_answers_sit_inside_the_papers(self):
        self.assertGreaterEqual(len(job8.QUESTIONS), 20)
        qids = [q[0] for q in job8.QUESTIONS]
        self.assertEqual(len(qids), len(set(qids)))
        for _qid, _question, _phrase, doc_id, section in job8.QUESTIONS:
            sections = dict(job8.LONG_DOCS[doc_id])
            self.assertIn(section, sections)
            self.assertTrue(sections[section].strip())

    def test_idea1_passage_arm_beats_exact_phrase_arm(self):
        with tempfile.TemporaryDirectory(prefix="uclrcde_b25_job8_") as tmp:
            record = job8.run_eval(Path(tmp) / "synthetic.db")
        self.assertEqual(record["n_questions"], len(job8.QUESTIONS))
        self.assertEqual(len(record["raw"]), len(job8.QUESTIONS))
        self.assertGreater(record["arm_b"]["correct"], record["arm_a"]["correct"])
        comparison = record["comparison"]
        self.assertEqual(comparison["paired_n"], len(job8.QUESTIONS))
        self.assertEqual(comparison["metric"], "accuracy")

    def test_bad_input_question_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="uclrcde_b25_job8_") as tmp:
            db = Path(tmp) / "synthetic.db"
            job8.run_eval(db)  # corpus exists; the refusal is the search's
            with self.assertRaises(ValueError):
                psg.search_passages(db, job8.MATTER, "   ")


if __name__ == "__main__":
    unittest.main()
