"""B25 job 8 (apccs #604), idea 1: the with/without evaluation as a test.

Made-up data only. Runs the same 24 new questions as
eval/b25_job8_run.py through both arms — today's exact-phrase search
and passage search — and checks the passage arm finds the right
passage more often than the exact-phrase arm finds the right
document, with the pair compared by uclrcde_position_bias.compare_arms.
Ideas 2–6 need an AI lane and are not run here (see
eval/B25_JOB8_RESULTS.md).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))

import uclrcde_passages as psg          # noqa: E402
import b25_job8_questions as qset       # noqa: E402
import b25_job8_run as job8             # noqa: E402


class UclrcdeB25Job8Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: B25JOB8 = SIX_IDEAS -> passage", flush=True)

    def test_questions_are_new_and_answers_sit_inside_the_papers(self):
        self.assertGreaterEqual(len(qset.QUESTIONS), 20)
        qids = [q[0] for q in qset.QUESTIONS]
        self.assertEqual(len(qids), len(set(qids)))
        for _qid, _question, _phrase, doc_id, section in qset.QUESTIONS:
            sections = dict(qset.LONG_DOCS[doc_id])
            self.assertIn(section, sections)
            self.assertTrue(sections[section].strip())

    def test_idea1_passage_arm_beats_exact_phrase_arm(self):
        with tempfile.TemporaryDirectory(prefix="uclrcde_b25_job8_") as tmp:
            record = job8.run_eval(Path(tmp) / "synthetic.db")
        self.assertEqual(record["n_questions"], len(qset.QUESTIONS))
        self.assertEqual(len(record["raw"]), len(qset.QUESTIONS))
        self.assertGreater(record["arm_b"]["correct"], record["arm_a"]["correct"])
        comparison = record["comparison"]
        self.assertEqual(comparison["paired_n"], len(qset.QUESTIONS))
        self.assertEqual(comparison["metric"], "accuracy")
        self.assertIn(comparison["verdict"],
                      ("IMPROVEMENT", "REGRESSION", "INCONCLUSIVE (too few discordant pairs)",
                       "INCONCLUSIVE (not separable at 95%)"))

    def test_bad_input_question_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="uclrcde_b25_job8_") as tmp:
            db = Path(tmp) / "synthetic.db"
            job8.run_eval(db)  # corpus exists; the refusal is the search's
            with self.assertRaises(ValueError):
                psg.search_passages(db, job8.MATTER, "   ")


if __name__ == "__main__":
    unittest.main()
