"""Offline tests for Batch SR-1, run from code/ with python3."""

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import uclrcde_source_registry as registry
from uclrcde_oracle import BC_KPL_STATEMENT
from uclrcde_sources import JUSTICE_LAWS_XML_BASE


_SEED = Path(__file__).with_name("uclrcde_sources_seed.json")
_TODAY = "2026-11-29"


class UclrcdeBatchSR1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: S = R -> lighthouse")

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(folder) / "synthetic.db"
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp()
        self.sleeps = []
        self.enterContext(patch.object(registry, "_RATE_STATE", {}))

    def entry(self, **changes):
        return {
            "source_id": "synthetic-law", "name": "Made-up Law Index", "owner": "Example Publisher",
            "access": "api", "base_url": "https://law.example.invalid/catalog", "needs_key": False,
            "key_signup_url": None, "cost_text": "Free", "limit_per_day": None,
            "limit_per_second": None, "allowed_uses": ["look_up"], "bulk_allowed": False,
            "required_notice": "Synthetic notice.", "terms_url": "https://law.example.invalid/terms",
            "terms_read_on": _TODAY, "verified": True, "checked_by": "Example Checker", **changes,
        }

    def register(self, **changes):
        return registry.register_source(self.db, self.entry(**changes), "Example Writer")

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def gate(self, source_id="synthetic-law", purpose="look_up", approved=True, today=_TODAY, **options):
        return registry.gate_source_request(self.db, source_id, purpose, approved, today,
                                            lambda: self.now, self.sleep, **options)

    def rows(self, query):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(query).fetchall()

    def test_sr_1_01_appends_versions_and_keeps_the_earlier_entry(self):
        self.assertEqual(self.register(), 1)
        self.assertEqual(self.register(), 1)
        self.assertEqual(self.register(name="Revised Made-up Index"), 2)
        self.assertEqual(self.register(source_id="another-index"), 1)
        rows = self.rows("SELECT version, entry_json, written_by FROM source_registry "
                         "WHERE source_id = 'synthetic-law' ORDER BY version")
        self.assertEqual([row[0] for row in rows], [1, 2])
        self.assertEqual([json.loads(row[1])["name"] for row in rows],
                         ["Made-up Law Index", "Revised Made-up Index"])
        self.assertEqual([row[2] for row in rows], ["Example Writer", "Example Writer"])

    def test_sr_1_01_concurrent_writers_get_distinct_versions(self):
        self.register()
        with ThreadPoolExecutor(max_workers=4) as pool:
            versions = list(pool.map(lambda index: self.register(name=f"Synthetic index {index}"), range(6)))
        self.assertEqual(sorted(versions), list(range(2, 8)))

    def test_sr_1_01_missing_and_wrong_typed_fields_name_the_problem(self):
        for field in self.entry().keys() - {"key_signup_url"}:
            with self.subTest(missing=field), self.assertRaisesRegex(ValueError, field):
                entry = self.entry()
                del entry[field]
                registry.register_source(self.db, entry, "Example Writer")
        wrong = {
            "source_id": "Bad Source", "name": 1, "owner": None, "access": "download",
            "base_url": [], "needs_key": 1, "key_signup_url": 1, "cost_text": None,
            "limit_per_day": False, "limit_per_second": 1.5, "allowed_uses": ["copy_everything"],
            "bulk_allowed": "yes", "required_notice": None, "terms_url": "http://law.example.invalid",
            "terms_read_on": "2026-02-31", "verified": 1, "checked_by": "", "requires_approval": 1,
        }
        for field, value in wrong.items():
            with self.subTest(wrong=field), self.assertRaisesRegex(ValueError, field):
                self.register(**{field: value})
        with self.assertRaisesRegex(ValueError, "key_signup_url"):
            self.register(needs_key=True)
        with self.assertRaisesRegex(ValueError, "written_by"):
            registry.register_source(self.db, self.entry(), None)
        self.assertFalse(self.db.exists())

    def test_sr_1_01_refuses_unsafe_or_non_https_base_urls(self):
        for url in ("http://127.0.0.1", "https://example.invalid?", "https://example.invalid#",
                    "https://reader@example.invalid", "https://@example.invalid", "https://[broken",
                    "https://example.invalid:wrong", "https://example.invalid/a\nb"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "base_url"):
                self.register(base_url=url)

    def test_sr_1_02_statuses_and_exact_staleness_boundary(self):
        self.register()
        cases = (
            ("keyed", {"needs_key": True, "key_signup_url": "https://law.example.invalid/signup"}, "NEEDS_KEY"),
            ("link", {"access": "link_out", "terms_read_on": "2025-01-01"}, "LINK_OUT_ONLY"),
            ("unchecked", {"verified": False}, "NOT_VERIFIED"),
            ("old", {"terms_read_on": "2026-06-01"}, "TERMS_STALE"),
            ("boundary", {"terms_read_on": "2026-06-02"}, "READY"),
        )
        for source_id, fields, expected in cases:
            with self.subTest(source_id=source_id):
                self.register(source_id=source_id, **fields)
                status = registry.source_status(self.db, source_id, _TODAY)
                self.assertEqual(status["status"], expected)
                self.assertTrue(status["reason"].strip())
                self.assertEqual(len(status["reason"].splitlines()), 1)
        self.register(verified=False)
        self.assertEqual(registry.source_status(self.db, "synthetic-law", _TODAY)["status"], "NOT_VERIFIED")

    def test_sr_1_02_unknown_source_and_bad_input(self):
        self.assertEqual(registry.source_status(self.db, "missing", _TODAY)["status"], "UNKNOWN_SOURCE")
        with self.assertRaisesRegex(ValueError, "source_id"):
            registry.source_status(self.db, ["missing"], _TODAY)
        with self.assertRaisesRegex(ValueError, "today"):
            registry.source_status(self.db, "missing", "2026-13-01")

    def test_sr_1_03_uses_per_source_rate_limits_and_resets_the_daily_count(self):
        self.register(limit_per_day=2, limit_per_second=4)
        self.register(source_id="another-index", limit_per_day=1, limit_per_second=1)
        first = self.gate()
        self.assertEqual(first["status"], "ALLOWED")
        self.assertEqual(first["would_send"], {
            "source_id": "synthetic-law", "base_url": "https://law.example.invalid/catalog",
            "purpose": "look_up", "bulk": False,
        })
        self.assertEqual(self.gate()["status"], "ALLOWED")
        self.assertEqual(self.sleeps, [0.25])
        self.assertEqual(self.gate()["status"], "DAILY_CAP_REACHED")
        self.assertEqual(self.gate("another-index")["status"], "ALLOWED")
        self.assertEqual(self.sleeps, [0.25])
        self.now += 86_400
        self.assertEqual(self.gate(today="2026-11-30")["status"], "ALLOWED")

    def test_sr_1_03_logs_each_block_once_without_repeating_free_form_input(self):
        self.register()
        self.register(source_id="only-link", access="link_out")
        decisions = (
            self.gate(purpose="store_copy"), self.gate(approved=False), self.gate(bulk=True),
            self.gate("only-link"), self.gate("missing"), self.gate(today="tomorrow"),
            self.gate(purpose="synthetic private text"), self.gate(source_id="private text"),
        )
        expected = ["PURPOSE_NOT_ALLOWED", "NEEDS_APPROVAL", "BULK_NOT_ALLOWED", "LINK_OUT_ONLY",
                    "UNKNOWN_SOURCE", "REFUSED", "PURPOSE_NOT_ALLOWED", "REFUSED"]
        self.assertEqual([result["status"] for result in decisions], expected)
        self.assertTrue(all("would_send" not in result for result in decisions))
        rows = self.rows("SELECT time, source_id, purpose, result, reason FROM source_request_log ORDER BY rowid")
        self.assertEqual([row[3] for row in rows], expected)
        self.assertEqual([row[4] for row in rows], [result["reason"] for result in decisions])
        self.assertEqual(rows[0][:3], ("2026-11-29T00:00:00+00:00", "synthetic-law", "store_copy"))
        self.assertNotIn("private text", repr(rows))
        self.assertEqual(self.sleeps, [])

    def test_sr_1_03_explicit_approval_opt_out_and_bulk_permission(self):
        self.register(requires_approval=False, bulk_allowed=True, limit_per_day=1)
        self.assertEqual(self.gate(bulk="false")["status"], "REFUSED")
        self.assertEqual(self.gate(approved=1)["status"], "REFUSED")
        result = self.gate(approved=False, bulk=True)
        self.assertEqual(result["status"], "ALLOWED")
        self.assertTrue(result["would_send"]["bulk"])
        self.assertEqual(self.gate()["status"], "DAILY_CAP_REACHED")
        self.register(source_id="closed", limit_per_second=0)
        self.assertEqual(self.gate("closed")["status"], "RATE_LIMIT_REACHED")

    def test_sr_1_03_gate_refuses_unverified_stale_and_missing_keys(self):
        self.register(verified=False)
        self.assertEqual(self.gate()["status"], "NOT_VERIFIED")
        self.register(terms_read_on="2025-01-01")
        self.assertEqual(self.gate()["status"], "TERMS_STALE")
        self.register(needs_key=True, key_signup_url="https://law.example.invalid/signup")
        self.assertEqual(self.gate()["status"], "NEEDS_KEY")

    def test_sr_1_03_timing_failure_is_logged_and_leaves_the_slot_available(self):
        self.register(limit_per_day=1)
        result = registry.gate_source_request(self.db, "synthetic-law", "look_up", True, _TODAY,
                                              lambda: float("inf"), self.sleep)
        self.assertEqual(result["status"], "REFUSED")
        self.assertIn("clock", result["reason"])
        self.assertEqual(self.gate()["status"], "ALLOWED")
        self.assertEqual(self.rows("SELECT result FROM source_request_log ORDER BY rowid"),
                         [("REFUSED",), ("ALLOWED",)])

    def test_sr_1_04_seed_registers_all_seven_sources_with_the_planned_restrictions(self):
        versions = registry.load_seed_sources(self.db, _SEED, "Example Writer")
        ids = {"bc-laws", "canlii", "bc-courts", "bc-provincial-court", "a2aj", "justice-laws", "justice-laws-xml"}
        self.assertEqual(versions, dict.fromkeys(ids, 1))
        self.assertEqual(registry.load_seed_sources(self.db, _SEED, "Example Writer"), versions)
        entries = {name: json.loads(encoded) for name, encoded in self.rows(
            "SELECT source_id, entry_json FROM source_registry"
        )}
        self.assertEqual(entries["bc-laws"]["required_notice"], BC_KPL_STATEMENT)
        self.assertEqual(entries["bc-laws"]["allowed_uses"], ["look_up", "store_copy", "show_public"])
        self.assertEqual(entries["canlii"]["allowed_uses"], ["look_up"])
        self.assertTrue(entries["canlii"]["needs_key"])
        self.assertIn("feedback", entries["canlii"]["key_signup_url"])
        self.assertIsNone(entries["canlii"]["limit_per_day"])
        self.assertIsNone(entries["canlii"]["limit_per_second"])
        for court in ("bc-courts", "bc-provincial-court"):
            self.assertEqual(entries[court]["access"], "link_out")
            self.assertTrue(entries[court]["verified"])
            self.assertFalse(entries[court]["bulk_allowed"])
        for unchecked in ("canlii", "a2aj", "justice-laws", "justice-laws-xml"):
            self.assertFalse(entries[unchecked]["verified"])
        for field in ("cases_cited", "cases_citing", "citing_cases_count"):
            self.assertIn(field, entries["a2aj"]["notes"])
        self.assertEqual(entries["justice-laws"]["base_url"], JUSTICE_LAWS_XML_BASE)
        self.assertEqual(entries["justice-laws-xml"]["access"], "data_feed")
        self.assertFalse(entries["justice-laws-xml"]["needs_key"])

    def test_sr_1_04_bad_json_or_entry_does_not_import_the_first_source(self):
        seed = self.db.with_name("synthetic.json")
        seed.write_text("[invalid JSON]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "seed_path"):
            registry.load_seed_sources(self.db, seed, "Example Writer")
        seed.write_text(json.dumps([self.entry(), self.entry(base_url="http://example.invalid")]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "base_url"):
            registry.load_seed_sources(self.db, seed, "Example Writer")
        self.assertFalse(self.db.exists())

    def test_sr_1_04_write_failure_rolls_back_the_import(self):
        self.register()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "CREATE TRIGGER refuse_synthetic_source BEFORE INSERT ON source_registry "
                "WHEN NEW.source_id = 'canlii' BEGIN SELECT RAISE(ABORT, 'Synthetic refusal'); END"
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "Synthetic refusal"):
            registry.load_seed_sources(self.db, _SEED, "Example Writer")
        self.assertEqual(self.rows("SELECT source_id FROM source_registry"), [("synthetic-law",)])

    def test_sr_1_05_export_has_one_complete_block_per_latest_source(self):
        actual_today = datetime.now(timezone.utc).date()
        self.register()
        self.register(name="Revised Synthetic Index", terms_read_on=actual_today.isoformat(),
                      cost_text="Synthetic cost", limit_per_day=30, limit_per_second=3)
        self.register(source_id="held", name="Held Synthetic Index", verified=False, needs_key=True,
                      key_signup_url="https://law.example.invalid/signup")
        report = registry.export_source_registry(self.db)
        blocks = report.split("\n\n")
        self.assertEqual(len(blocks), 2)
        self.assertNotIn("Made-up Law Index", report)
        for text in ("Revised Synthetic Index (synthetic-law)", "Status: READY", "Access: api",
                     "Key needed: no", "Cost: Synthetic cost", "Limits: 30 per day, 3 per second",
                     "Allowed uses: look_up", "Required notice: Synthetic notice.",
                     "Terms: https://law.example.invalid/terms", f"Terms read on: {actual_today.isoformat()}",
                     "Verified: yes"):
            self.assertIn(text, blocks[1])
        self.assertIn("Status: NOT_VERIFIED", blocks[0])
        self.assertIn("Key needed: yes", blocks[0])
        self.assertIn("Verified: no", blocks[0])

    def test_sr_1_05_empty_registry_and_bad_database_path(self):
        self.assertEqual(registry.export_source_registry(self.db), "")
        self.register(terms_read_on=(datetime.now(timezone.utc).date() - timedelta(days=181)).isoformat())
        self.assertIn("Status: TERMS_STALE", registry.export_source_registry(self.db))
        with self.assertRaisesRegex(ValueError, "db_path"):
            registry.export_source_registry(self.db.parent)


if __name__ == "__main__":
    unittest.main()
