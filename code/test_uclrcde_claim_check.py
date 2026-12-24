"""Synthetic offline tests for the number claim checker (apccs #540).

Made-up data only, in temporary folders. Network requests stay on the
local fixture server (the child support tables lock the same way the
LC-1 tests lock them). Run from code/ with
python3 test_uclrcde_claim_check.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import uclrcde_claim_check as claim_check
import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_law_math as law
import uclrcde_source_registry as registry
import uclrcde_sources as sources

MATTER = "MATTER-SYNTH-0001"
SOURCE_DOC = "DOC-SYNTH-CLAIM-1"
COUNT = claim_check.FUNCTION_COUNT_DEADLINE
DEADLINE = claim_check.FUNCTION_DEADLINE_FOR
SUPPORT = claim_check.FUNCTION_CHILD_SUPPORT


def _count_request(**changes):
    built = {"from_date": "2026-03-13", "days": 4, "direction": "AFTER", "clear_days": False,
             "skip_holidays": False, "office_act": False, "rule_ref": "SYNTH-RULE-1"}
    built.update(changes)
    return built


def _count_claim(**changes):
    built = {"claim_text": "The made-up deadline is 4 days after the trigger date.",
             "value": 4, "units": "days", "function": COUNT,
             "inputs": {"jurisdiction": "BC", "request": _count_request()}, "rounding": "NONE"}
    built.update(changes)
    return built


class UclrcdeClaimCheck540CourtDaysTests(unittest.TestCase):
    """Claim checks against the court-day counter (apccs #540)."""

    @classmethod
    def setUpClass(cls):
        """Print the canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: CLAIM = COUNT -> almanac")

    def setUp(self):
        """Temporary database, carried court days recorded, one locked source.

        Inputs: none. Outputs: none. Errors: none.
        """
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_claim_")
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        recorded = court_days.record_court_days(
            self.db, "BC", copy.deepcopy(list(court_days.BC_COURT_DAY_ROWS)), dict(court_days.BC_COURT_DAY_CHECK)
        )
        self.assertEqual(recorded["status"], "RECORDED")
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, SOURCE_DOC, "Made-up source", "Made-up source text for claims.", "MADE_UP"
        )

    def test_540_match(self):
        claim_check.record_number_claim(self.db, MATTER, _count_claim())
        result = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual(result["overall"], "CLEAR")
        self.assertFalse(result["blocked"])
        self.assertEqual(len(result["claims"]), 1)
        entry = result["claims"][0]
        self.assertEqual((entry["status"], entry["expected"], entry["observed"]), ("MATCH", "4", "4"))
        self.assertFalse(entry["stale"])
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_540_mismatch_blocks(self):
        claim_check.record_number_claim(self.db, MATTER, _count_claim(value=5))
        result = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual(result["claims"][0]["status"], "MISMATCH")
        self.assertEqual(result["claims"][0]["expected"], "4")
        self.assertEqual(result["overall"], "BLOCK")
        self.assertTrue(result["blocked"])

    def test_540_cannot_recompute_is_listed_not_hidden(self):
        claim_check.record_number_claim(
            self.db, MATTER,
            _count_claim(inputs={"jurisdiction": "BC", "request": _count_request(from_date="2030-03-13")}),
        )
        result = claim_check.check_number_claims(self.db, MATTER)
        entry = result["claims"][0]
        self.assertEqual(entry["status"], "CANNOT_RECOMPUTE")
        self.assertTrue(entry["reason"])
        self.assertEqual(result["unchecked"], [entry["claim_id"]])
        self.assertEqual(result["overall"], "CLEAR")

    def test_540_stale_when_the_source_behind_a_claim_changes(self):
        claim_check.record_number_claim(self.db, MATTER, _count_claim(source_doc_id=SOURCE_DOC))
        first = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual(first["stale"], [])
        changed = "Made-up source text, changed after the claim was recorded."
        conn = sqlite3.connect(self.db)
        try:
            with conn:
                conn.execute(
                    "UPDATE source_documents SET raw_text = ?, sha256 = ? WHERE doc_id = ?",
                    (changed, hashlib.sha256(changed.encode("utf-8")).hexdigest(), SOURCE_DOC),
                )
        finally:
            conn.close()
        second = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual(second["stale"], [second["claims"][0]["claim_id"]])
        self.assertTrue(second["claims"][0]["stale"])
        self.assertEqual(second["claims"][0]["status"], "MATCH")  # stale claims still rerun

    def test_540_no_claims_is_clear(self):
        result = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual(result["claims"], [])
        self.assertEqual(result["overall"], "CLEAR")

    def test_540_record_bad_inputs_raise(self):
        bad_claims = [
            "not a dict",
            {k: v for k, v in _count_claim().items() if k != "units"},
            _count_claim(extra_field=1),
            _count_claim(function="uclrcde_core.open_uclrcde_db"),
            _count_claim(rounding="ROUGH"),
            _count_claim(value="four"),
            _count_claim(value=True),
            _count_claim(inputs=["not", "a", "dict"]),
            _count_claim(inputs={"request": object()}),
            _count_claim(source_doc_id="DOC-SYNTH-MISSING"),
            _count_claim(claim_text="   "),
        ]
        for bad in bad_claims:
            with self.assertRaises(ValueError, msg=repr(bad)[:80]):
                claim_check.record_number_claim(self.db, MATTER, bad)
        with self.assertRaises(ValueError):
            claim_check.record_number_claim(self.db, "MATTER-SYNTH-MISSING", _count_claim())
        with self.assertRaises(ValueError):
            claim_check.check_number_claims(self.db, "MATTER-SYNTH-MISSING")


QUOTE_DL = "For the made-up reply, count ten calendar days after the practice notice."


class UclrcdeClaimCheck540DeadlineTests(unittest.TestCase):
    """Claim checks against the deadline catalogue counter (apccs #540)."""

    @classmethod
    def setUpClass(cls):
        """Print the canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: CLAIM = DEADLINE -> almanac")

    def setUp(self):
        """Temporary database with a made-up deadline rule and a full 2099 calendar.

        Inputs: none. Outputs: none. Errors: none.
        """
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_claim_dl_")
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, "DOC-SYNTH-CLAIM-DL", "Made-up procedure notice",
            "Practice notice. " + QUOTE_DL, "MADE_UP",
        )
        entry = {"deadline_id": "DEADLINE-SYNTH-CLAIM", "kind": "reply", "forum": "Made-up court",
                 "rule_citation": "Made-up rule for practice", "doc_id": "DOC-SYNTH-CLAIM-DL",
                 "quote": QUOTE_DL, "trigger": "Practice notice received", "period_value": 10,
                 "period_unit": "days", "counting_method": "calendar"}
        self.assertEqual(law.record_deadline_rule(self.db, entry, "Jane Roe")["status"], "NOT CHECKED")
        first, after = date(2099, 1, 1), date(2100, 1, 1)
        rows = []
        for index in range((after - first).days):
            day = first + timedelta(days=index)
            closed = "YES" if day.weekday() >= 5 or day == date(2099, 6, 17) else "NO"
            rows.append({"date": day.isoformat(), "weekday": court_days._WEEKDAYS[day.weekday()],
                         "office_closed": closed, "s29_holiday": closed, "date_source": "PAGE",
                         "reason": "Made-up court-day fixture", "read_on": "2026-11-29",
                         "sources": ["https://www.bccourts.ca/synthetic-claim-calendar"]})
        check = {"jurisdiction": "BC", "checked_by": "JR", "checked_on": "2026-11-29",
                 "how": "Complete made-up calendar for claim tests", "years_complete": [2099]}
        self.assertEqual(court_days.record_court_days(self.db, "BC", rows, check)["status"], "RECORDED")

    def _deadline_claim(self, **changes):
        built = {"claim_text": "The made-up reply is due 10 days after the practice notice.",
                 "value": 10, "units": "days", "function": DEADLINE,
                 "inputs": {"deadline_id": "DEADLINE-SYNTH-CLAIM", "trigger_date": "2099-06-15",
                            "jurisdiction": "BC"},
                 "rounding": "NONE"}
        built.update(changes)
        return built

    def test_540_deadline_match_and_mismatch(self):
        claim_check.record_number_claim(self.db, MATTER, self._deadline_claim())
        claim_check.record_number_claim(self.db, MATTER, self._deadline_claim(value=9))
        result = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual([c["status"] for c in result["claims"]], ["MATCH", "MISMATCH"])
        self.assertEqual(result["claims"][0]["expected"], "10")
        self.assertEqual(result["overall"], "BLOCK")


SEED = Path(__file__).with_name("uclrcde_sources_seed.json")
CORRECTIONS = SEED.with_name("uclrcde_sources_seed_corrections_2026-11-29.json")
LC_CORRECTIONS = SEED.with_name("uclrcde_sources_seed_corrections_2026-11-29c.json")
TABLE_PATH = "/eng/regulations/SOR-97-175.xml"


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = self.server.replies.get(self.path, (404, b""))
        self.send_response(status)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def _table_xml():
    labels = ("One child", "Two children", "Three children", "Four children",
              "Five children", "Six or more children")
    groups = []
    for count, label in enumerate(labels, 1):
        groups.append(f"""<TableGroup><Title>Federal Child Support Tables</Title>
          <Heading>Province :\n British Columbia</Heading><Heading>{label}</Heading>
          <tgroup><thead><row><entry>Made-up column heading</entry></row></thead><tbody>
            <row><entry>$1,000</entry><entry>49,999</entry><entry>${100 * count}</entry><entry>0%</entry><entry>$1,000</entry></row>
            <row><entry>$ 50,000</entry><entry></entry><entry>${200 * count:,}</entry><entry>1.5%</entry><entry>50,000</entry></row>
          </tbody></tgroup></TableGroup>""")
    return ('<!DOCTYPE Regulation SYSTEM "fixture.dtd">\n'
            '<Regulation xmlns:lims="http://justice.gc.ca/lims" lims:pit-date="2099-06-01" '
            f'lims:current-date="2099-06-25"><Schedule><Label>SCHEDULE I</Label>{"".join(groups)}</Schedule></Regulation>')


class UclrcdeClaimCheck540SupportTests(unittest.TestCase):
    """Claim checks against the child support estimate (apccs #540)."""

    @classmethod
    def setUpClass(cls):
        """Start the local fixture server once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: CLAIM = SUPPORT -> almanac")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        cls.addClassCleanup(cls.server.server_close)
        cls.server.replies = {}
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.stop_server)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def stop_server(cls):
        cls.server.shutdown()
        cls.thread.join(3)

    def setUp(self):
        """Temporary database with the made-up child support tables locked.

        Inputs: none. Outputs: none. Errors: none.
        """
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_claim_support_")
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        self.moment = datetime(2026, 11, 30, tzinfo=timezone.utc).timestamp()
        self.enterContext(patch.object(registry, "_RATE_STATE", {}))
        self.enterContext(patch.object(sources, "_JUSTICE_LAWS_RATE_STATE",
                                       {"day": None, "count": 0, "last_request": None}))
        for seed in (SEED, CORRECTIONS, self._lc_seed()):
            registry.load_seed_sources(self.db, seed, "Jane Roe")
        self.server.replies[TABLE_PATH] = (200, _table_xml().encode("utf-8"))
        locked = law.lock_child_support_tables(self.db, MATTER, True, self.base_url, self.clock, self.sleep)
        self.assertEqual(locked["status"], "LOCKED", locked)
        self.request = {"on_date": "2099-06-10", "pattern": "one_home",
                        "incomes": {"parent_a": 25_000, "parent_b": 50_001},
                        "children": {"parent_a": 2, "parent_b": 0}}

    def clock(self):
        return self.moment

    def sleep(self, seconds):
        self.moment += seconds

    def _lc_seed(self):
        """The LC corrections seed, rebuilt beside the database when absent.

        The clean-copy exporter bundles only the three older seed files,
        so inside an extracted clean copy the LC corrections file is
        missing; rebuild it from the corrections file, the same method
        the LC-1 tests use. Inputs: none. Outputs: a seed file path.
        Errors: none.
        """
        if LC_CORRECTIONS.is_file():
            return LC_CORRECTIONS
        prior = next(row for row in json.loads(CORRECTIONS.read_text(encoding="utf-8"))
                     if row["source_id"] == "justice-laws")
        fallback = Path(self.db).with_name(LC_CORRECTIONS.name)
        fallback.write_text(json.dumps([{**prior, "allowed_uses": ["look_up", "store_copy"], "verified": True,
                                         "terms_url": "https://github.com/justicecanada/laws-lois-xml/blob/main/LICENSE.md",
                                         "required_notice": "Contains information licensed under the Open Government Licence – Canada.",
                                         "terms_read_on": "2026-11-29", "checked_by": "Claude"}]),
                            encoding="utf-8")
        return fallback

    def _support_claim(self, **changes):
        built = {"claim_text": "The made-up table amount is $400.02 per month.",
                 "value": "400.02", "units": "CAD per month", "function": SUPPORT,
                 "inputs": {"request": self.request}, "rounding": "NONE"}
        built.update(changes)
        return built

    def test_540_support_match(self):
        claim_check.record_number_claim(self.db, MATTER, self._support_claim())
        result = claim_check.check_number_claims(self.db, MATTER)
        entry = result["claims"][0]
        self.assertEqual((entry["status"], entry["expected"]), ("MATCH", "400.02"))
        self.assertEqual(result["overall"], "CLEAR")

    def test_540_support_mismatch_blocks(self):
        claim_check.record_number_claim(self.db, MATTER, self._support_claim(value="401.00"))
        result = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual(result["claims"][0]["status"], "MISMATCH")
        self.assertEqual(result["overall"], "BLOCK")

    def test_540_support_rounding_edge(self):
        claim_check.record_number_claim(self.db, MATTER, self._support_claim(value=400, rounding="WHOLE"))
        claim_check.record_number_claim(self.db, MATTER, self._support_claim(value=400, rounding="NONE"))
        claim_check.record_number_claim(self.db, MATTER, self._support_claim(value="400.03", rounding="CENTS"))
        result = claim_check.check_number_claims(self.db, MATTER)
        self.assertEqual([c["status"] for c in result["claims"]], ["MATCH", "MISMATCH", "MISMATCH"])

    def test_540_support_cannot_recompute(self):
        spousal = {**self.request, "pattern": "spousal"}
        claim_check.record_number_claim(self.db, MATTER, self._support_claim(inputs={"request": spousal}))
        result = claim_check.check_number_claims(self.db, MATTER)
        entry = result["claims"][0]
        self.assertEqual(entry["status"], "CANNOT_RECOMPUTE")
        self.assertTrue(entry["reason"])
        self.assertEqual(result["unchecked"], [entry["claim_id"]])


if __name__ == "__main__":
    unittest.main()
