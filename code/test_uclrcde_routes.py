"""Synthetic offline tests for Batch LS-K (backup helper routes by role).

Made-up data only. No network. Run from code/ with python3 test_uclrcde_routes.py.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_routes as routes

MATTER = "MATTER-SYNTH-0001"


def route(name, roles=("Finder",), access="app", allowed=("MADE_UP", "PUBLIC"), online=True, cap=2, healthy=True, options=None):
    return {
        "name": name, "roles": list(roles), "access_type": access, "cost": 0, "allowed_data": list(allowed),
        "online": online, "daily_cap": cap, "healthy": healthy, "request_options": options or {},
    }


def settings(*items):
    return json.dumps({"routes": list(items)})


class UclrcdeBatchLSKTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ROUTE = ROLE -> switch")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsk_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"

    def tearDown(self):
        self.temp.cleanup()

    def refused(self, code, func, *args, **kwargs):
        with self.assertRaises(ValueError) as ctx:
            func(*args, **kwargs)
        self.assertTrue(str(ctx.exception).startswith(code), str(ctx.exception))

    def table(self):
        return routes.load_helper_routes_by_role(settings(
            route("Helper One", cap=1, options={"mode": "plain"}),
            route("Local Box", roles=("Finder", "Critic"), access="on_device", allowed=("MADE_UP", "PUBLIC", "CASE_FILE"), online=False, cap=5),
        ))

    # LS-K01
    def test_lsk01_load_helper_routes_by_role_valid(self):
        table = self.table()
        names = [r["name"] for r in table["routes"]]
        self.assertEqual(names, ["Helper One", "Local Box", "No AI"])
        last = table["routes"][-1]
        self.assertEqual((last["access_type"], last["online"], last["healthy"]), ("none", False, True))
        self.assertEqual(last["allowed_data"], ["MADE_UP", "PUBLIC", "CASE_FILE"])
        empty = routes.load_helper_routes_by_role(json.dumps({"routes": []}))
        self.assertEqual([r["name"] for r in empty["routes"]], ["No AI"])

    def test_lsk01_load_helper_routes_by_role_refuses_bad_settings(self):
        load = routes.load_helper_routes_by_role
        self.refused("INVALID_SETTINGS_JSON", load, "{not json")
        self.refused("INVALID_SETTINGS_JSON", load, "[]")
        self.refused("INVALID_SETTINGS_JSON", load, None)
        self.refused("FORBIDDEN_ACCESS_TYPE", load, settings(route("A", access="browser_automation")))
        self.refused("FORBIDDEN_ACCESS_TYPE", load, settings(route("A", access="session_harvesting")))
        self.refused("INVALID_ACCESS_TYPE", load, settings(route("A", access="carrier_pigeon")))
        self.refused("UNKNOWN_ROLE", load, settings(route("A", roles=("Wizard",))))
        paid = route("A")
        paid["cost"] = 3
        self.refused("NON_ZERO_COST_REFUSED", load, settings(paid))
        self.refused("CASE_FILE_ONLINE_ROUTE_FORBIDDEN", load, settings(route("A", allowed=("CASE_FILE",))))
        self.refused("RESERVED_ROUTE_NAME", load, settings(route("no ai", online=False)))
        self.refused("DUPLICATE_ROUTE_NAME", load, settings(route("A"), route("a")))
        missing = route("A")
        del missing["healthy"]
        self.refused("MISSING_ROUTE_FIELD", load, settings(missing))
        bad_cap = route("A", cap=-1)
        self.refused("INVALID_ROUTE_FIELD", load, settings(bad_cap))
        self.refused("INVALID_DATA_CLASS", load, settings(route("A", allowed=("SECRET",))))

    # LS-K02
    def test_lsk02_pick_helper_route_normal_use_and_daily_cap(self):
        table = self.table()
        pick = routes.pick_helper_route_for_data_class
        self.assertEqual(pick(table, "Finder", "PUBLIC")["name"], "Helper One")
        self.assertEqual(pick(table, "Finder", "PUBLIC", {"Helper One": 0})["name"], "Helper One")
        self.assertEqual(pick(table, "Finder", "PUBLIC", {"Helper One": 1})["name"], "Local Box")
        self.assertEqual(pick(table, "Critic", "MADE_UP")["name"], "Local Box")
        down = copy.deepcopy(table)
        down["routes"][0]["healthy"] = False
        self.assertEqual(pick(down, "Finder", "PUBLIC")["name"], "Local Box")

    def test_lsk02_pick_helper_route_blocks_case_file_from_online_routes(self):
        table = self.table()
        pick = routes.pick_helper_route_for_data_class
        self.assertEqual(pick(table, "Finder", "CASE_FILE")["name"], "Local Box")
        self.assertEqual(pick(table, "Builder", "CASE_FILE")["name"], "No AI")
        unsafe = copy.deepcopy(table)
        unsafe["routes"][0]["allowed_data"].append("CASE_FILE")
        self.refused("CASE_FILE_ONLINE_ROUTE_FORBIDDEN", pick, unsafe, "Finder", "CASE_FILE")

    def test_lsk02_pick_helper_route_falls_back_to_no_ai(self):
        table = self.table()
        pick = routes.pick_helper_route_for_data_class
        self.assertEqual(pick(table, "Inspector", "PUBLIC")["name"], "No AI")
        full = {"Helper One": 1, "Local Box": 5}
        self.assertEqual(pick(table, "Finder", "PUBLIC", full)["name"], "No AI")
        self.refused("INVALID_DATA_CLASS", pick, table, "Finder", "SECRET")
        self.refused("UNKNOWN_ROLE", pick, table, "Wizard", "PUBLIC")
        self.refused("INVALID_USED_TODAY", pick, table, "Finder", "PUBLIC", {"Helper One": -1})
        self.refused("INVALID_ROUTE_TABLE", pick, "nope", "Finder", "PUBLIC")

    # LS-K03
    def test_lsk03_prepare_public_helper_request_copies_options_and_needs_approval(self):
        table = self.table()
        online, local = table["routes"][0], table["routes"][1]
        prep = routes.prepare_public_helper_request
        out = prep(online, "A made-up question about a synthetic rule.", "PUBLIC", True, 100)
        self.assertEqual(out["request_options"], {"mode": "plain"})
        self.assertNotIn("data_collection", out["request_options"])
        self.assertFalse(out["sent"])
        self.assertEqual(out["char_count"], len("A made-up question about a synthetic rule."))
        self.assertFalse(prep(local, "Another made-up line.", "MADE_UP", False, 100)["approved_by_person"])

    def test_lsk03_prepare_public_helper_request_refuses_unapproved_or_case_file(self):
        table = self.table()
        online = table["routes"][0]
        prep = routes.prepare_public_helper_request
        self.refused("CASE_FILE_OFF_PHONE_REFUSED", prep, online, "Text.", "CASE_FILE", True, 100)
        self.refused("INVALID_DATA_CLASS", prep, online, "Text.", "SECRET", True, 100)
        for approval in (False, None, "yes", 1):
            self.refused("PERSON_APPROVAL_REQUIRED", prep, online, "Text.", "PUBLIC", approval, 100)
        self.refused("CHAR_LIMIT_EXCEEDED", prep, online, "x" * 11, "PUBLIC", True, 10)
        self.refused("INVALID_PAYLOAD_TEXT", prep, online, "   ", "PUBLIC", True, 10)
        self.refused("INVALID_MAX_CHARS", prep, online, "Text.", "PUBLIC", True, 0)

    def test_lsk03_prepare_public_helper_request_refuses_personal_details(self):
        online = self.table()["routes"][0]
        for text in (
            "Write to person@example.com today.",
            "Call 604 555 0100 now.",
            "Call (604) 555-0100 now.",
            "Call 604.555.0100 now.",
            "Marked private — don't share please.",
            "Marked PRIVATE — don’t share please.",
        ):
            with self.subTest(text=text):
                self.refused("PII_IN_PUBLIC_REQUEST", routes.prepare_public_helper_request, online, text, "PUBLIC", True, 200)
        ok = routes.prepare_public_helper_request(online, "Rule 7 and section 12 apply.", "PUBLIC", True, 200)
        self.assertEqual(ok["not_checked"], ["street addresses are not scanned"])

    # LS-K04
    def test_lsk04_log_helper_route_call_stores_hash_without_text(self):
        secret = "A made-up question that must not be stored."
        rec = routes.log_helper_route_call_hash_only(self.db, "Finder", "app", "PUBLIC", secret, "sent", route_name="Helper One")
        self.assertEqual(len(rec["payload_sha256"]), 64)
        self.assertEqual(rec["char_count"], len(secret))
        routes.log_helper_route_call_hash_only(self.db, "Critic", "none", "MADE_UP", "", "fallback")
        conn = sqlite3.connect(str(self.db))
        try:
            rows = conn.execute("SELECT * FROM helper_route_audit ORDER BY audit_id").fetchall()
            columns = [c[1] for c in conn.execute("PRAGMA table_info(helper_route_audit)")]
        finally:
            conn.close()
        self.assertEqual(len(rows), 2)
        self.assertIn("route_name", columns)
        self.assertIn("logged_at", columns)
        self.assertNotIn("payload_text", columns)
        self.assertNotIn("must not be stored", json.dumps(rows))
        self.assertEqual(rows[0][1], "Helper One")

    def test_lsk04_log_helper_route_call_refuses_missing_role(self):
        log = routes.log_helper_route_call_hash_only
        self.refused("MISSING_AUDIT_FIELD", log, self.db, "", "app", "PUBLIC", "text", "sent")
        self.refused("MISSING_AUDIT_FIELD", log, self.db, "Finder", "app", "PUBLIC", "text", "  ")
        self.refused("INVALID_DATA_CLASS", log, self.db, "Finder", "app", "SECRET", "text", "sent")
        self.refused("INVALID_PAYLOAD_TEXT", log, self.db, "Finder", "app", "PUBLIC", None, "sent")
        self.refused("INVALID_ACCESS_TYPE", log, self.db, "Finder", "browser_automation", "PUBLIC", "text", "sent")

    # LS-K05
    def seed(self):
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Roe v Doe (synthetic)", "BC", "Provincial Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, "DOC-SYNTH-1", "Synthetic affidavit", "Jane Roe says the hearing is set.\nThe hearing is adjourned.", "affidavit"
        )

    def test_lsk05_execute_no_ai_role_fallback_returns_locked_hits(self):
        self.seed()
        out = routes.execute_no_ai_role_fallback(self.db, MATTER, "hearing")
        self.assertEqual(out["route_role"], "No_AI")
        self.assertIs(out["ai_used"], False)
        self.assertEqual(out["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(out["document_ids"], ["DOC-SYNTH-1"])
        offsets = [p["char_offset"] for p in out["passages"]]
        self.assertEqual(offsets, [18, 38])
        self.assertEqual(len(offsets), 2)
        self.assertTrue(all(p["title"] == "Synthetic affidavit" for p in out["passages"]))
        self.assertEqual(routes.execute_no_ai_role_fallback(self.db, MATTER, "unicorn")["passages"], [])

    def test_lsk05_execute_no_ai_role_fallback_refuses_empty_query(self):
        self.seed()
        run = routes.execute_no_ai_role_fallback
        self.refused("EMPTY_QUERY_WORDS", run, self.db, MATTER, "  ")
        self.refused("EMPTY_QUERY_WORDS", run, self.db, MATTER, None)
        self.refused("INVALID_CASE_ID", run, self.db, "", "hearing")
        self.refused("INVALID_CASE_ID", run, self.db, "MATTER-SYNTH-0404", "hearing")


if __name__ == "__main__":
    unittest.main(verbosity=2)
