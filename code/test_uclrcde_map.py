"""Tests for the map (B26 job 1b, apccs #606).

Run standalone from the code/ folder:  python3 test_uclrcde_map.py
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_map as cmap


class UclrcdeMapTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "synthetic.db")
        self.case = "MATTER-SYNTH-0001"

    def _record_route(self, steps):
        conn = sqlite3.connect(self.db)
        with conn:
            conn.execute(
                "CREATE TABLE pe_procedure_maps (map_id TEXT, "
                "version INTEGER, matter_type TEXT, map_json TEXT, "
                "map_sha256 TEXT, review TEXT, recorded_at TEXT)")
            conn.execute(
                "INSERT INTO pe_procedure_maps VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("made-up-route", 1, "family",
                 json.dumps({"steps": steps}), "x", "NOT CHECKED", "now"))
        conn.close()

    def test_map_with_no_route_loaded_says_which_stops_have_no_rule(self):
        model = cmap.build_case_map(self.db, self.case)
        self.assertEqual(len(model["stops"]), 12)
        self.assertEqual(model["stops_without_rule"],
                         [s["id"] for s in cmap.STOPS])
        for stop in model["stops"]:
            self.assertIsNone(stop["rule"])

    def test_every_stop_still_shows_page_guide_and_person(self):
        model = cmap.build_case_map(self.db, self.case)
        for stop in model["stops"]:
            self.assertIsNotNone(stop["court_page"], stop["id"])
            self.assertIsNotNone(stop["guide"], stop["id"])
            self.assertIsNotNone(stop["person"], stop["id"])
            self.assertEqual(len(stop["check_it_yourself"]["sources"]), 2)
            self.assertIsNone(stop["check_it_yourself"]["ticked_on"])

    def test_recorded_route_fills_only_the_stops_it_names(self):
        self._record_route([
            {"name": "Reply to an application", "needs": ["the papers"]},
            {"name": "Serve the reply", "needs": []},
        ])
        model = cmap.build_case_map(self.db, self.case)
        by_id = {s["id"]: s for s in model["stops"]}
        self.assertEqual(by_id["file-or-reply"]["rule"]["name"],
                         "Reply to an application")
        self.assertEqual(by_id["serve"]["rule"]["name"], "Serve the reply")
        self.assertIsNone(by_id["safety"]["rule"])
        self.assertIn("safety", model["stops_without_rule"])
        self.assertNotIn("serve", model["stops_without_rule"])

    def test_empty_slots_are_shown_as_empty_on_the_page(self):
        html = cmap.map_page_html(cmap.build_case_map(self.db, self.case))
        self.assertIn("Nothing here yet", html)
        self.assertIn("Stop 1: Safety first", html)
        self.assertIn("Stop 12: After: enforce, change or appeal", html)

    def test_page_buttons_are_at_least_48px_and_nothing_is_fixed_wide(self):
        html = cmap.map_page_html(cmap.build_case_map(self.db, self.case))
        self.assertIn("min-height:48px", html)
        self.assertNotIn("width:600px", html)
        self.assertIn('style="max-width:100%"', html)

    def test_what_if_lines_carry_the_six_rule_numbers(self):
        refs = " ".join(w["rule_ref"] for w in cmap.WHAT_IF)
        for token in ("31 and 32", "148", "182", "188", "114", "118 and 119"):
            self.assertIn(token, refs)
        html = cmap.map_page_html(cmap.build_case_map(self.db, self.case))
        self.assertIn("You never reply", html)
        self.assertIn("A witness won't come", html)

    def test_self_check_tick_is_kept_with_its_date(self):
        cmap.record_self_check(self.db, self.case, "serve", "2026-12-25")
        model = cmap.build_case_map(self.db, self.case)
        by_id = {s["id"]: s for s in model["stops"]}
        self.assertEqual(by_id["serve"]["check_it_yourself"]["ticked_on"],
                         "2026-12-25")
        self.assertIsNone(by_id["safety"]["check_it_yourself"]["ticked_on"])

    def test_self_check_refuses_unknown_stop_and_bad_date(self):
        with self.assertRaises(ValueError):
            cmap.record_self_check(self.db, self.case, "nope", "2026-12-25")
        with self.assertRaises(ValueError):
            cmap.record_self_check(self.db, self.case, "serve", "next week")

    def test_system_view_covers_all_eleven_levels(self):
        view = cmap.system_view()
        self.assertEqual(len(view), 11)
        total = sum(len(level["entries"]) for level in view)
        self.assertEqual(total, 101)
        self.assertTrue(all(level["purpose"] for level in view))

    def test_map_ops_through_the_real_request_route(self):
        import uclrcde_core as core
        import uclrcde_ui as ui
        core.init_uclrcde_db_and_register_matter(
            self.db, self.case, "Synthetic map matter", "BC",
            "Provincial Court", "APPLICANT")
        config = {"db_path": self.db, "ui_dir": "ui", "port": 8530,
                  "vault_dir": os.path.join(self.tmp.name, "vault")}

        def call(data):
            reply = ui.handle_legal_request(config, {
                "method": "POST", "path": "/api/legal/app/workspace",
                "headers": {"Host": "127.0.0.1:8530",
                            "Content-Type": "application/json",
                            "Origin": "http://127.0.0.1:8530"},
                "body": json.dumps(data).encode("utf-8"),
                "client_ip": "127.0.0.1"})
            return reply["http_status"], json.loads(reply["body"])

        status, model = call({"case_id": self.case, "op": "map_open"})
        self.assertEqual(status, 200)
        self.assertEqual(len(model["stops"]), 12)
        status, page = call({"case_id": self.case, "op": "map_page"})
        self.assertEqual(status, 200)
        self.assertIn("Your case, start to finish", page["html"])
        status, after = call({"case_id": self.case, "op": "map_check",
                              "stop_id": "serve", "checked_on": "2026-12-25"})
        self.assertEqual(status, 200)
        by_id = {s["id"]: s for s in after["stops"]}
        self.assertEqual(by_id["serve"]["check_it_yourself"]["ticked_on"],
                         "2026-12-25")


if __name__ == "__main__":
    unittest.main()
