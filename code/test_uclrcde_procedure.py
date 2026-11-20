"""Synthetic offline tests for the procedure checker (Batch PE-1).

Made-up data only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_procedure.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_procedure as procedure

MATTER = "MATTER-SYNTH-0201"
DOC_ID = "SYNTH-DOC-1"
DOC_TEXT = "Made-up service record.\nA made-up copy was handed over on the made-up date."
STEP_NAMES = [
    "File the made-up claim",
    "Serve the made-up claim",
    "Wait for the made-up reply",
    "File the made-up proof of service",
]


def _map(**changes) -> dict:
    """Build the made-up map MAP-SYNTH-CLAIM. Inputs: field changes. Outputs: a dict. Errors: none."""
    built = {
        "map_id": "MAP-SYNTH-CLAIM",
        "version": 1,
        "matter_type": "SYNTH-CLAIM",
        "jurisdiction": "BC",
        "title": "Made-up claim steps",
        "written_by": "JD",
        "written_on": "2026-01-05",
        "reviewer": {"role": "lawyer", "signed_off_by": None, "signed_off_on": None},
        "steps": [
            {"step_id": "S1", "name": STEP_NAMES[0], "needs": [], "proof": "NONE"},
            {"step_id": "S2", "name": STEP_NAMES[1], "proof": "DOCUMENT",
             "needs": ["step:S1", "Confirm a made-up copy was handed over"]},
            {"step_id": "S3", "name": STEP_NAMES[2], "needs": ["step:S2"], "proof": "NONE",
             "deadline": {"counted_from": "S2", "court_days": 3, "rule_ref": "Made-up Rule 1"}},
            {"step_id": "S4", "name": STEP_NAMES[3], "proof": "NONE",
             "needs": ["step:S2", "Confirm the made-up form is complete"]},
        ],
        "decision_tables": [
            {"id": "T-FIRST", "name": "Which made-up form", "hitPolicy": "FIRST",
             "inputs": [{"id": "i1", "name": "claim_type", "typeRef": "string"},
                        {"id": "i2", "name": "served", "typeRef": "boolean"}],
             "outputs": [{"id": "o1", "name": "next_form", "typeRef": "string"}],
             "rules": [
                 {"id": "R1", "inputEntries": ["small", True], "outputEntries": ["Made-up form A"]},
                 {"id": "R2", "inputEntries": ["small", "-"], "outputEntries": ["Made-up form B"],
                  "description": "Made-up description."},
                 {"id": "R3", "inputEntries": ["-", "-"], "outputEntries": ["Made-up form C"]},
             ]},
            {"id": "T-UNIQUE", "name": "Which made-up track", "hitPolicy": "UNIQUE",
             "inputs": [{"id": "i1", "name": "amount", "typeRef": "number"}],
             "outputs": [{"id": "o1", "name": "track", "typeRef": "string"}],
             "rules": [
                 {"id": "U1", "inputEntries": [100], "outputEntries": ["Made-up track 1"]},
                 {"id": "U2", "inputEntries": [200], "outputEntries": ["Made-up track 2"]},
             ]},
        ],
    }
    built.update(changes)
    return built


def _text(value: dict) -> str:
    """Write a map as JSON text. Inputs: a dict. Outputs: text. Errors: none."""
    return json.dumps(value)


def _signed(by: str = "LR", on: str = "2026-01-06") -> dict:
    """A reviewer block. Inputs: signer and date. Outputs: a dict. Errors: none."""
    return {"role": "lawyer", "signed_off_by": by, "signed_off_on": on}


def _done(step_id: str, done_on: str, doc_id=None, quote=None) -> dict:
    """A done step. Inputs: its fields. Outputs: a dict. Errors: none."""
    return {"step_id": step_id, "done_on": done_on, "proof_doc_id": doc_id, "proof_quote": quote}


def _court_table(**changes) -> dict:
    """A made-up VERIFIED court-day table. Inputs: field changes. Outputs: a dict. Errors: none."""
    built = {
        "status": "VERIFIED", "jurisdiction": "BC", "source": "Made-up court calendar",
        "verified_by": "LR", "verified_on": "2026-01-06",
        "covers_from": "2026-01-01", "covers_to": "2026-12-31",
        "closed_weekdays": [5, 6], "closed_dates": ["2026-12-21"],
    }
    built.update(changes)
    return built


class UclrcdeBatchPE1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        print("Canary check: STEPS = ORDERED -> clerk")

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_pe1_")
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, DOC_ID, "Made-up service record", DOC_TEXT, "MADE_UP")

    def _record(self, **changes) -> dict:
        """Record a made-up map. Inputs: map changes. Outputs: the result. Errors: as the function."""
        return procedure.record_procedure_map(self.db, _text(_map(**changes)))

    # PE-1-01
    def test_pe1_01_accepts_dmn_shaped_map(self) -> None:
        """Inputs: made-up maps. Outputs: checks. Errors: none."""
        unsigned = procedure.check_procedure_map(_text(_map()))
        self.assertEqual(unsigned["status"], "OK")
        self.assertEqual(unsigned["review"], "NOT CHECKED")
        self.assertEqual(unsigned["review_line"], "Not checked by a lawyer: this procedure map has no lawyer sign-off.")
        self.assertEqual(len(unsigned["map_sha256"]), 64)
        self.assertEqual(unsigned["map"], _map())
        signed = procedure.check_procedure_map(_text(_map(reviewer=_signed())))
        self.assertEqual(signed["review"], "SIGNED")
        self.assertNotEqual(signed["map_sha256"], unsigned["map_sha256"])

    def test_pe1_01_rejects_bad_map_or_prediction(self) -> None:
        """Inputs: bad made-up maps. Outputs: refusals. Errors: PE_BAD_MAP and PE_NOT_CLERK."""
        collect = _map()
        collect["decision_tables"][0]["hitPolicy"] = "COLLECT"
        short_rule = _map()
        short_rule["decision_tables"][0]["rules"][0]["inputEntries"] = ["small"]
        bad_need = _map()
        bad_need["steps"][1]["needs"] = ["step:S9"]
        later_need = _map()
        later_need["steps"][0]["needs"] = ["step:S2"]
        bad_numbers = _map()
        bad_numbers["decision_tables"][1]["rules"][0]["inputEntries"] = [True]
        cases = [
            collect, short_rule, bad_need, later_need, bad_numbers,
            _map(reviewer=_signed(by="jd")),
            _map(reviewer={"role": "lawyer", "signed_off_by": "LR", "signed_off_on": None}),
            _map(reviewer=_signed(on="2026-01-04")),
            _map(version=0),
            _map(jurisdiction="ZZ"),
        ]
        for case in cases:
            with self.assertRaisesRegex(ValueError, "^PE_BAD_MAP"):
                procedure.check_procedure_map(_text(case))
        for text in ("not json", '{"map_id": "X"}', '{"version": NaN}'):
            with self.assertRaisesRegex(ValueError, "^PE_BAD_MAP"):
                procedure.check_procedure_map(text)
        with self.assertRaisesRegex(ValueError, "^PE_BAD_MAP"):
            procedure.check_procedure_map(None)
        predicts = _map()
        predicts["decision_tables"][0]["rules"][0]["outputEntries"] = ["You will win at the hearing."]
        with self.assertRaisesRegex(ValueError, "^PE_NOT_CLERK: OUTCOME_PREDICTION_REFUSED"):
            procedure.check_procedure_map(_text(predicts))

    # PE-1-02
    def test_pe1_02_records_map_and_step_list(self) -> None:
        """Inputs: a made-up map. Outputs: records. Errors: none."""
        first = self._record()
        self.assertEqual((first["status"], first["map_id"], first["version"]), ("RECORDED", "MAP-SYNTH-CLAIM", 1))
        self.assertEqual(first["review"], "NOT CHECKED")
        self.assertEqual(first["step_list"]["status"], "RECORDED")
        order = clerk.check_step_order(self.db, "SYNTH-CLAIM", STEP_NAMES[:2])
        self.assertEqual(order["status"], "IN_ORDER")
        again = self._record()
        self.assertEqual((again["status"], again["step_list"]), ("ALREADY_RECORDED", None))
        second = self._record(version=2, title="Made-up claim steps, second version", reviewer=_signed())
        self.assertEqual((second["status"], second["review"]), ("RECORDED", "SIGNED"))
        self.assertEqual(second["step_list"]["status"], "ALREADY_RECORDED")

    def test_pe1_02_refuses_changed_version_or_taken_type(self) -> None:
        """Inputs: made-up maps. Outputs: refusals. Errors: PE_VERSION_TAKEN, PE_VERSION_GAP, PE_MATTER_TYPE_TAKEN."""
        self._record()
        with self.assertRaisesRegex(ValueError, "^PE_VERSION_TAKEN"):
            self._record(title="Made-up claim steps, changed")
        with self.assertRaisesRegex(ValueError, "^PE_VERSION_GAP"):
            self._record(version=3)
        with self.assertRaisesRegex(ValueError, "^PE_MATTER_TYPE_TAKEN"):
            self._record(map_id="MAP-SYNTH-OTHER")
        with self.assertRaisesRegex(ValueError, "^PE_BAD_MAP"):
            self._record(version="2")
        self.assertEqual(self._record(map_id="MAP-SYNTH-OTHER", matter_type="SYNTH-OTHER")["status"], "RECORDED")

    # PE-1-03
    def test_pe1_03_first_and_unique_hit_policies(self) -> None:
        """Inputs: a recorded made-up map. Outputs: table results. Errors: none."""
        self._record()
        first = procedure.evaluate_map_table(self.db, "MAP-SYNTH-CLAIM", "T-FIRST", {"claim_type": "small", "served": True})
        self.assertEqual((first["status"], first["rule_id"]), ("MATCHED", "R1"))
        self.assertEqual(first["outputs"], {"next_form": "Made-up form A"})
        self.assertEqual((first["map_version"], first["review"], first["ai_used"]), (1, "NOT CHECKED", False))
        self.assertEqual(first["notice"], core.LEGAL_INFORMATION_NOTICE)
        second = procedure.evaluate_map_table(self.db, "MAP-SYNTH-CLAIM", "T-FIRST", {"claim_type": "small", "served": False})
        self.assertEqual(second["rule_id"], "R2")
        unique = procedure.evaluate_map_table(self.db, "MAP-SYNTH-CLAIM", "T-UNIQUE", {"amount": 200})
        self.assertEqual((unique["status"], unique["rule_id"]), ("MATCHED", "U2"))
        none = procedure.evaluate_map_table(self.db, "MAP-SYNTH-CLAIM", "T-UNIQUE", {"amount": 300})
        self.assertEqual(none["status"], "NO_RULE_MATCHED")
        missing = procedure.evaluate_map_table(self.db, "MAP-SYNTH-CLAIM", "T-FIRST", {"claim_type": "small"})
        self.assertEqual((missing["status"], missing["missing_inputs"]), ("NOT_CHECKED", ["served"]))
        self.assertNotIn("rule_id", missing)

    def test_pe1_03_reports_unique_violation_and_bad_facts(self) -> None:
        """Inputs: made-up maps. Outputs: results and refusals. Errors: PE_UNKNOWN_MAP, PE_UNKNOWN_TABLE, PE_BAD_FACTS."""
        overlap = _map(map_id="MAP-SYNTH-OVERLAP", matter_type="SYNTH-OVERLAP")
        overlap["decision_tables"][1]["rules"] = [
            {"id": "V1", "inputEntries": ["-"], "outputEntries": ["Made-up track 1"]},
            {"id": "V2", "inputEntries": [5], "outputEntries": ["Made-up track 2"]},
        ]
        procedure.record_procedure_map(self.db, _text(overlap))
        broken = procedure.evaluate_map_table(self.db, "MAP-SYNTH-OVERLAP", "T-UNIQUE", {"amount": 5})
        self.assertEqual((broken["status"], broken["matched_rule_ids"]), ("UNIQUE_VIOLATION", ["V1", "V2"]))
        self.assertNotIn("outputs", broken)
        with self.assertRaisesRegex(ValueError, "^PE_BAD_FACTS"):
            procedure.evaluate_map_table(self.db, "MAP-SYNTH-OVERLAP", "T-FIRST", {"claim_type": "small", "served": "yes"})
        with self.assertRaisesRegex(ValueError, "^PE_BAD_FACTS"):
            procedure.evaluate_map_table(self.db, "MAP-SYNTH-OVERLAP", "T-UNIQUE", {"amount": True})
        with self.assertRaisesRegex(ValueError, "^PE_BAD_FACTS"):
            procedure.evaluate_map_table(self.db, "MAP-SYNTH-OVERLAP", "T-UNIQUE", {"colour": "red"})
        with self.assertRaisesRegex(ValueError, "^PE_BAD_FACTS"):
            procedure.evaluate_map_table(self.db, "MAP-SYNTH-OVERLAP", "T-UNIQUE", [5])
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_TABLE"):
            procedure.evaluate_map_table(self.db, "MAP-SYNTH-OVERLAP", "T-NONE", {})
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            procedure.evaluate_map_table(self.db, "MAP-SYNTH-NONE", "T-UNIQUE", {"amount": 5})

    # PE-1-04
    def test_pe1_04_lists_missing_out_of_order_unproven(self) -> None:
        """Inputs: a recorded made-up map and done steps. Outputs: progress checks. Errors: none."""
        self._record()
        bad_quote = "a made-up fax was sent"
        gaps = procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [
            _done("S1", "2026-01-05"), _done("S3", "2026-01-10"), _done("S2", "2026-01-12", DOC_ID, bad_quote)])
        self.assertEqual(gaps["status"], "GAPS_FOUND")
        self.assertEqual(gaps["out_of_order"], [{"step_id": "S3", "done_before": ["S2"]}])
        self.assertEqual([item["step_id"] for item in gaps["unproven"]], ["S2"])
        self.assertEqual(gaps["unproven"][0]["reason"], "the quote is not in the locked document")
        self.assertEqual((gaps["missing"], gaps["not_yet_done"]), ([], ["S4"]))
        self.assertEqual(len(gaps["order_warnings"]), 1)
        self.assertEqual((gaps["review"], gaps["map_version"], gaps["ai_used"]), ("NOT CHECKED", 1, False))
        self.assertEqual(gaps["next_step"], {"step_id": "S4", "name": STEP_NAMES[3]})
        self.assertEqual(gaps["notice"], core.LEGAL_INFORMATION_NOTICE)
        partial = procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [
            _done("S1", "2026-01-05"), _done("S3", "2026-01-10")])
        self.assertEqual((partial["missing"], partial["out_of_order"]), (["S2"], []))
        self.assertEqual(partial["next_step"]["step_id"], "S2")
        self.assertEqual(partial["needs_to_confirm"], [
            {"step_id": "S2", "need": "Confirm a made-up copy was handed over"}])
        proof_less = procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [
            _done("S1", "2026-01-05"), _done("S2", "2026-01-06")])
        self.assertEqual(proof_less["unproven"], [{"step_id": "S2", "reason": "no document and quote were given as proof"}])
        other_doc = procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [
            _done("S2", "2026-01-06", "SYNTH-DOC-9", "copy was handed over")])
        self.assertEqual(other_doc["unproven"][0]["reason"], "the document is not locked in this matter")
        everything = [
            _done("S1", "2026-01-05"), _done("S2", "2026-01-06", DOC_ID, "copy was handed over"),
            _done("S3", "2026-01-07"), _done("S4", "2026-01-08")]
        complete = procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", everything)
        self.assertEqual(complete["status"], "COMPLETE")
        self.assertIsNone(complete["next_step"])
        self.assertEqual(complete["unproven"], [])
        fresh = procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [])
        self.assertEqual((fresh["status"], fresh["next_step"]["step_id"], len(fresh["not_yet_done"])), ("GAPS_FOUND", "S1", 4))

    def test_pe1_04_rejects_unknown_step_or_matter(self) -> None:
        """Inputs: bad made-up inputs. Outputs: refusals. Errors: the PE_ codes for matters, steps and maps."""
        self._record()
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_STEP"):
            procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [_done("S9", "2026-01-05")])
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MATTER"):
            procedure.check_procedure_progress(self.db, "MATTER-SYNTH-9999", "MAP-SYNTH-CLAIM", [])
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-NONE", [])
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [_done("S1", "2026-01-06"), _done("S2", "2026-01-05")])
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [_done("S1", "2026-01-05"), _done("S1", "2026-01-06")])
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [_done("S1", "2026-02-30")])
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            procedure.check_procedure_progress(self.db, MATTER, "MAP-SYNTH-CLAIM", [{"step_id": "S1"}])
        core.init_uclrcde_db_and_register_matter(self.db, "MATTER-SYNTH-0202", "Made-up Ontario matter", "ON", "Superior Court", "APPLICANT")
        with self.assertRaisesRegex(ValueError, "^PE_WRONG_JURISDICTION"):
            procedure.check_procedure_progress(self.db, "MATTER-SYNTH-0202", "MAP-SYNTH-CLAIM", [])

    # PE-1-05
    def test_pe1_05_counts_only_with_verified_table(self) -> None:
        """Inputs: a recorded made-up map and a made-up court-day table. Outputs: deadlines. Errors: none."""
        self._record()
        done = [_done("S1", "2026-12-10"), _done("S2", "2026-12-18")]
        none = procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", done)
        self.assertEqual(none["deadlines"], [{
            "step_id": "S3", "status": "NOT_CHECKED",
            "reason": "No court-day table marked VERIFIED was supplied; no date is counted."}])
        self.assertEqual((none["review"], none["ai_used"], none["notice"]), ("NOT CHECKED", False, core.LEGAL_INFORMATION_NOTICE))
        draft = procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", done, _court_table(status="DRAFT"))
        self.assertEqual(draft["deadlines"][0]["status"], "NOT_CHECKED")
        counted = procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", done, _court_table())["deadlines"][0]
        self.assertEqual((counted["status"], counted["last_day"], counted["from_date"]), ("COUNTED", "2026-12-24", "2026-12-18"))
        self.assertEqual((counted["counted_from"], counted["court_days"], counted["rule_ref"]), ("S2", 3, "Made-up Rule 1"))
        self.assertEqual(counted["line"], (
            "Information only: counting 3 court days from 2026-12-18 with the table from Made-up court calendar "
            "gives 2026-12-24. Check the court's own rule Made-up Rule 1."))
        waiting = procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", [_done("S1", "2026-12-10")], _court_table())
        self.assertEqual(waiting["deadlines"], [{
            "step_id": "S3", "status": "WAITING", "reason": "the step it counts from is not done yet"}])

    def test_pe1_05_refuses_malformed_or_short_table(self) -> None:
        """Inputs: bad made-up tables. Outputs: refusals. Errors: PE_BAD_COURT_DAYS, PE_UNKNOWN_MAP, PE_BAD_STEPS."""
        self._record()
        done = [_done("S1", "2026-12-10"), _done("S2", "2026-12-18")]
        no_signer = _court_table()
        del no_signer["verified_by"]
        bad_tables = [
            no_signer,
            _court_table(jurisdiction="ON"),
            _court_table(closed_weekdays=[5, 5]),
            _court_table(closed_weekdays=[7]),
            _court_table(closed_dates=["2027-01-04"]),
            _court_table(covers_to="2030-01-01"),
            _court_table(covers_from="2026-12-31", covers_to="2026-01-01"),
        ]
        for table in bad_tables:
            with self.assertRaisesRegex(ValueError, "^PE_BAD_COURT_DAYS"):
                procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", done, table)
        short = procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", done, _court_table(covers_to="2026-12-22", closed_dates=[]))
        self.assertEqual(short["deadlines"][0], {
            "step_id": "S3", "status": "NOT_CHECKED", "reason": "the court-day table does not cover the whole period"})
        early = procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", done, _court_table(covers_from="2026-12-19"))
        self.assertEqual(early["deadlines"][0]["status"], "NOT_CHECKED")
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            procedure.check_step_deadlines(self.db, "MAP-SYNTH-NONE", done)
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", [_done("S2", "2026-12-18"), _done("S1", "2026-12-10")])
        before = copy.deepcopy(done)
        procedure.check_step_deadlines(self.db, "MAP-SYNTH-CLAIM", done, _court_table())
        self.assertEqual(done, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
