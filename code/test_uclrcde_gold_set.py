"""Synthetic offline tests for the gold set and the 90%-software meter (Batch GS-1).

Made-up data only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_gold_set.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import uclrcde_answer_gate as gate
import uclrcde_core as core
import uclrcde_gold_set as gold_set

MATTER = "MATTER-SYNTH-GOLD"


def _json(value) -> str:
    """Canonical JSON text of a value. Inputs: any JSON value. Outputs: text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class UclrcdeBatchGS1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        print("Canary check: GOLD = SCORED -> ninety")

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_gs1_")
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "state" / "synthetic.db"

    def _prepared(self) -> dict:
        return gold_set.prepare_gold_fixture(self.db)

    # GS-1-01
    def test_gs1_01_prepares_fixture_once(self) -> None:
        first = self._prepared()
        second = self._prepared()
        self.assertEqual(_json(first), _json(second))
        self.assertEqual((first["gold_id"], first["case_id"]), ("GS-SYNTH-1", MATTER))
        self.assertEqual(len(first["items"]), 10)
        counts = {label: 0 for label in gate.ANSWER_LABELS}
        for item in first["items"]:
            counts[item["expected_label"]] += 1
        self.assertEqual(counts, {"VERIFIED": 4, "NEEDS VALIDATION": 3, "CAN'T ANSWER": 3})
        again = gate.record_catalog_term(self.db, gold_set._term("reply window", ["response period"], "GOLD-DOC-1", "response period", "JR"))
        self.assertEqual(again["status"], "ALREADY_RECORDED")
        locked = core.ingest_and_lock_legal_source_document(self.db, MATTER, "GOLD-DOC-1", "Made-up gold rule 1", gold_set._FIXTURE_DOCS[0][1], "MADE_UP")
        self.assertTrue(locked["already_locked"])

    def test_gs1_01_refuses_conflicting_matter(self) -> None:
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up gold set matter", "BC", "SYNTH COURT", "CLAIMANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "GOLD-DOC-1", "Other title", "Made-up different text.", "MADE_UP")
        with self.assertRaisesRegex(ValueError, "^GS_FIXTURE_CONFLICT"):
            gold_set.prepare_gold_fixture(self.db)
        other = Path(self.temp.name) / "other.db"
        core.init_uclrcde_db_and_register_matter(other, MATTER, "A different title", "BC", "SYNTH COURT", "CLAIMANT")
        with self.assertRaisesRegex(ValueError, "^GS_FIXTURE_CONFLICT"):
            gold_set.prepare_gold_fixture(other)

    # GS-1-02
    def test_gs1_02_accepts_fixture_gold_set(self) -> None:
        fixture = self._prepared()
        loaded = gold_set.load_gold_set(json.dumps(fixture))
        self.assertEqual(loaded["status"], "OK")
        self.assertEqual(loaded["label_counts"], {"VERIFIED": 4, "NEEDS VALIDATION": 3, "CAN'T ANSWER": 3})
        self.assertEqual(_json(loaded["gold"]), _json(fixture))
        self.assertEqual(len(loaded["gold_sha256"]), 64)

    def test_gs1_02_rejects_bad_gold(self) -> None:
        fixture = self._prepared()

        def changed(edit) -> str:
            data = copy.deepcopy(fixture)
            edit(data)
            return json.dumps(data)

        bad = [
            "not json",
            changed(lambda d: d["items"][1].update(item_id="GS-01")),
            changed(lambda d: d["items"][0].update(expected_label="MAYBE")),
            changed(lambda d: d["items"][6].update(expected_doc_id="GOLD-DOC-1")),
            changed(lambda d: d["items"][0].update(expected_doc_id=None)),
            changed(lambda d: d.update(case_id="CASE-1")),
            changed(lambda d: d.update(items=[])),
            changed(lambda d: d["items"][0].update(phrases=["a", "A"])),
            changed(lambda d: d["items"][4]["answer"].update(made_by="ROBOT")),
            changed(lambda d: d.update(extra=1)),
        ]
        for text in bad:
            with self.assertRaisesRegex(ValueError, "^GS_BAD_GOLD"):
                gold_set.load_gold_set(text)

    # GS-1-03
    def test_gs1_03_scores_fixture_all_correct(self) -> None:
        fixture = self._prepared()
        run = gold_set.run_gold_set(self.db, fixture, {})
        self.assertEqual(run["totals"], {"items": 10, "label_correct": 10, "source_correct": 10,
                                         "both_correct": 10, "score_basis_points": 10000})
        self.assertFalse(run["ai_used"])
        self.assertEqual([r["got_label"] for r in run["results"]],
                         [i["expected_label"] for i in fixture["items"]])
        self.assertEqual(run["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_gs1_03_counts_a_wrong_expectation(self) -> None:
        fixture = self._prepared()
        fixture["items"][0]["expected_label"] = "NEEDS VALIDATION"
        run = gold_set.run_gold_set(self.db, fixture, {})
        self.assertEqual(run["totals"]["label_correct"], 9)
        self.assertEqual(run["totals"]["both_correct"], 9)
        self.assertEqual(run["totals"]["score_basis_points"], 9000)
        self.assertEqual(run["results"][0]["got_label"], "VERIFIED")
        self.assertFalse(run["results"][0]["label_ok"])
        with self.assertRaisesRegex(ValueError, "^GS_WEB_NOT_ALLOWED"):
            gold_set.run_gold_set(self.db, fixture, {"web_step": "ON"})
        with self.assertRaisesRegex(ValueError, "^GS_BAD_GOLD"):
            gold_set.run_gold_set(self.db, {"gold_id": "X"}, {})

    # GS-1-04
    def test_gs1_04_meter_counts_code_and_ai(self) -> None:
        run = gold_set.run_gold_set(self.db, self._prepared(), {})
        meter = gold_set.measure_software_share(run)
        self.assertEqual((meter["code"], meter["ai"], meter["person"]), (57, 2, 1))
        self.assertEqual(meter["code"] + meter["ai"] + meter["person"], 60)
        self.assertEqual(meter["software_share_basis_points"], 9661)
        self.assertEqual(meter["status"], "MEETS_TARGET")
        self.assertEqual(meter["line"], "Software made 57 of 59 decisions (96.61%); target 90%: meets the target.")
        self.assertEqual(meter["by_step"]["answer_text"], {"CODE": 7, "AI": 2, "PERSON": 1})
        strict = gold_set.measure_software_share(run, 97)
        self.assertEqual(strict["status"], "BELOW_TARGET")
        self.assertTrue(strict["line"].endswith("below the target."))

    def test_gs1_04_rejects_bad_steps(self) -> None:
        run = gold_set.run_gold_set(self.db, self._prepared(), {})
        broken = copy.deepcopy(run)
        broken["results"][0]["decision_steps"][0]["made_by"] = "ROBOT"
        with self.assertRaisesRegex(ValueError, "^GS_BAD_RUN"):
            gold_set.measure_software_share(broken)
        with self.assertRaisesRegex(ValueError, "^GS_BAD_RUN"):
            gold_set.measure_software_share({"results": []})
        for target in (0, 101, 90.5, True, "90"):
            with self.assertRaisesRegex(ValueError, "^GS_BAD_TARGET"):
                gold_set.measure_software_share(run, target)
        empty = gold_set.measure_software_share({**run, "results": []})
        self.assertEqual(empty["status"], "NOT_CHECKED")
        self.assertIsNone(empty["software_share_basis_points"])
        self.assertEqual(empty["line"], "No software or AI decisions were counted; target 90%: not checked.")

    # GS-1-05
    def test_gs1_05_records_run_and_change(self) -> None:
        fixture = self._prepared()
        run = gold_set.run_gold_set(self.db, fixture, {})
        meter = gold_set.measure_software_share(run)
        first = gold_set.record_gold_run(self.db, run, meter, "2026-11-19T10:00:00-08:00")
        self.assertEqual((first["status"], first["change_since_last"]), ("RECORDED", "first run"))
        lines = first["summary"].split("\n")
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "Gold set GS-SYNTH-1: 10 of 10 answers labelled and sourced as expected (100.00%).")
        self.assertEqual(lines[1], meter["line"])
        self.assertEqual(lines[2], "Change since the last run: first run.")
        self.assertTrue(all(len(line) <= 200 for line in lines))
        fixture["items"][0]["expected_label"] = "NEEDS VALIDATION"
        worse = gold_set.run_gold_set(self.db, fixture, {})
        second = gold_set.record_gold_run(self.db, worse, gold_set.measure_software_share(worse), "2026-11-20T10:00:00-08:00")
        self.assertEqual((second["status"], second["change_since_last"]), ("RECORDED", "-1 right"))
        self.assertGreater(second["run_row"], first["run_row"])
        repeat = gold_set.record_gold_run(self.db, run, meter, "2026-11-19T10:00:00-08:00")
        self.assertEqual((repeat["status"], repeat["run_row"], repeat["change_since_last"]),
                         ("ALREADY_RECORDED", first["run_row"], "first run"))
        better = gold_set.run_gold_set(self.db, self._prepared(), {})
        third = gold_set.record_gold_run(self.db, better, gold_set.measure_software_share(better), "2026-11-21T10:00:00-08:00")
        self.assertEqual(third["change_since_last"], "+1 right")
        same = gold_set.record_gold_run(self.db, better, gold_set.measure_software_share(better), "2026-11-22T10:00:00-08:00")
        self.assertEqual(same["change_since_last"], "no change")

    def test_gs1_05_rejects_mismatched_meter_or_time(self) -> None:
        run = gold_set.run_gold_set(self.db, self._prepared(), {})
        meter = gold_set.measure_software_share(run)
        wrong = {**meter, "code": 58}
        with self.assertRaisesRegex(ValueError, "^GS_BAD_METER"):
            gold_set.record_gold_run(self.db, run, wrong, "2026-11-19T10:00:00-08:00")
        with self.assertRaisesRegex(ValueError, "^GS_BAD_METER"):
            gold_set.record_gold_run(self.db, run, {**meter, "target_percent": 0}, "2026-11-19T10:00:00-08:00")
        for bad_time in ("2026-11-19T10:00:00", "yesterday", 5):
            with self.assertRaisesRegex(ValueError, "^GS_BAD_TIME"):
                gold_set.record_gold_run(self.db, run, meter, bad_time)
        with self.assertRaisesRegex(ValueError, "^GS_BAD_RUN"):
            gold_set.record_gold_run(self.db, {"results": []}, meter, "2026-11-19T10:00:00-08:00")


if __name__ == "__main__":
    unittest.main(verbosity=2)
