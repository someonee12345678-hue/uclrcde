"""Synthetic offline tests for the BC court-day table and deadline counts (Batch CD-1).

Made-up cases only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_court_days.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_procedure as procedure

RULE = "SYNTH-RULE-1"


def _rows() -> list:
    """A copy of the carried rows. Inputs: none. Outputs: a list of dicts. Errors: none."""
    return copy.deepcopy(list(court_days.BC_COURT_DAY_ROWS))


def _row_of(day: str) -> dict:
    """A copy of one carried row. Inputs: a date. Outputs: a dict. Errors: none."""
    return next(row for row in _rows() if row["date"] == day)


def _request(**changes) -> dict:
    """A made-up deadline request. Inputs: field changes. Outputs: a dict. Errors: none."""
    built = {
        "from_date": "2026-03-13", "days": 21, "direction": "AFTER",
        "clear_days": False, "skip_holidays": False, "office_act": False, "rule_ref": RULE,
    }
    built.update(changes)
    return built


def _map_json() -> str:
    """A made-up BC map with two court-day deadlines. Inputs: none. Outputs: JSON text. Errors: none."""
    return json.dumps({
        "map_id": "MAP-SYNTH-DAYS", "version": 1, "matter_type": "SYNTH-DAYS", "jurisdiction": "BC",
        "title": "Made-up court-day steps", "written_by": "JD", "written_on": "2026-01-05",
        "reviewer": {"role": "lawyer", "signed_off_by": None, "signed_off_on": None},
        "steps": [
            {"step_id": "S1", "name": "File the made-up claim", "needs": [], "proof": "NONE"},
            {"step_id": "S2", "name": "Wait for the made-up reply", "needs": ["step:S1"], "proof": "NONE",
             "deadline": {"counted_from": "S1", "court_days": 7, "rule_ref": "Made-up Rule 1"}},
            {"step_id": "S3", "name": "File the made-up response", "needs": ["step:S1"], "proof": "NONE",
             "deadline": {"counted_from": "S1", "court_days": 10, "rule_ref": "Made-up Rule 2"}},
        ],
        "decision_tables": [],
    })


def _done(step_id: str, done_on: str) -> dict:
    """A done step. Inputs: its fields. Outputs: a dict. Errors: none."""
    return {"step_id": step_id, "done_on": done_on, "proof_doc_id": None, "proof_quote": None}


class UclrcdeBatchCD1Tests(unittest.TestCase):
    """Tests for instructions CD-1-01 to CD-1-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: COURT = DAYS -> almanac")

    def setUp(self) -> None:
        """Make a temporary database path. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_cd1_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _record(self) -> dict:
        """Record the carried rows. Inputs: none. Outputs: the result. Errors: none."""
        return court_days.record_court_days(self.db, "BC", _rows(), dict(court_days.BC_COURT_DAY_CHECK))

    def _count(self, **changes) -> dict:
        """Count a made-up deadline after recording. Inputs: request changes. Outputs: the result. Errors: none."""
        return court_days.count_calendar_deadline(self.db, "BC", _request(**changes))

    def test_cd1_01_checks_the_carried_rows_and_easter_rule(self) -> None:
        """The carried rows pass and the Easter rule matches. Inputs: none. Outputs: none. Errors: none."""
        self.assertEqual(court_days.easter_monday(2026), "2026-04-06")
        self.assertEqual(court_days.easter_monday(2027), "2027-03-29")
        checked = court_days.check_court_day_rows(_rows())
        self.assertEqual(checked["status"], "OK")
        self.assertEqual(checked["years"], [2026, 2027])
        self.assertEqual(len(checked["rows"]), 29)
        self.assertEqual([item["date"] for item in checked["uncertain"]], ["2026-12-28", "2027-12-27", "2027-12-28"])
        self.assertEqual([row["date"] for row in checked["rows"]], sorted(row["date"] for row in _rows()))
        shuffled = list(reversed(_rows()))
        self.assertEqual(court_days.check_court_day_rows(shuffled)["rows"][0]["date"], "2026-01-01")

    def test_cd1_01_rejects_bad_rows(self) -> None:
        """Typos, bad sources and bad years are refused. Inputs: none. Outputs: none. Errors: none."""
        wrong_weekday = _row_of("2026-04-06")
        wrong_weekday["weekday"] = "Tue"
        bad_source = _row_of("2026-04-06")
        bad_source["sources"] = ["https://example.com/page"]
        plain_http = _row_of("2026-04-06")
        plain_http["sources"] = ["http://www2.gov.bc.ca/page"]
        bad_computed = _row_of("2027-03-29")
        bad_computed.update({"date": "2027-03-30", "weekday": "Tue"})
        extra_key = _row_of("2026-04-06")
        extra_key["note"] = "extra"
        future = _row_of("2026-04-06")
        future["read_on"] = "2999-01-01"
        for bad in (wrong_weekday, bad_source, plain_http, bad_computed, extra_key, future):
            with self.assertRaisesRegex(ValueError, "^CD_BAD_ROWS"):
                court_days.check_court_day_rows([bad])
        twice = _rows() + [_row_of("2026-04-06")]
        with self.assertRaisesRegex(ValueError, "^CD_BAD_ROWS: row '2026-04-06'"):
            court_days.check_court_day_rows(twice)
        with self.assertRaisesRegex(ValueError, "^CD_BAD_ROWS"):
            court_days.check_court_day_rows([])
        for bad_year in (True, 1899, 2200, "2026", 2026.0):
            with self.assertRaisesRegex(ValueError, "^CD_BAD_YEAR"):
                court_days.easter_monday(bad_year)

    def test_cd1_02_records_once_and_shows_corrections(self) -> None:
        """Rows are recorded once and a correction adds a row. Inputs: none. Outputs: none. Errors: none."""
        first = self._record()
        self.assertEqual(first["status"], "RECORDED")
        self.assertEqual(len(first["added_days"]), 29)
        self.assertEqual(first["changed_days"], [])
        self.assertEqual(first["years"], [{"year": 2026, "complete": 1}, {"year": 2027, "complete": 1}])
        self.assertEqual(self._record()["status"], "ALREADY_RECORDED")
        fixed = _row_of("2026-12-28")
        fixed["office_closed"] = "YES"
        check = dict(court_days.BC_COURT_DAY_CHECK, years_complete=[2026])
        again = court_days.record_court_days(self.db, "BC", [fixed], check)
        self.assertEqual(again["status"], "RECORDED")
        self.assertEqual(again["changed_days"], ["2026-12-28"])
        self.assertEqual(again["added_days"], [])
        conn = sqlite3.connect(self.db)
        try:
            kept = conn.execute("SELECT COUNT(*) FROM cd_court_days WHERE day = '2026-12-28'").fetchone()[0]
            total = conn.execute("SELECT COUNT(*) FROM cd_court_days").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual((kept, total), (2, 30))
        with self.assertRaisesRegex(ValueError, "^CD_BAD_ROWS.*corrected"):
            self._record()
        built = court_days.build_court_day_table(self.db, "BC", "2026-01-01", "2026-12-31")
        self.assertIn("2026-12-28", built["table"]["closed_dates"])

    def test_cd1_02_rejects_bad_check(self) -> None:
        """A bad check or jurisdiction adds nothing. Inputs: none. Outputs: none. Errors: none."""
        base = court_days.BC_COURT_DAY_CHECK
        bad_checks = (
            dict(base, checked_by="C1"),
            dict(base, years_complete=[2025]),
            dict(base, checked_on="2999-01-01"),
            dict(base, how=""),
            dict(base, years_complete=[2026, 2026]),
            {key: value for key, value in base.items() if key != "how"},
        )
        for check in bad_checks:
            with self.assertRaisesRegex(ValueError, "^CD_BAD_CHECK"):
                court_days.record_court_days(self.db, "BC", _rows(), check)
        with self.assertRaisesRegex(ValueError, "^CD_BAD_CHECK"):
            court_days.record_court_days(self.db, "ON", _rows(), dict(base))
        with self.assertRaisesRegex(ValueError, "^CD_BAD_JURISDICTION"):
            court_days.record_court_days(self.db, "ZZ", _rows(), dict(base, jurisdiction="ZZ"))
        with self.assertRaisesRegex(ValueError, "^CD_BAD_ROWS"):
            court_days.record_court_days(self.db, "BC", [{"date": "2026-01-01"}], dict(base))
        conn = core.open_uclrcde_db(self.db)
        try:
            tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            count = conn.execute("SELECT COUNT(*) FROM cd_court_days").fetchone()[0] if "cd_court_days" in tables else 0
            checks = conn.execute("SELECT COUNT(*) FROM cd_year_checks").fetchone()[0] if "cd_year_checks" in tables else 0
        finally:
            conn.close()
        self.assertEqual((count, checks), (0, 0))

    def test_cd1_03_builds_pe1_table_with_uncertain_days_apart(self) -> None:
        """The table has PE-1's nine fields and keeps uncertain days out. Inputs: none. Outputs: none. Errors: none."""
        self._record()
        built = court_days.build_court_day_table(self.db, "BC", "2026-01-01", "2027-12-31")
        self.assertEqual(built["status"], "VERIFIED")
        table = built["table"]
        self.assertEqual(set(table), {
            "status", "jurisdiction", "source", "verified_by", "verified_on",
            "covers_from", "covers_to", "closed_weekdays", "closed_dates"})
        self.assertEqual(len(table["closed_dates"]), 26)
        self.assertEqual(table["closed_dates"], sorted(table["closed_dates"]))
        self.assertNotIn("2026-12-28", table["closed_dates"])
        self.assertEqual(table["closed_weekdays"], [5, 6])
        self.assertEqual((table["verified_by"], table["verified_on"]), ("CLAUDE", "2026-11-19"))
        self.assertEqual([item["date"] for item in built["uncertain_dates"]], ["2026-12-28", "2027-12-27", "2027-12-28"])
        self.assertEqual(built["uncertain_holidays"], ["2026-10-12", "2027-10-11"])
        self.assertIn("2026-12-26", built["holidays"])
        self.assertNotIn("2026-10-12", built["holidays"])
        self.assertEqual(built["sources"], sorted(set(built["sources"])))
        self.assertIn("not checked by a lawyer", built["check_line"])
        self.assertEqual(built["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(len(table["source"]) <= 200, True)
        short = court_days.build_court_day_table(self.db, "BC", "2026-01-01", "2026-06-30")
        self.assertNotIn("2026-12-25", short["table"]["closed_dates"])

    def test_cd1_03_gives_draft_without_a_complete_year(self) -> None:
        """A missing year gives a DRAFT and no table. Inputs: none. Outputs: none. Errors: none."""
        empty = court_days.build_court_day_table(self.db, "BC", "2026-01-01", "2026-12-31")
        self.assertEqual((empty["status"], empty["table"], empty["missing_years"]), ("DRAFT", None, [2026]))
        self._record()
        draft = court_days.build_court_day_table(self.db, "BC", "2026-01-01", "2028-12-31")
        self.assertEqual(draft["status"], "DRAFT")
        self.assertIsNone(draft["table"])
        self.assertEqual(draft["missing_years"], [2028])
        self.assertEqual(draft["reason"], "no complete check for 2028; no date is counted")
        incomplete = dict(court_days.BC_COURT_DAY_CHECK, years_complete=[], checked_on="2026-11-20")
        court_days.record_court_days(self.db, "BC", [_row_of("2027-01-01")], incomplete)
        self.assertEqual(court_days.build_court_day_table(self.db, "BC", "2027-01-01", "2027-12-31")["missing_years"], [2027])
        for start, end in (("2026-12-31", "2026-01-01"), ("2026-01-01", "2029-12-31"), ("2026-02-30", "2026-12-31")):
            with self.assertRaisesRegex(ValueError, "^CD_BAD_COVER"):
                court_days.build_court_day_table(self.db, "BC", start, end)
        with self.assertRaisesRegex(ValueError, "^CD_BAD_JURISDICTION"):
            court_days.build_court_day_table(self.db, "ZZ", "2026-01-01", "2026-12-31")

    def test_cd1_04_counts_with_holiday_and_registry_moves(self) -> None:
        """Last days move exactly as the Interpretation Act says. Inputs: none. Outputs: none. Errors: none."""
        self._record()
        good_friday = self._count()
        self.assertEqual((good_friday["status"], good_friday["raw_last_day"], good_friday["last_day"]), ("COUNTED", "2026-04-03", "2026-04-04"))
        self.assertIsNone(good_friday["other_possible_day"])
        self.assertEqual(good_friday["moves"][0]["why"], "holiday (Interpretation Act s.25(3)(a)): next day that is not a holiday")
        self.assertEqual(
            good_friday["line"],
            "Information only: 21 days after 2026-03-13 gives 2026-04-04. Check the court's own rule SYNTH-RULE-1.")
        self.assertFalse(good_friday["ai_used"])
        self.assertEqual(good_friday["notice"], core.LEGAL_INFORMATION_NOTICE)
        at_registry = self._count(office_act=True)
        self.assertEqual(at_registry["last_day"], "2026-04-07")
        self.assertEqual([move["to"] for move in at_registry["moves"]], ["2026-04-04", "2026-04-07"])
        clear = self._count(from_date="2026-07-10", days=7, direction="BEFORE", clear_days=True)
        self.assertEqual(clear["last_day"], "2026-07-02")
        self.assertIn("7 clear days before 2026-07-10", clear["line"])
        short = self._count(from_date="2026-07-06", days=5, direction="BEFORE")
        self.assertEqual((short["raw_last_day"], short["last_day"]), ("2026-07-01", "2026-06-30"))
        self.assertTrue(any("22-4(1)" in line for line in short["warnings"]))
        skipping = self._count(from_date="2026-07-06", days=5, direction="BEFORE", skip_holidays=True)
        self.assertEqual(skipping["last_day"], "2026-06-29")
        self.assertFalse(any("22-4(1)" in line for line in skipping["warnings"]))
        thanksgiving = self._count(from_date="2026-10-02", days=10)
        self.assertEqual((thanksgiving["last_day"], thanksgiving["other_possible_day"]), ("2026-10-12", "2026-10-13"))
        self.assertEqual([item["date"] for item in thanksgiving["uncertain_days_used"]], ["2026-10-12"])
        boxing = self._count(from_date="2026-12-18", days=10, office_act=True)
        self.assertEqual((boxing["last_day"], boxing["other_possible_day"]), ("2026-12-28", "2026-12-29"))
        before_registry = self._count(from_date="2026-07-06", days=7, direction="BEFORE", office_act=True)
        self.assertTrue(any("s.25(4)(b)" in line for line in before_registry["warnings"]))

    def test_cd1_04_refuses_bad_request_or_unchecked_years(self) -> None:
        """Bad requests are refused and unchecked years count nothing. Inputs: none. Outputs: none. Errors: none."""
        self._record()
        bad_requests = (
            _request(days=0), _request(days=True), _request(direction="LATER"),
            _request(clear_days=True, skip_holidays=True), dict(_request(), today="2026-01-01"),
            _request(from_date="2026-02-30"), _request(office_act="yes"), _request(rule_ref=""),
            {key: value for key, value in _request().items() if key != "days"},
        )
        for bad in bad_requests:
            with self.assertRaisesRegex(ValueError, "^CD_BAD_REQUEST"):
                court_days.count_calendar_deadline(self.db, "BC", bad)
        with self.assertRaisesRegex(ValueError, "^CD_BAD_JURISDICTION"):
            court_days.count_calendar_deadline(self.db, "ZZ", _request())
        with tempfile.TemporaryDirectory(prefix="uclrcde_cd1_fresh_") as fresh:
            result = court_days.count_calendar_deadline(str(Path(fresh) / "fresh.db"), "BC", _request())
        self.assertEqual((result["status"], result["last_day"]), ("NOT_CHECKED", None))
        self.assertIn("no complete check", result["reason"])
        unchecked = self._count(from_date="2028-03-01")
        self.assertEqual((unchecked["status"], unchecked["last_day"]), ("NOT_CHECKED", None))
        spanning = self._count(from_date="2026-12-31", days=365)
        self.assertEqual(spanning["status"], "NOT_CHECKED")

    def test_cd1_05_counts_court_days_through_pe1(self) -> None:
        """Court-day deadlines come from PE-1 and the checked table. Inputs: none. Outputs: none. Errors: none."""
        self._record()
        procedure.record_procedure_map(self.db, _map_json())
        done = [_done("S1", "2026-12-17")]
        result = court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", done)
        by_step = {item["step_id"]: item for item in result["deadlines"]}
        self.assertEqual((by_step["S2"]["status"], by_step["S2"]["last_day"]), ("COUNTED", "2026-12-29"))
        self.assertEqual((by_step["S3"]["status"], by_step["S3"]["last_day"]), ("COUNTED", "2027-01-04"))
        self.assertEqual(result["table_status"], "VERIFIED")
        self.assertEqual(result["missing_years"], [])
        s2 = next(item for item in result["uncertain_in_period"] if item["step_id"] == "S2")
        self.assertEqual(s2["dates"], ["2026-12-28"])
        self.assertTrue(s2["lines"][0].startswith("2026-12-28 was counted as a court day but may be closed ("))
        self.assertTrue(s2["lines"][0].endswith("if it is, the last day is one court day later."))
        self.assertIn("not checked by a lawyer", result["check_line"])
        self.assertIn("map_id", result)
        easter = court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", [_done("S1", "2026-03-27")])
        s3 = next(item for item in easter["deadlines"] if item["step_id"] == "S3")
        self.assertEqual(s3["last_day"], "2026-04-14")
        self.assertTrue(all(item["lines"] == [] for item in easter["uncertain_in_period"]))
        before = copy.deepcopy(done)
        court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", done)
        self.assertEqual(done, before)
        nothing = court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", [])
        self.assertEqual((nothing["table_status"], nothing["missing_years"]), ("NOT_NEEDED", []))
        self.assertTrue(all(item["status"] == "WAITING" for item in nothing["deadlines"]))

    def test_cd1_05_gives_not_checked_outside_checked_years(self) -> None:
        """Unchecked years give NOT_CHECKED and bad input keeps PE-1's codes. Inputs: none. Outputs: none. Errors: none."""
        self._record()
        procedure.record_procedure_map(self.db, _map_json())
        old = court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", [_done("S1", "2025-06-02")])
        self.assertEqual(old["table_status"], "DRAFT")
        self.assertEqual(old["missing_years"], [2025])
        self.assertEqual({item["step_id"]: item["status"] for item in old["deadlines"]}, {"S2": "NOT_CHECKED", "S3": "NOT_CHECKED"})
        self.assertEqual(old["uncertain_in_period"], [])
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-NONE", [_done("S1", "2026-03-27")])
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_STEP"):
            court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", [_done("S9", "2026-03-27")])
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", "not a list")
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", [_done("S1", "2026-02-30")])
        with self.assertRaisesRegex(ValueError, "^CD_BAD_COVER"):
            court_days.count_court_day_deadlines(self.db, "MAP-SYNTH-DAYS", [_done("S1", "2024-01-05"), _done("S2", "2026-01-05")])
        with tempfile.TemporaryDirectory(prefix="uclrcde_cd1_nomap_") as fresh:
            with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
                court_days.count_court_day_deadlines(str(Path(fresh) / "none.db"), "MAP-SYNTH-DAYS", [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
