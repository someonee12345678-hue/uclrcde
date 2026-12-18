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


import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class UclrcdeBatchSR2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: K = V -> keyring")

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.vault = self.folder / "device"
        self.db = self.folder / "sources.db"
        self.source = "synthetic-keyed"
        self.secret = "synthetic-local-example-8862"
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp()
        self.enterContext(patch.object(registry, "_VAULTS", set()))
        self.enterContext(patch.object(registry, "_RATE_STATE", {}))

    def register(self, **changes):
        entry = {
            "source_id": self.source, "name": "Synthetic Search", "owner": "Example Publisher",
            "access": "api", "base_url": "https://legal.example.invalid", "needs_key": True,
            "key_signup_url": "https://legal.example.invalid/signup", "cost_text": "Synthetic free access",
            "limit_per_day": None, "limit_per_second": None, "allowed_uses": ["look_up"],
            "bulk_allowed": False, "required_notice": "Synthetic notice", "verified": True,
            "terms_url": "https://legal.example.invalid/terms", "terms_read_on": _TODAY,
            "checked_by": "Example Checker", "notes": "Search the synthetic public index.", **changes,
        }
        return registry.register_source(self.db, entry, "Example Writer")

    def store(self, value=None):
        if value is None:
            value = self.secret
        return registry.store_source_key(self.vault, self.source, value)

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def serve(self):
        received = []

        class ProbeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                received.append((self.path, self.headers.get("Authorization")))
                status = int(self.path.strip("/").split("?")[0])
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/200")
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), ProbeHandler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        host = f"127.0.0.1:{server.server_port}"
        return "https://" + host, "http://" + host, received

    def check(self, url):
        return registry.check_source_key(self.db, self.vault, self.source, url, self.clock, self.sleep)

    def device_gate(self, purpose="look_up", approved=True, **options):
        return registry.device_gate_source_request(self.db, self.vault, self.source, purpose, approved,
                                                   _TODAY, self.clock, self.sleep, **options)

    def test_sr_2_01_stores_and_replaces_private_key_on_device(self):
        registry.export_source_registry(self.folder / "vault-registry.db")
        self.assertEqual(self.store(), {"status": "KEY_STORED", "masked_key": "****8862", "encrypted": False})
        keys = self.vault / "keys"
        key_file = keys / f"{self.source}.key"
        self.assertEqual(stat.S_IMODE(keys.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(key_file.stat().st_mode), 0o600)
        self.assertEqual(key_file.read_text(encoding="utf-8"), self.secret)
        self.assertFalse(self.db.exists())
        self.assertEqual(self.store("new-synthetic-example")['masked_key'], "****mple")
        self.assertEqual(key_file.read_text(encoding="utf-8"), "new-synthetic-example")
        self.assertEqual(list(keys.iterdir()), [key_file])
        self.assertIsNone(registry.KEY_ENCRYPTION_ADAPTER)

    def test_sr_2_01_rejects_bad_keys_inside_repo_and_linked_storage(self):
        for bad_key in ("", "two words", "line\nbreak", "tab\tgap", "x" * 513, None):
            with self.subTest(bad_key=repr(bad_key)), self.assertRaisesRegex(ValueError, "key_text"):
                registry.store_source_key(self.vault, self.source, bad_key)
        with self.assertRaisesRegex(ValueError, "source_id"):
            registry.store_source_key(self.vault, "../../outside", self.secret)
        with self.assertRaisesRegex(ValueError, "outside the repository"):
            registry.store_source_key(Path(registry.__file__).resolve().parent, self.source, self.secret)
        alias = self.folder / "repository-alias"
        alias.symlink_to(Path(registry.__file__).resolve().parent, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "outside the repository"):
            registry.store_source_key(alias, self.source, self.secret)
        external = self.folder / "other"
        external.mkdir(mode=0o700)
        self.vault.mkdir()
        (self.vault / "keys").symlink_to(external, target_is_directory=True)
        registry.export_source_registry(self.db)
        with self.assertRaisesRegex(ValueError, "private keys folder"):
            self.store()
        self.assertEqual(list(external.iterdir()), [])

    def test_sr_2_02_setup_lists_only_keyed_sources_and_storage_state(self):
        self.register()
        self.register(source_id="synthetic-free", needs_key=False, key_signup_url=None)
        before = registry.key_setup_steps(self.db, self.vault)
        self.assertFalse(before["encrypted"])
        self.assertEqual(len(before["sources"]), 1)
        entry = before["sources"][0]
        self.assertEqual(entry["name"], "Synthetic Search")
        self.assertEqual(entry["why"], "Search the synthetic public index.")
        self.assertEqual(entry["cost_text"], "Synthetic free access")
        self.assertEqual(entry["key_signup_url"], "https://legal.example.invalid/signup")
        self.assertIn("Paste the access key", entry["what_to_paste"])
        self.assertEqual(entry["where_kept"], str(self.vault / "keys" / f"{self.source}.key"))
        self.assertFalse(entry["key_stored"])
        self.store()
        after = registry.key_setup_steps(self.db, self.vault)
        self.assertTrue(after["sources"][0]["key_stored"])
        self.assertNotIn(self.secret, repr(after))

    def test_sr_2_02_rejects_a_key_file_that_is_readable_by_others(self):
        self.register()
        self.store()
        (self.vault / "keys" / f"{self.source}.key").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "0600"):
            registry.key_setup_steps(self.db, self.vault)

    def test_sr_2_03_device_status_and_gate_keep_the_other_rules(self):
        self.register(limit_per_day=1)
        self.assertEqual(registry.source_status(self.db, self.source, _TODAY)["status"], "NEEDS_KEY")
        self.assertEqual(registry.device_source_status(self.db, self.vault, self.source, _TODAY)["status"], "NEEDS_KEY")
        self.assertEqual(self.device_gate()["status"], "NEEDS_KEY")
        self.store()
        self.assertEqual(registry.source_status(self.db, self.source, _TODAY)["status"], "NEEDS_KEY")
        legacy = registry.gate_source_request(self.db, self.source, "look_up", True, _TODAY, self.clock, self.sleep)
        self.assertEqual(legacy["status"], "NEEDS_KEY")
        self.assertEqual(registry.device_source_status(self.db, self.vault, self.source, _TODAY)["status"], "READY")
        self.assertEqual(self.device_gate(purpose="store_copy")["status"], "PURPOSE_NOT_ALLOWED")
        self.assertEqual(self.device_gate(approved=False)["status"], "NEEDS_APPROVAL")
        self.assertEqual(self.device_gate(bulk=True)["status"], "BULK_NOT_ALLOWED")
        self.assertEqual(self.device_gate()["status"], "ALLOWED")
        self.assertEqual(self.device_gate()["status"], "DAILY_CAP_REACHED")
        self.register(verified=False)
        self.assertEqual(registry.device_source_status(self.db, self.vault, self.source, _TODAY)["status"], "NOT_VERIFIED")
        self.assertEqual(self.device_gate()["status"], "NOT_VERIFIED")
        other_vault = self.folder / "another-device"
        self.register()
        self.assertEqual(registry.device_source_status(self.db, other_vault, self.source, _TODAY)["status"], "NEEDS_KEY")

    def test_sr_2_03_probes_once_and_records_each_of_the_four_results(self):
        base, local, received = self.serve()
        self.register(base_url=base)
        self.assertEqual(self.check(local + "/200")["status"], "KEY_REJECTED")
        self.assertEqual(received, [])
        self.store()
        cases = {200: "KEY_OK", 401: "KEY_REJECTED", 403: "KEY_REJECTED", 429: "LIMIT_REACHED",
                 302: "UNREACHABLE", 500: "UNREACHABLE"}
        for status, expected in cases.items():
            with self.subTest(status=status):
                result = self.check(f"{local}/{status}")
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["encrypted"])
                self.assertNotIn(self.secret, repr(result))
        self.assertEqual(received, [(f"/{status}", f"Bearer {self.secret}") for status in cases])
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("SELECT purpose, result FROM source_request_log ORDER BY rowid").fetchall()
        self.assertEqual(rows, [("look_up", "NEEDS_KEY")] + [("look_up", "ALLOWED")] * len(cases))

    def test_sr_2_03_blocks_wrong_origin_unsafe_url_and_exhausted_gate_before_network(self):
        base, local, received = self.serve()
        self.register(base_url=base)
        self.store()
        for url in ("https://different.example.invalid/200", f"{local}/200?test={self.secret}",
                    local.replace("127.0.0.1", "user@127.0.0.1") + "/200", local + "/200#unused", False):
            with self.subTest(url=url):
                self.assertEqual(self.check(url)["status"], "UNREACHABLE")
        self.register(base_url=base, limit_per_day=0)
        self.assertEqual(self.check(local + "/200")["status"], "LIMIT_REACHED")
        self.assertEqual(received, [])

    def test_sr_2_04_masks_all_module_outputs_and_stored_log_rows(self):
        self.register(name=f"Synthetic index {self.secret}")
        self.register(source_id=self.secret, needs_key=False, key_signup_url=None)
        seed = self.folder / "seed.json"
        seed.write_text("[]", encoding="utf-8")
        other = "synthetic-other-example-5575"
        outputs = [self.store(), registry.store_source_key(self.vault, "another-source", other)]
        mask = registry.mask_secrets(f"{self.secret}/{other}/{self.secret}", self.vault)
        self.assertEqual(mask, "****8862/****5575/****8862")
        exported = registry.export_source_registry(self.db)
        report = registry.key_report(self.db, self.vault)
        self.assertIn("****8862", exported)
        self.assertIn("****8862", repr(report))
        outputs.extend([
            mask, self.register(source_id="safe-name"), registry.load_seed_sources(self.db, seed, "Example Writer"),
            registry.source_status(self.db, self.source, _TODAY), exported,
            registry.key_setup_steps(self.db, self.vault), report,
            registry.device_source_status(self.db, self.vault, self.source, _TODAY), self.device_gate(), self.check(False),
            registry.gate_source_request(self.db, self.secret, "look_up", True, _TODAY, self.clock, self.sleep),
            registry.remove_source_key(self.vault, "another-source"),
        ])
        with closing(sqlite3.connect(self.db)) as conn:
            log = conn.execute("SELECT * FROM source_request_log ORDER BY rowid").fetchall()
        self.assertEqual(log[-1][1], "****8862")
        for output in [*outputs, log]:
            self.assertNotIn(self.secret, repr(output))
            self.assertNotIn(other, repr(output))

    def test_sr_2_04_rejections_keep_stored_keys_out_of_errors_and_registry_writes(self):
        registry.export_source_registry(self.db)
        self.store()
        self.assertEqual(registry.export_source_registry(self.db), "")
        seed = self.folder / "invalid.json"
        seed.write_text(json.dumps([{"source_id": self.secret}]), encoding="utf-8")
        calls = (
            lambda: self.register(name=self.secret),
            lambda: registry.load_seed_sources(self.db, seed, self.secret),
            lambda: registry.source_status(self.db, [self.secret], _TODAY),
            lambda: registry.device_source_status(self.db, self.vault, self.source, self.secret),
            lambda: registry.export_source_registry(self.folder),
            lambda: registry.key_report(self.folder, self.vault),
            lambda: registry.key_setup_steps(self.folder, self.vault),
            lambda: registry.store_source_key(self.vault, self.secret + "/", self.secret),
            lambda: registry.remove_source_key(self.vault, self.secret + "/"),
            lambda: registry.mask_secrets([self.secret], self.vault),
        )
        for call in calls:
            with self.assertRaises(ValueError) as raised:
                call()
            self.assertNotIn(self.secret, str(raised.exception))
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_registry").fetchone()[0], 0)
        with patch.object(registry, "_open_registry", side_effect=OSError(f"Synthetic error {self.secret}")):
            for call in (lambda: registry.export_source_registry(self.db),
                         lambda: registry.key_report(self.db, self.vault), self.device_gate):
                with self.assertRaisesRegex(OSError, r"Synthetic error \*\*\*\*8862") as raised:
                    call()
                self.assertNotIn(self.secret, str(raised.exception))

    def test_sr_2_04_short_keys_are_fully_hidden(self):
        while "z9" in str(self.vault):
            self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
            self.vault = self.folder / "device"
            self.db = self.folder / "sources.db"
        registry.export_source_registry(self.db)
        self.assertEqual(self.store("z9")['masked_key'], "****")
        self.assertEqual(registry.mask_secrets("Before z9 after", self.vault), "Before **** after")

    def test_sr_2_05_report_keeps_check_history_and_remove_only_removes_selected_key(self):
        base, local, _ = self.serve()
        self.register(base_url=base)
        first = registry.key_report(self.db, self.vault)["sources"][0]
        self.assertFalse(first["key_stored"])
        self.assertIsNone(first["last_checked_at"])
        self.store()
        registry.store_source_key(self.vault, "synthetic-other", "synthetic-other-example")
        checked = self.check(local + "/200")
        report = registry.key_report(self.db, self.vault)
        first = report["sources"][0]
        self.assertTrue(first["key_stored"])
        self.assertEqual(first["last_result"], "KEY_OK")
        self.assertEqual(first["last_checked_at"], checked["checked_at"])
        self.assertEqual(registry.remove_source_key(self.vault, self.source)["status"], "KEY_REMOVED")
        after = registry.key_report(self.db, self.vault)["sources"]
        self.assertFalse(after[0]["key_stored"])
        self.assertEqual(after[0]["last_result"], "KEY_OK")
        self.assertTrue(after[1]["key_stored"])
        self.assertEqual(registry.remove_source_key(self.vault, self.source)["status"], "KEY_NOT_FOUND")
        self.store("synthetic-replacement-4289")
        self.assertIsNone(registry.key_report(self.db, self.vault)["sources"][0]["last_result"])

    def test_sr_2_05_rejects_traversal_and_never_follows_key_symlinks(self):
        registry.export_source_registry(self.db)
        self.store()
        outside = self.folder / "outside.key"
        outside.write_text("synthetic-protected-file", encoding="utf-8")
        (self.vault / "keys" / "symlink.key").symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "source_id"):
            registry.remove_source_key(self.vault, "../../outside")
        with self.assertRaisesRegex(ValueError, "private file"):
            registry.remove_source_key(self.vault, "symlink")
        with self.assertRaisesRegex(ValueError, "private file"):
            registry.key_report(self.db, self.vault)
        self.assertEqual(outside.read_text(encoding="utf-8"), "synthetic-protected-file")

    def test_sr_2_04_export_reloads_all_recorded_vaults_in_a_fresh_process(self):
        import subprocess
        import sys

        second_key = "synthetic-second-vault-5376"
        self.register(name=f"Synthetic index {self.secret} and {second_key}")
        self.store()
        second_vault = self.folder / "second-device"
        registry.store_source_key(second_vault, "second-index", second_key)

        run = subprocess.run(
            [sys.executable, "-B", "-c",
             "import sys; from uclrcde_source_registry import export_source_registry; "
             "print(export_source_registry(sys.argv[1]))", str(self.db)],
            cwd=Path(registry.__file__).parent, capture_output=True, text=True, timeout=5, check=True,
        )
        self.assertIn("Synthetic index ****8862 and ****5376", run.stdout)
        self.assertNotIn(self.secret, run.stdout)
        self.assertNotIn(second_key, run.stdout)
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("SELECT vault_path FROM source_key_vaults ORDER BY vault_path").fetchall()
        self.assertEqual(rows, [(str(self.vault.resolve()),), (str(second_vault.resolve()),)])

    def test_sr_2_04_masks_results_and_new_audit_rows_from_saved_vaults(self):
        self.register(source_id=self.secret, needs_key=False, key_signup_url=None)
        self.store()
        with patch.object(registry, "_VAULTS", set()):
            result = registry.gate_source_request(
                self.db, self.secret, "look_up", True, _TODAY, self.clock, self.sleep,
            )
            self.assertEqual(result["would_send"]["source_id"], "****8862")
            self.assertEqual(registry.key_report(self.db, self.vault)["sources"][0]["source_id"], self.source)
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute("SELECT source_id, purpose, result FROM source_request_log").fetchall()
        self.assertEqual(rows, [("****8862", "look_up", "ALLOWED")])

    def test_sr_2_04_requires_explicit_registry_for_ambiguous_storage(self):
        self.register()
        other_db = self.folder / "other.db"
        registry.export_source_registry(other_db)
        with self.assertRaisesRegex(ValueError, "Pass db_path"):
            self.store()
        registry.store_source_key(self.vault, self.source, self.secret, db_path=other_db)
        with closing(sqlite3.connect(other_db)) as conn:
            paths = conn.execute("SELECT vault_path FROM source_key_vaults").fetchall()
        self.assertEqual(paths, [(str(self.vault.resolve()),)])

    def test_sr_2_04_refuses_export_when_a_recorded_key_cannot_be_read_safely(self):
        self.register(name=f"Synthetic index {self.secret}")
        self.store()
        (self.vault / "keys" / f"{self.source}.key").chmod(0o644)
        with patch.object(registry, "_VAULTS", set()), self.assertRaisesRegex(ValueError, "saved vault") as raised:
            registry.export_source_registry(self.db)
        self.assertNotIn(self.secret, str(raised.exception))

    def test_sr_2_04_first_store_requires_a_registry_before_writing_a_key(self):
        with patch.object(registry, "_OPENED_REGISTRIES", set()):
            with self.assertRaisesRegex(ValueError, "Pass db_path.*no source registry"):
                self.store()
            self.assertFalse(self.vault.exists())
            result = registry.store_source_key(self.vault, self.source, self.secret, db_path=self.db)
        self.assertEqual(result["status"], "KEY_STORED")
        with closing(sqlite3.connect(self.db)) as conn:
            paths = conn.execute("SELECT vault_path FROM source_key_vaults").fetchall()
        self.assertEqual(paths, [(str(self.vault.resolve()),)])

    def test_sr_2_04_retires_a_missing_vault_only_after_explicit_confirmation(self):
        self.register()
        self.store()
        with self.assertRaisesRegex(ValueError, "still readable"):
            registry.forget_source_vault(self.db, self.vault, True)
        offline = self.vault.rename(self.folder / "offline")
        with self.assertRaisesRegex(ValueError, "recorded"):
            registry.forget_source_vault(self.db, self.folder / "unknown", True)
        for confirmation in (False, 1, "yes"):
            with self.assertRaisesRegex(ValueError, "Confirm"):
                registry.forget_source_vault(self.db, self.vault, confirmation)
            with self.assertRaisesRegex(ValueError, "saved vault"):
                registry.export_source_registry(self.db)
        result = registry.forget_source_vault(self.db, self.vault, True)
        self.assertEqual(result["status"], "VAULT_RETIRED")
        self.assertRegex(result["reason"], r"Replace .* key .* provider")
        self.assertIn("Synthetic Search", registry.export_source_registry(self.db))
        with self.assertRaisesRegex(ValueError, "already retired"):
            registry.forget_source_vault(self.db, self.vault, True)
        with closing(sqlite3.connect(self.db)) as conn:
            original = conn.execute("SELECT vault_path FROM source_key_vaults").fetchone()
            retired = conn.execute("SELECT vault_path, retired_at FROM source_key_vault_retirements").fetchone()
        self.assertEqual(original, (str(self.vault.resolve()),))
        self.assertEqual(retired, (str(self.vault.resolve()), result["retired_at"]))
        self.assertEqual(datetime.fromisoformat(retired[1]).utcoffset(), timedelta(0))
        offline.rename(self.vault)
        with self.assertRaisesRegex(ValueError, "retired.*new vault"):
            self.store("synthetic-replacement-9301")

    def test_sr_2_04_retiring_an_unreadable_vault_still_masks_other_vaults(self):
        second_key = "synthetic-other-vault-5169"
        self.register(name=f"Synthetic Search {second_key}")
        self.store()
        registry.store_source_key(self.folder / "second-device", "other-source", second_key)
        key_file = self.vault / "keys" / f"{self.source}.key"
        key_file.chmod(0o644)
        with patch.object(registry, "_VAULTS", set()):
            with self.assertRaisesRegex(ValueError, "saved vault"):
                self.device_gate()
            result = registry.forget_source_vault(self.db, self.vault, True)
            self.assertEqual(result["status"], "VAULT_RETIRED")
            report = registry.export_source_registry(self.db)
        self.assertIn("Synthetic Search ****5169", report)
        self.assertNotIn(second_key, report)
        self.assertTrue(key_file.exists())


from urllib.parse import parse_qs, urlencode, urlsplit

import uclrcde_answer_gate as answer_gate
import uclrcde_core as core
import uclrcde_sources as sources


class UclrcdeBatchSR3Tests(unittest.TestCase):
    matter = "MATTER-SYNTH-SR3"
    search_path = "/civix/search/complete/fullsearch"
    document_path = "/civix/document/id/complete/synthetic-index/synthetic-doc-0/xml"
    case_path = "/v1/caseBrowse/en/example-db/synthetic-case/"
    key_path = "/v1/caseBrowse/en/"

    @classmethod
    def setUpClass(cls):
        print("Canary check: A = L -> bridge")

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.folder / "synthetic.db"
        self.vault = self.folder / "device"
        self.key = "synthetic-device-example+&%9851"
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp()
        self.enterContext(patch.object(registry, "_VAULTS", set()))
        self.enterContext(patch.object(registry, "_OPENED_REGISTRIES", set()))
        self.enterContext(patch.object(registry, "_RATE_STATE", {}))
        self.responses = {}
        self.requests = []
        self.base_url = self.serve()
        self.corrections = _SEED.with_name("uclrcde_sources_seed_corrections_2026-11-29.json")
        registry.load_seed_sources(self.db, _SEED, "Example Writer")
        self.versions = registry.load_seed_sources(self.db, self.corrections, "Example Writer")
        core.init_uclrcde_db_and_register_matter(
            self.db, self.matter, "Synthetic Orchard Matter", "BC", "Supreme Court", "APPLICANT"
        )

    def serve(self):
        responses, requests = self.responses, self.requests

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                parts = urlsplit(self.path)
                requests.append((parts.path, parse_qs(parts.query), self.headers.get("Authorization")))
                status, body, headers = responses.get(parts.path, (404, b"", {}))
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def rows(self, sql):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql).fetchall()

    def register(self, source_id, **changes):
        entry = next(entry for entry in registry._registry_entries(self.db) if entry["source_id"] == source_id)
        return registry.register_source(self.db, {**entry, **changes}, "Example Writer")

    def register_adapter(self, source_id, **changes):
        return self.register(source_id, base_url=self.base_url.replace("http:", "https:"), **changes)

    def store_key(self):
        registry.store_source_key(self.vault, "canlii", self.key, db_path=self.db)

    def lookup_bc(self, query="synthetic orchard & lanterns", approved=True, base_url=None, **options):
        return registry.bc_laws_lookup(self.db, self.matter, query, approved, base_url or self.base_url,
                                       self.clock, self.sleep, **options)

    def lookup_case(self, reference=("example-db", "synthetic-case"), approved=True, base_url=None):
        return registry.canlii_metadata_lookup(self.db, self.vault, reference, approved, base_url or self.base_url,
                                               self.clock, self.sleep)

    def check_key(self, base_url=None):
        return registry.check_canlii_key(self.db, self.vault, base_url or self.base_url, self.clock, self.sleep)

    def make_bc_document(self):
        self.responses[self.document_path] = (200, b"""
          <act:act xmlns:act="http://www.gov.bc.ca/2013/legislation/act"
                   xmlns:bcl="http://www.gov.bc.ca/2013/bclegislation">
            <act:title>Synthetic Orchard Charter</act:title>
            <act:content><bcl:section><bcl:num>1</bcl:num>
              <bcl:text>Store a <bcl:term>lantern</bcl:term> beside the synthetic orchard.</bcl:text>
            </bcl:section></act:content>
          </act:act>""", {})

    def make_case_metadata(self, **changes):
        metadata = {"databaseId": "example-db", "caseId": "synthetic-case", "title": "Jane Roe v John Doe",
                    "decisionDate": "2026-10-05", "citation": "SYNTHETIC-CITATION-9851",
                    "url": "http://canlii.ca/t/synthetic-case", "fullText": "Synthetic text that must stay out."}
        self.responses[self.case_path] = (200, json.dumps({**metadata, **changes}).encode("utf-8"), {})

    def test_sr_3_01_search_caps_hits_and_fetch_locks_one_selected_document(self):
        self.register_adapter("bc-laws")
        hits = "".join(
            f"<doc><CIVIX_DOCUMENT_TITLE>Synthetic Act {n}</CIVIX_DOCUMENT_TITLE>"
            f"<CIVIX_DOCUMENT_ID>synthetic-doc-{n}</CIVIX_DOCUMENT_ID>"
            "<CIVIX_INDEX_ID>synthetic-index</CIVIX_INDEX_ID></doc>" for n in range(12)
        )
        self.responses[self.search_path] = (200, f"<results>{hits}</results>".encode("utf-8"), {})
        self.make_bc_document()

        search = self.lookup_bc()
        self.assertEqual(search["status"], "OK")
        self.assertEqual(len(search["hits"]), 10)
        first = search["hits"][0]
        self.assertEqual(first, {"title": "Synthetic Act 0", "CIVIX_DOCUMENT_ID": "synthetic-doc-0",
                                 "CIVIX_INDEX_ID": "synthetic-index"})
        self.assertEqual(self.rows("SELECT doc_id FROM source_documents"), [])
        self.assertEqual(self.requests, [(self.search_path, {"q": ["synthetic orchard & lanterns"], "s": ["0"],
                                                              "e": ["10"], "nFrag": ["1"], "lFrag": ["100"]}, None)])

        document = (first["CIVIX_INDEX_ID"], first["CIVIX_DOCUMENT_ID"])
        copied = self.lookup_bc(None, document=document)
        self.assertEqual(copied["status"], "LOCKED")
        doc_id = copied["document"]["doc_id"]
        self.assertEqual(copied["document"]["required_notice"], BC_KPL_STATEMENT)
        self.assertEqual(self.requests[-1], (self.document_path, {}, None))
        self.assertEqual(self.rows("SELECT doc_id, case_id, raw_text FROM source_documents"), [
            (doc_id, self.matter, "Synthetic Orchard Charter\n1\nStore a lantern beside the synthetic orchard.")
        ])
        self.assertEqual(self.rows("SELECT * FROM bc_laws_provenance"), [
            (doc_id, *document, "Synthetic Orchard Charter", self.base_url.replace("http:", "https:") + self.document_path,
             BC_KPL_STATEMENT, "2026-11-29T00:00:00+00:00")
        ])
        self.assertTrue(self.lookup_bc(None, document=document)["document"]["already_locked"])
        self.assertEqual(self.rows("SELECT count(*) FROM bc_laws_provenance"), [(1,)])
        self.assertEqual(self.rows("SELECT purpose, result FROM source_request_log ORDER BY rowid"),
                         [("look_up", "ALLOWED"), ("store_copy", "ALLOWED"), ("store_copy", "ALLOWED")])

    def test_sr_3_01_refuses_unsafe_input_and_unapproved_or_disallowed_requests(self):
        self.register_adapter("bc-laws", allowed_uses=["look_up"])
        self.assertEqual(self.lookup_bc(approved=False)["status"], "NEEDS_APPROVAL")
        self.assertEqual(self.lookup_bc(document=("synthetic-index", "synthetic-doc-0"))["status"], "PURPOSE_NOT_ALLOWED")
        for query in (None, " ", "person@example.com"):
            with self.subTest(query=query):
                self.assertEqual(self.lookup_bc(query)["status"], "REFUSED")
        self.assertEqual(self.lookup_bc(document=("..", "synthetic-doc-0"))["status"], "REFUSED")
        self.assertEqual(self.lookup_bc(base_url=self.base_url + "?q=synthetic")["status"], "REFUSED")
        self.assertEqual(self.requests, [])

    def test_sr_3_01_refuses_invalid_xml_and_document_type_declarations(self):
        self.register_adapter("bc-laws")
        self.responses[self.search_path] = (200, b"<results><doc></doc></results>", {})
        self.assertEqual(self.lookup_bc()["status"], "FORMAT_ERROR")
        xml = '<!DOCTYPE document [<!ENTITY sample "Synthetic entity">]><document><title>&sample;</title></document>'
        self.responses[self.document_path] = (200, xml.encode("utf-16"), {})
        self.assertEqual(self.lookup_bc(document=("synthetic-index", "synthetic-doc-0"))["status"], "FORMAT_ERROR")
        self.assertEqual(self.rows("SELECT doc_id FROM source_documents"), [])

    def test_sr_3_02_stores_one_cases_metadata_and_refuses_the_second_request_inside_the_window(self):
        self.register_adapter("canlii", verified=True, limit_per_second=1)
        self.store_key()
        self.make_case_metadata()
        looked_up = self.lookup_case(base_url=self.base_url + "/v1/")
        self.assertEqual(looked_up["status"], "OK")
        self.assertEqual(looked_up["metadata"], {"title": "Jane Roe v John Doe", "date": "2026-10-05",
                                                 "citation": "SYNTHETIC-CITATION-9851",
                                                 "url": "https://canlii.ca/t/synthetic-case"})
        self.assertEqual(self.lookup_case()["status"], "RATE_LIMIT_REACHED")
        self.assertEqual(self.now, datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp())
        self.assertEqual(self.requests, [(self.case_path, {"api_key": [self.key]}, None)])
        stored = self.rows("SELECT * FROM canlii_case_metadata")
        self.assertEqual(stored, [("example-db", "synthetic-case", "Jane Roe v John Doe", "2026-10-05",
                                   "SYNTHETIC-CITATION-9851", "https://canlii.ca/t/synthetic-case",
                                   "2026-11-29T00:00:00+00:00")])
        self.assertEqual(self.rows("SELECT doc_id FROM source_documents"), [])
        audit = self.rows("SELECT result, reason FROM source_request_log ORDER BY rowid")
        self.assertEqual([result for result, _ in audit], ["ALLOWED", "RATE_LIMIT_REACHED"])
        self.assertTrue(all(self.case_path in reason and "?" not in reason for _, reason in audit))
        self.assertNotIn(self.key, repr((looked_up, stored, audit)))
        self.now += 1
        self.assertEqual(self.lookup_case()["status"], "OK")
        self.assertEqual(self.rows("SELECT count(*) FROM canlii_case_metadata"), [(1,)])

    def test_sr_3_02_checks_the_key_with_one_gated_database_list_request_per_attempt(self):
        self.register_adapter("canlii", verified=True)
        self.assertEqual(self.check_key()["status"], "KEY_REJECTED")
        self.assertEqual(self.requests, [])
        self.store_key()
        for http_status, expected in ((200, "KEY_OK"), (401, "KEY_REJECTED"), (429, "LIMIT_REACHED"),
                                      (302, "UNREACHABLE")):
            with self.subTest(http_status=http_status):
                self.responses[self.key_path] = (http_status, b"{}", {"Location": self.case_path})
                checked = self.check_key()
                self.assertEqual(checked["status"], expected)
                self.assertFalse(checked["encrypted"])
                report = registry.key_report(self.db, self.vault)["sources"][0]
                self.assertEqual(report["last_result"], expected)
                self.assertEqual(report["last_checked_at"], checked["checked_at"])
                self.now += 1
        self.assertEqual(self.requests, [(self.key_path, {"api_key": [self.key]}, None)] * 4)
        log = self.rows("SELECT reason FROM source_request_log")
        self.assertTrue(all(self.key_path in reason for (reason,) in log))
        self.assertNotIn(self.key, repr(log))
        self.assertNotIn("api_key", repr(log))

    def test_sr_3_02_refuses_unverified_and_unapproved_calls_and_unsafe_endpoints(self):
        self.register_adapter("canlii")
        self.store_key()
        self.assertEqual(self.lookup_case()["status"], "NOT_VERIFIED")
        self.register_adapter("canlii", verified=True, limit_per_second=1)
        self.assertEqual(self.lookup_case(approved=False)["status"], "NEEDS_APPROVAL")
        self.assertEqual(self.lookup_case(("example-db", "../synthetic-case"))["status"], "REFUSED")
        for base_url in (self.base_url + "/other", self.base_url + "?api_key=" + self.key,
                         self.base_url.replace("127.0.0.1", "localhost"), "https://example.invalid/"):
            with self.subTest(base_url=base_url):
                result = self.lookup_case(base_url=base_url)
                self.assertEqual(result["status"], "REFUSED")
                self.assertNotIn(self.key, repr(result))
        self.assertEqual(self.requests, [])
        self.make_case_metadata()
        self.assertEqual(self.lookup_case()["status"], "OK")

    def test_sr_3_02_blocks_reflected_keys_and_wrong_case_metadata(self):
        self.register_adapter("canlii", verified=True)
        self.store_key()
        keyed_url = "https://api.canlii.org" + self.case_path + "?" + urlencode({"api_key": self.key})
        for changes in ({"title": keyed_url}, {"url": keyed_url}, {"caseId": "different-synthetic-case"},
                        {"decisionDate": "2026-02-30"}):
            with self.subTest(changes=changes):
                self.make_case_metadata(**changes)
                result = self.lookup_case()
                self.assertEqual(result["status"], "FORMAT_ERROR")
                self.assertNotIn(keyed_url, repr(result))
                self.assertNotIn(self.key, repr(result))
                self.now += 1
        self.assertEqual(self.rows("SELECT name FROM sqlite_schema WHERE name = 'canlii_case_metadata'"), [])
        audit = self.rows("SELECT * FROM source_request_log")
        self.assertNotIn("api_key", repr(audit))
        self.assertNotIn(self.key, repr(audit))

    def test_sr_3_03_corrections_are_new_versions_and_court_links_keep_case_name_local(self):
        self.assertEqual(self.versions.pop("canlii"), 2)
        self.assertEqual(self.versions, dict.fromkeys(("bc-courts", "bc-provincial-court", "justice-laws",
                                                      "justice-laws-xml"), 2))
        report = registry.export_source_registry(self.db)
        for url in ("https://www.bccourts.ca/Privacy%20Statement.html", "https://provincialcourt.bc.ca/website-terms-use",
                    "https://github.com/justicecanada/laws-lois-xml/blob/main/LICENSE.md"):
            self.assertIn(url, report)
        blocks = {block.splitlines()[0]: block for block in report.split("\n\n")}
        self.assertIn("Access: data_feed", blocks["Justice Laws (justice-laws)"])
        self.assertIn("Verified: yes", blocks["Justice Canada Acts and Regulations XML (justice-laws-xml)"])

        name = "Jane Roe v John Doe & synthetic orchard"
        higher_court = registry.court_link_out("bc-courts", name)
        provincial_court = registry.court_link_out("bc-provincial-court", name, db_path=self.db)
        self.assertEqual(higher_court["search_url"], "https://www.bccourts.ca/search_judgments.aspx")
        self.assertEqual(higher_court["terms_url"], "https://www.bccourts.ca/Privacy%20Statement.html")
        self.assertEqual(provincial_court["search_url"], "https://provincialcourt.bc.ca/judgments-decisions")
        self.assertEqual(provincial_court["decisions_url"], "https://www.canlii.org/en/bc/bcpc/")
        for link in (higher_court, provincial_court):
            self.assertEqual((link["status"], link["case_name"]), ("LINK_OUT_ONLY", name))
            self.assertIn("Automated downloads", link["reason"])
            self.assertNotIn("?", link["search_url"])
        self.assertEqual(self.register("bc-courts", terms_url="https://www.bccourts.ca/synthetic-terms"), 3)
        latest = registry.court_link_out("bc-courts", name, db_path=self.db)
        self.assertEqual(latest["terms_url"], "https://www.bccourts.ca/synthetic-terms")
        self.assertEqual(self.requests, [])

    def test_sr_3_03_refuses_an_unknown_court_or_blank_case_name(self):
        self.assertEqual(registry.court_link_out("canlii", "Jane Roe")['status'], "REFUSED")
        self.assertEqual(registry.court_link_out("bc-courts", " \n")['status'], "REFUSED")
        self.assertEqual(self.requests, [])

    def test_sr_3_04_orders_ready_links_and_key_signup_by_need(self):
        self.register("a2aj", verified=True)
        self.register("canlii", verified=True)
        metadata = registry.best_available_route(self.db, self.vault, "case_metadata", _TODAY)["routes"]
        self.assertEqual([(route["source_id"], route["status"]) for route in metadata], [
            ("a2aj", "READY"), ("bc-courts", "LINK_OUT_ONLY"), ("bc-provincial-court", "LINK_OUT_ONLY"),
            ("canlii", "NEEDS_KEY"),
        ])
        self.assertIn("feedback", metadata[-1]["key_signup_url"])
        self.assertIn("save it on this device", metadata[-1]["signup_step"])
        self.store_key()
        with_key = registry.best_available_route(self.db, self.vault, "case_metadata", _TODAY)["routes"]
        self.assertEqual((with_key[0]["source_id"], with_key[0]["status"]), ("canlii", "READY"))
        for need in ("case_text", "court_judgment"):
            routes = registry.best_available_route(self.db, self.vault, need, _TODAY)["routes"]
            self.assertTrue(any(route["status"] == "LINK_OUT_ONLY" for route in routes))
            self.assertNotIn("canlii", [route["source_id"] for route in routes])
        statutes = registry.best_available_route(self.db, None, "statute", _TODAY)["routes"]
        self.assertEqual((statutes[0]["source_id"], statutes[0]["status"], statutes[0]["needs_key"]),
                         ("bc-laws", "READY", False))
        self.assertIn("justice-laws-xml", [route["source_id"] for route in statutes if route["status"] == "READY"])
        self.assertEqual(self.requests, [])

    def test_sr_3_04_refuses_bad_needs_and_keeps_manual_links_when_terms_are_stale(self):
        for need, today in (("bulk", _TODAY), ("statute", "2026-02-30")):
            self.assertEqual(registry.best_available_route(self.db, None, need, today)["status"], "REFUSED")
        stale = registry.best_available_route(self.db, None, "statute", "2027-11-29")["routes"]
        self.assertEqual([(route["source_id"], route["status"]) for route in stale],
                         [("bc-laws", "LINK_OUT_ONLY"), ("justice-laws", "LINK_OUT_ONLY")])
        self.assertEqual(self.requests, [])

    def test_sr_3_05_labels_real_answer_gate_output_from_each_provenance_table(self):
        self.register_adapter("bc-laws")
        self.make_bc_document()
        bc = self.lookup_bc(document=("synthetic-index", "synthetic-doc-0"))["document"]["doc_id"]
        a2aj, federal = "SYNTHETIC-A2AJ", "SYNTHETIC-JUSTICE"
        text = "Store a lantern beside the synthetic orchard."
        for doc_id in (a2aj, federal):
            core.ingest_and_lock_legal_source_document(self.db, self.matter, doc_id, doc_id, text, "MADE_UP")
        sources._ensure_tables(self.db)
        with closing(core.open_uclrcde_db(self.db)) as conn, conn:
            conn.execute(sources._OFFICIAL_LAW_PROVENANCE_SCHEMA)
            conn.execute("INSERT INTO source_provenance VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                a2aj, "SYNTHETIC-CITATION", "SYNTHETIC-DATASET", "https://example.invalid/source", "Synthetic terms",
                "{}", 0, "Synthetic unofficial copy notice.", "2026-11-26T00:00:00+00:00",
            ))
            conn.execute("INSERT INTO official_law_provenance VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                federal, "SYNTHETIC-CHAPTER", "Synthetic Act", "1", "2026-11-25", None,
                "https://example.invalid/federal", "https://example.invalid/federal.xml",
                sources.OPEN_GOVERNMENT_LICENCE_CANADA, "2026-11-27T00:00:00+00:00",
            ))
        search = answer_gate.run_search_request(self.db, self.matter,
                                                {"question": "Where is the lantern stored?", "phrases": ["lantern"]}, {})
        answer = answer_gate.label_answer(self.db, self.matter, search, {
            "text": text, "quotes": [{"doc_id": doc_id, "quote": text} for doc_id in (bc, a2aj, federal)], "made_by": "PERSON",
        })
        self.assertEqual(answer["label"], "VERIFIED")
        labeled = registry.label_answer_sources(answer, self.db)
        self.assertEqual(labeled["answer_text"], text)
        self.assertEqual(labeled["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertNotIn("source_labels", answer)
        labels = labeled["source_labels"]
        self.assertEqual([(label["doc_id"], label["source_name"], label["access"], label["verified"]) for label in labels], [
            (bc, "BC Laws", "api", True), (a2aj, "A2AJ", "api", False), (federal, "Justice Laws", "data_feed", False),
        ])
        self.assertEqual([label["fetched_at"] for label in labels],
                         [f"2026-11-{day}T00:00:00+00:00" for day in (29, 26, 27)])
        self.assertEqual(labels[0]["required_notice"], BC_KPL_STATEMENT)
        self.assertEqual(labels[1]["required_notice"], "Synthetic unofficial copy notice.")
        self.assertIn(sources.OPEN_GOVERNMENT_LICENCE_CANADA, labels[2]["required_notice"])

    def test_sr_3_05_refuses_a_missing_label_in_either_citation_field(self):
        doc_id = "SYNTHETIC-UNLABELED"
        text = "A lantern marks the synthetic orchard."
        core.ingest_and_lock_legal_source_document(self.db, self.matter, doc_id, "Synthetic Note", text, "MADE_UP")
        search = answer_gate.run_search_request(self.db, self.matter,
                                                {"question": "What marks the orchard?", "phrases": ["lantern"]}, {})
        answer = answer_gate.label_answer(self.db, self.matter, search)
        self.assertEqual(answer["label"], "VERIFIED")
        self.assertEqual(registry.label_answer_sources(None, self.db)["status"], "REFUSED")
        for field in ("source_doc_ids", "quotes"):
            refused = registry.label_answer_sources({**answer, field: []}, self.db)
            self.assertEqual((refused["status"], refused["label"]), ("REFUSED", "REFUSED"))
            self.assertIsNone(refused["answer_text"])
            self.assertIn(doc_id, refused["reason"])
            self.assertNotIn(text, repr(refused))
        self.assertEqual(self.requests, [])


    def test_sr_3_01_locked_acts_and_regulations_supply_licence_and_link_to_receipts(self):
        from uclrcde_filing import build_receipt
        from uclrcde_oracle import source_notice_for

        self.register_adapter("bc-laws")
        self.make_bc_document()
        regulation_path = self.document_path.replace("synthetic-doc-0", "synthetic-reg-0")
        self.responses[regulation_path] = (200, b"""
          <reg:regulation xmlns:reg="http://www.gov.bc.ca/2013/legislation/regulation">
            <reg:title>Synthetic Lantern Regulation</reg:title>
            <reg:content><text>The synthetic orchard has a lantern.</text></reg:content>
          </reg:regulation>""", {})
        for item_id, path, dataset in (("synthetic-doc-0", self.document_path, "LEGISLATION-BC"),
                                       ("synthetic-reg-0", regulation_path, "REGULATIONS-BC")):
            with self.subTest(dataset=dataset):
                selected = ("synthetic-index", item_id)
                result = self.lookup_bc(document=selected)
                self.assertEqual(result["status"], "LOCKED")
                doc_id = result["document"]["doc_id"]
                receipt = build_receipt(self.db, self.matter, "Synthetic filing text.", [doc_id], [],
                                        "Example Reviewer", _TODAY)
                self.assertIn(BC_KPL_STATEMENT, source_notice_for(self.db, doc_id))
                link = self.base_url.replace("http:", "https:") + path
                self.assertEqual(receipt["sources"][0]["link"], link)
                self.assertIn(BC_KPL_STATEMENT, receipt["sources"][0]["notice"])

                self.now += 1
                retry = self.lookup_bc(document=selected)
                self.assertTrue(retry["document"]["already_locked"])
                with closing(sqlite3.connect(self.db)) as conn:
                    rows = conn.execute(
                        "SELECT dataset, upstream_license, source_url, fetched_at FROM source_provenance WHERE doc_id = ?",
                        (doc_id,),
                    ).fetchall()
                self.assertEqual(rows, [(dataset, "King's Printer Licence – British Columbia", link,
                                         result["provenance"]["fetched_at"])])

    def test_sr_3_02_seeded_canlii_limit_refuses_the_second_request_inside_the_window(self):
        # Preserve the seeded limits while enabling the synthetic loopback provider.
        self.register_adapter("canlii", verified=True)
        self.store_key()
        self.make_case_metadata()
        self.assertEqual(self.lookup_case()["status"], "OK")
        self.assertEqual(self.lookup_case()["status"], "RATE_LIMIT_REACHED")
        self.assertEqual(self.requests, [(self.case_path, {"api_key": [self.key]}, None)])

        self.assertEqual(self.versions["canlii"], 2)
        (entry_json,) = self.rows("SELECT entry_json FROM source_registry WHERE source_id = 'canlii' AND version = 2")[0]
        entry = json.loads(entry_json)
        self.assertEqual((entry["limit_per_second"], entry["limit_per_day"]), (1, 200))
        self.assertIn("engine", entry["notes"])
        self.assertFalse(entry["verified"])


import hashlib
import http.client
import os
import shutil
import subprocess
import sys
import zipfile
from secrets import token_hex

import uclrcde_ui as legal_ui
import uclrcde_ui_folder_check as folder_check


class UclrcdeBatchSR4Tests(unittest.TestCase):
    program = Path(__file__).resolve().parents[1]
    serve_provider = UclrcdeBatchSR3Tests.serve

    @classmethod
    def setUpClass(cls):
        print("Canary check: C = F -> clean slate")

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.folder / "registry.db"
        self.vault = self.folder / "source-vault"
        self.value = "synthetic-sr4-" + token_hex(12)
        self.corrections = _SEED.with_name("uclrcde_sources_seed_corrections_2026-11-29.json")
        self.companion = self.corrections.with_name("uclrcde_sources_seed_corrections_2026-11-29b.json")
        self.enterContext(patch.object(registry, "_VAULTS", set()))
        self.enterContext(patch.object(registry, "_OPENED_REGISTRIES", set()))
        self.enterContext(patch.object(registry, "_RATE_STATE", {}))
        self.responses, self.requests = {}, []

    def seed(self, db=None):
        db = self.db if db is None else db
        registry.load_seed_sources(db, _SEED, "Example Writer")
        return registry.load_seed_sources(db, self.corrections, "Example Writer")

    def copy_program(self):
        repo = self.folder / "program"
        for area in ("code", "ui"):
            shutil.copytree(self.program / area, repo / area, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("README.md", "AGENTS.md"):
            shutil.copyfile(self.program / name, repo / name)
        return repo

    def serve_ui(self):
        config = {"db_path": self.db, "ui_dir": self.program / "ui", "vault_dir": self.vault}
        ready = threading.Event()
        thread = threading.Thread(target=legal_ui.run_legal_server, args=(config, "127.0.0.1", 0, ready), daemon=True)
        thread.start()
        self.assertTrue(ready.wait(5))
        self.addCleanup(thread.join, 5)
        self.addCleanup(ready.server.shutdown)
        return ready.server_port

    def request(self, port, path, body=None, **headers):
        method = "GET" if body is None else "POST"
        if body is not None:
            headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}", **headers}
            body = json.dumps(body)
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
            conn.request(method, path, body, headers)
            with closing(conn.getresponse()) as result:
                data = result.read()
                if result.getheader("Content-Type", "").startswith("application/json"):
                    data = json.loads(data)
                return result.status, dict(result.getheaders()), data

    def test_sr_4_01_detects_stored_keys_key_like_strings_and_private_files(self):
        self.seed()
        registry.store_source_key(self.vault, "canlii", self.value, db_path=self.db)
        sample = self.folder / "scan"
        sample.mkdir()
        hex_value = "1abc" * 8
        base64_value = "YWJjMTIz" * 4 + "ZA=="
        (sample / "notes.txt").write_text("Synthetic notes\n" + self.value + "\nsecret: " + hex_value
                                         + "\napi_token = " + base64_value, encoding="utf-8")
        (sample / "unicode.txt").write_text("Synthetic\n" + self.value, encoding="utf-16")
        (sample / "readable.key").write_text(self.value, encoding="utf-8")
        (sample / "history.check.json").write_text("{}", encoding="utf-8")
        (sample / "case.sqlite3-wal").touch()
        with closing(sqlite3.connect(sample / "another.txt")) as conn, conn:
            conn.execute("CREATE TABLE synthetic_sample (value TEXT)")
        hits = registry.scan_for_secrets(sample, self.vault)
        expected = {("notes.txt", 2, "stored_key"), ("notes.txt", 3, "key_like"), ("notes.txt", 4, "key_like"),
                    ("readable.key", 1, "key_file"), ("case.sqlite3-wal", 1, "database_file"),
                    ("another.txt", 1, "database_file"), ("unicode.txt", 2, "stored_key"),
                    ("history.check.json", 1, "key_check_file")}
        self.assertLessEqual(expected, {(hit["file"], hit["line"], hit["kind"]) for hit in hits})
        for value in (self.value, hex_value, base64_value):
            self.assertNotIn(value, repr(hits))
        self.assertIn("****" + self.value[-4:], repr(hits))

    def test_sr_4_01_rejects_bad_roots_and_reports_symbolic_links(self):
        with self.assertRaisesRegex(ValueError, "root_dir"):
            registry.scan_for_secrets(self.folder / "missing", None)
        sample = self.folder / "scan"
        sample.mkdir()
        target = self.folder / "outside.txt"
        target.write_text("secret = " + "AB12" * 12, encoding="utf-8")
        (sample / "link.txt").symlink_to(target)
        self.assertEqual(registry.scan_for_secrets(sample, None), [
            {"file": "link.txt", "line": 1, "kind": "symbolic_link", "masked": "[symbolic link]"},
        ])

    def test_sr_4_02_creates_a_clean_archive_and_returns_its_digest_and_members(self):
        self.seed()
        target = self.folder / "clean.zip"
        result = registry.build_clean_copy(self.program, target)
        self.assertEqual(result["status"], "OK", result)
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), result["sha256"])
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), result["files"])
            for name in ("README.md", "AGENTS.md", "SETUP.md", _SEED.name, "ui/keys.html"):
                self.assertIn(name, archive.namelist())
            self.assertIn(b"Python 3.11", archive.read("SETUP.md"))

    def test_sr_4_02_refuses_to_write_when_the_staged_copy_contains_a_stored_key(self):
        program = self.copy_program()
        self.seed()
        registry.store_source_key(self.vault, "canlii", self.value, db_path=self.db)
        (program / "README.md").write_text("Synthetic notes\n" + self.value, encoding="utf-8")
        target = self.folder / "clean.zip"
        result = registry.build_clean_copy(program, target)
        self.assertEqual(result["status"], "REFUSED")
        self.assertEqual([(hit["file"], hit["line"], hit["kind"]) for hit in result["hits"]],
                         [("README.md", 2, "stored_key")])
        self.assertFalse(target.exists())
        self.assertNotIn(self.value, repr(result))
        target.write_bytes(b"existing synthetic file")
        self.assertEqual(registry.build_clean_copy(program, target)["status"], "REFUSED")
        self.assertEqual(target.read_bytes(), b"existing synthetic file")

    def test_sr_4_03_first_run_reports_routes_for_every_need_and_shows_masked_saved_keys(self):
        state = registry.first_run_state(self.db, self.vault, _TODAY)
        self.assertTrue(state["first_run"])
        self.assertEqual(set(state["keyless_routes"]), {"statute", "case_metadata", "case_text", "court_judgment"})
        for need, routes in state["keyless_routes"].items():
            choices = registry.best_available_route(self.db, None, need, _TODAY)["routes"]
            self.assertEqual(routes, [choice for choice in choices if choice["status"] in {"READY", "LINK_OUT_ONLY"}])
            self.assertTrue(routes)
        canlii, = state["free_keys"]
        self.assertEqual(canlii["source_id"], "canlii")
        self.assertIn("feedback", canlii["key_signup_url"])
        self.assertIn("source that needs no key", state["next_step"])
        self.assertEqual(state["notice"], core.LEGAL_INFORMATION_NOTICE)
        registry.store_source_key(self.vault, "canlii", self.value, db_path=self.db)
        saved = registry.first_run_state(self.db, self.vault, _TODAY)
        self.assertFalse(saved["first_run"])
        source = next(item for item in saved["sources"] if item["source_id"] == "canlii")
        self.assertEqual(source["masked_key"], "****" + self.value[-4:])
        self.assertNotIn(self.value, repr(saved))

    def test_sr_4_03_rejects_invalid_setup_inputs(self):
        with self.assertRaisesRegex(ValueError, "today"):
            registry.first_run_state(self.db, self.vault, "2026-02-30")
        with self.assertRaisesRegex(ValueError, "outside the repository"):
            registry.first_run_state(self.db, self.program / "vault", _TODAY)

    def test_sr_4_03_loads_standard_json_corrections_in_order(self):
        for path in (_SEED, self.corrections, self.companion):
            self.assertIsInstance(json.loads(path.read_text(encoding="utf-8")), list)
        expected = dict.fromkeys(("bc-courts", "bc-provincial-court", "justice-laws", "justice-laws-xml", "canlii"), 2)
        self.assertEqual(self.seed(), expected)
        self.assertEqual(registry.load_seed_sources(self.db, self.companion, "Example Writer"), {"canlii": 2})
        bundled = registry._bundled_source_entries(_SEED, self.corrections)
        self.assertEqual(bundled["canlii"]["limit_per_second"], 1)
        self.assertEqual(bundled["canlii"]["limit_per_day"], 200)
        self.assertFalse(bundled["canlii"]["verified"])
        court = registry.court_link_out("bc-courts", "Jane Roe v John Doe")
        self.assertEqual(court["terms_url"], bundled["bc-courts"]["terms_url"])

    def test_sr_4_04_local_screen_saves_and_checks_keys_with_the_registered_adapters(self):
        port = self.serve_ui()
        # The root address serves the legal workspace, first run included: a clean install
        # starts with just software and never opens on a key form (Owner, 17 Dec 2026). The
        # source screen keeps its own address and the workspace links to it.
        root_status, _root_headers, root_page = self.request(port, "/")
        self.assertEqual(root_status, 200)
        self.assertIn(b"UCLRCDE legal workspace", root_page)
        self.assertIn(b'href="/keys.html"', root_page)
        page_status, headers, page = self.request(port, "/keys.html")
        self.assertEqual(page_status, 200)
        self.assertIn(b"Your sources and free keys", page)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        status, _, state = self.request(port, "/api/legal/sources")
        self.assertEqual(status, 200)
        self.assertTrue(state["first_run"])
        self.assertIn("keys.html", legal_ui.check_legal_ui_files(str(self.program / "ui"))["files_checked"])
        self.assertEqual(folder_check.check_ui_folder_against_plan(str(self.program / "ui"),
                                                                 legal_ui.build_screen_handlers())["status"], "PASS")

        base = self.serve_provider().replace("http:", "https:")
        canlii = next(entry for entry in registry._registry_entries(self.db) if entry["source_id"] == "canlii")
        for provider in ("canlii", "synthetic-provider"):
            registry.register_source(self.db, {**canlii, "source_id": provider, "base_url": base,
                                               "verified": True, "terms_read_on": datetime.now(timezone.utc).date().isoformat()},
                                     "Example Writer")
        self.responses["/v1/caseBrowse/en/"] = (200, b"{}", {})
        self.responses["/"] = (200, b"{}", {})
        for provider in ("canlii", "synthetic-provider"):
            status, headers, saved = self.request(port, "/api/legal/keys", {
                "action": "store", "source_id": provider, "key_text": self.value,
            })
            self.assertEqual((status, saved["status"], headers["Cache-Control"]), (200, "KEY_STORED", "no-store"))
            self.assertEqual(saved["masked_key"], "****" + self.value[-4:])
            status, _, checked = self.request(port, "/api/legal/keys", {"action": "check", "source_id": provider})
            self.assertEqual((status, checked["status"]), (200, "KEY_OK"))
            self.assertNotIn(self.value, repr((saved, checked)))
        self.assertEqual(self.requests, [("/v1/caseBrowse/en/", {"api_key": [self.value]}, None),
                                         ("/", {}, "Bearer " + self.value)])
        self.assertIn(b"<h1>Legal workspace</h1>", self.request(port, "/")[2])

    def test_sr_4_04_limits_key_posts_and_requires_warning_and_confirmation_before_retiring(self):
        self.seed()
        entry = next(item for item in registry._registry_entries(self.db) if item["source_id"] == "canlii")
        registry.register_source(self.db, {**entry, "name": "Synthetic source " + self.value}, "Example Writer")
        port = self.serve_ui()
        store = {"action": "store", "source_id": "canlii", "key_text": self.value}
        self.assertEqual(self.request(port, "/api/legal/keys", store, Origin="https://example.invalid")[0], 403)
        self.assertEqual(self.request(port, "/api/legal/keys", store, Host=f"localhost:{port}")[0], 403)
        self.assertEqual(self.request(port, "/api/legal/keys?extra=1", store)[0], 400)
        self.assertFalse(self.vault.exists())
        self.assertEqual(self.request(port, "/api/legal/keys", store)[0], 200)
        key_file = self.vault / "keys" / "canlii.key"
        key_file.chmod(0o644)
        state = self.request(port, "/api/legal/sources")[2]
        self.assertEqual(state["status"], "VAULT_UNAVAILABLE")
        self.assertIn("may still show in exports", state["vault"]["retirement_warning"])
        self.assertIn("Replace that key with the provider", state["vault"]["retirement_warning"])
        self.assertEqual(self.request(port, "/api/legal/keys", {"action": "retire", "confirmed": False})[0], 400)
        retired = self.request(port, "/api/legal/keys", {"action": "retire", "confirmed": True})[2]
        self.assertEqual(retired["status"], "VAULT_RETIRED")
        replacement = retired["setup"]["vault"]
        self.assertEqual(replacement["state"], "NEW_FOLDER")
        self.assertNotEqual(replacement["folder"], str(self.vault))
        self.assertEqual(self.request(port, "/api/legal/sources")[2]["vault"], replacement)
        with patch.object(registry, "_VAULTS", set()), patch.object(registry, "_OPENED_REGISTRIES", set()):
            export = registry.export_source_registry(self.db)
        self.assertIn("Synthetic source ****" + self.value[-4:], export)
        self.assertNotIn(self.value, repr((retired, export)))
        self.assertTrue(key_file.is_file())

    def test_sr_4_05_extracted_clean_copy_loads_seeds_and_passes_standalone_tests(self):
        program = self.copy_program()
        private_case = program / "code" / "case-files" / "notes.py"
        private_case.parent.mkdir()
        case_note = ("# Private synthetic orchard note " + token_hex(12)).encode()
        private_case.write_bytes(case_note)
        case_db = program / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(case_db, "MATTER-SYNTH-SR4", "Synthetic notes", "BC", "Small Claims", "APPLICANT")
        self.seed(case_db)
        registry.store_source_key(self.vault, "canlii", self.value, db_path=case_db)
        for name in ("sample.key", "sample.check", "sample.check.json", "synthetic.db", "session.log"):
            (program / "code" / name).write_text("Synthetic private artifact", encoding="utf-8")

        archive_path = self.folder / "share.zip"
        result = registry.build_clean_copy(program, archive_path)
        self.assertEqual(result["status"], "OK", result)
        extracted = self.folder / "extracted"
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(extracted)
        self.assertIn("ui/keys.html", result["files"])
        for filename in result["files"]:
            self.assertFalse(filename.endswith((".key", ".check", ".check.json", ".db", ".log")), filename)
            segments = set(Path(filename).parts)
            self.assertFalse(segments & {"state", "source-vault", "case-files", "plan"}, filename)
            data = (extracted / filename).read_bytes()
            self.assertFalse(self.value.encode() in data, filename)
            self.assertFalse(case_note in data, filename)

        code = extracted / "code"
        copied_db = self.folder / "copied-registry.db"
        for name in (_SEED.name, self.corrections.name, self.companion.name):
            copied_seed = code / name
            self.assertIsInstance(json.loads(copied_seed.read_text(encoding="utf-8")), list)
            registry.load_seed_sources(copied_db, copied_seed, "Example Reader")
        self.assertEqual(registry.export_source_registry(copied_db), registry.export_source_registry(case_db))
        self.assertEqual(registry.scan_for_secrets(extracted, self.vault), [])

        # The extracted proof also builds and checks a ZIP. Only the nested test invocation stops there.
        if os.environ.get("UCLRCDE_SR4_PROOF_CHILD") != "1":
            test_files = sorted(code.glob("test_*.py"))
            self.assertEqual({path.name for path in test_files}, {path.name for path in (self.program / "code").glob("test_*.py")})

            def run(path):
                environment = dict(os.environ, UCLRCDE_SR4_PROOF_CHILD="1", PYTHONDONTWRITEBYTECODE="1",
                                   UCLRCDE_DATA_ROOT=str(self.folder / path.stem))
                done = subprocess.run([sys.executable, path.name], cwd=code, env=environment,
                                      capture_output=True, text=True, timeout=90)
                return path.name, done

            with ThreadPoolExecutor(max_workers=8) as pool:
                failures = {name: done.stdout + done.stderr for name, done in pool.map(run, test_files) if done.returncode}
            self.assertEqual(failures, {})

    def test_sr_4_05_refuses_a_copy_with_a_program_file_linked_to_private_data(self):
        self.seed()
        program = self.copy_program()
        private = self.folder / "synthetic.txt"
        private.write_text("Synthetic private notes", encoding="utf-8")
        (program / "code" / "test_link.py").symlink_to(private)
        target = self.folder / "share.zip"
        self.assertEqual(registry.build_clean_copy(program, target)["status"], "REFUSED")
        self.assertFalse(target.exists())

    def _build_in_fresh_process(self, program, target, *database):
        script = """
import json
import sys
import uclrcde_source_registry as registry

options = {"db_path": sys.argv[3]} if len(sys.argv) == 4 else {}
print(json.dumps(registry.build_clean_copy(sys.argv[1], sys.argv[2], **options)))
"""
        done = subprocess.run([sys.executable, "-B", "-c", script, str(program), str(target),
                               *(str(path) for path in database)], cwd=self.program / "code",
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_sr_4_02_fresh_copy_refuses_when_registry_context_is_unknown(self):
        program = self.copy_program()
        self.seed()
        registry.store_source_key(self.vault, "canlii", self.value, db_path=self.db)
        (program / "README.md").write_text("Synthetic notes\n" + self.value, encoding="utf-8")
        target = self.folder / "clean.zip"
        result = self._build_in_fresh_process(program, target)
        self.assertEqual(result["status"], "REFUSED", result)
        self.assertIn("db_path", result["reason"])
        self.assertFalse(target.exists())

    def test_sr_4_02_fresh_copy_loads_keys_from_each_recorded_vault(self):
        program = self.copy_program()
        self.seed()
        vaults = (self.vault, self.folder / "second-vault", self.folder / "retired-vault")
        values = (self.value, "synthetic-sr4-" + token_hex(12), "synthetic-sr4-" + token_hex(12))
        for vault, value in zip(vaults, values):
            self.assertFalse(vault.is_relative_to(program))
            registry.store_source_key(vault, "canlii", value, db_path=self.db)
        (vaults[-1] / "keys" / "canlii.key").chmod(0o644)
        registry.forget_source_vault(self.db, vaults[-1], True)
        readme = program / "README.md"
        readme.write_text("\n".join(("Synthetic notes", *values)), encoding="utf-8")
        target = self.folder / "clean.zip"
        result = self._build_in_fresh_process(program, target, self.db)
        self.assertEqual(result["status"], "REFUSED", result)
        self.assertEqual(
            [(hit["file"], hit["line"], hit["kind"], hit["masked"]) for hit in result["hits"]],
            [("README.md", line, "stored_key", "****" + value[-4:])
             for line, value in enumerate(values, 2)],
        )
        for value in values:
            self.assertNotIn(value, repr(result))
        self.assertFalse(target.exists())
        shutil.copyfile(self.program / "README.md", readme)
        self.assertEqual(self._build_in_fresh_process(program, target, self.db)["status"], "OK")
        self.assertTrue(target.is_file())

    def test_sr_4_02_allows_explicit_standalone_copy(self):
        target = self.folder / "clean.zip"
        result = registry.build_clean_copy(self.program, target, db_path=None)
        self.assertEqual(result["status"], "OK", result)
        self.assertTrue(target.is_file())

    def test_sr_4_02_refuses_an_unavailable_registry_or_active_vault(self):
        target = self.folder / "clean.zip"
        for database in (self.db, self.folder):
            with self.subTest(database=database):
                result = registry.build_clean_copy(self.program, target, db_path=database)
                self.assertEqual(result["status"], "REFUSED", result)
                self.assertFalse(target.exists())
        self.seed()
        registry.store_source_key(self.vault, "canlii", self.value, db_path=self.db)
        self.vault.rename(self.folder / "offline-vault")
        result = self._build_in_fresh_process(self.program, target, self.db)
        self.assertEqual(result["status"], "REFUSED", result)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
