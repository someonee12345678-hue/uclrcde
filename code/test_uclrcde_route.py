"""Tests for the first real route (B26 job 1c, apccs #606).

Run standalone from the code/ folder:  python3 test_uclrcde_route.py
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_core as core
import uclrcde_law_math as law_math
import uclrcde_map as cmap
import uclrcde_route as route


class UclrcdeRouteTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "synthetic.db")
        self.case = "MATTER-SYNTH-0001"
        core.init_uclrcde_db_and_register_matter(
            self.db, self.case, "Synthetic route matter", "BC",
            "Provincial Court", "RESPONDENT")

    def test_load_route_records_everything_not_checked(self):
        result = route.load_route(self.db, self.case)
        self.assertEqual(result["locked"],
                         [route.PCFR_DOC_ID, route.FLA_DOC_ID])
        self.assertEqual(result["map"]["status"], "RECORDED")
        self.assertEqual(result["map"]["review"], "NOT CHECKED")
        self.assertEqual(result["notes"]["status"], "RECORDED")
        self.assertEqual(result["form"]["status"], "RECORDED")
        self.assertEqual(result["form"]["form_id"], "pcfr-form-6-reply")
        self.assertEqual(len(result["deadlines"]), 4)
        for deadline in result["deadlines"]:
            self.assertEqual(deadline["status"], "NOT CHECKED", deadline)
        self.assertIn("confirm with the registry",
                      result["confirm_dates_line"])

    def test_deadline_rules_carry_the_real_numbers(self):
        import sqlite3
        route.load_route(self.db, self.case)
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        rows = {r["deadline_id"]: dict(r) for r in conn.execute(
            "SELECT * FROM deadline_rules").fetchall()}
        conn.close()
        self.assertEqual(rows["pcfr-reply-30"]["period_value"], 30)
        self.assertIn("within 30 days", rows["pcfr-reply-30"]["quote"])
        self.assertEqual(rows["pcfr-trial-readiness-7"]["period_value"], 7)
        self.assertEqual(rows["pcfr-subpoena-7"]["period_value"], 7)
        self.assertEqual(rows["fla-appeal-40"]["period_value"], 40)
        self.assertIn("40 days", rows["fla-appeal-40"]["quote"])

    def test_loaded_route_fills_every_map_stop(self):
        route.load_route(self.db, self.case)
        model = cmap.build_case_map(self.db, self.case)
        self.assertEqual(model["stops_without_rule"], [])
        by_id = {s["id"]: s for s in model["stops"]}
        self.assertIn("Reply to an application",
                      by_id["file-or-reply"]["rule"]["name"])
        self.assertIn("Apply for orders",
                      by_id["file-or-reply"]["rule"]["name"])
        self.assertIn("subpoena", by_id["proof"]["rule"]["name"])
        self.assertIn("expert", by_id["proof"]["rule"]["name"])
        self.assertIn("Safety first", by_id["safety"]["rule"]["name"])

    def test_first_timer_served_yesterday_with_a_safety_worry(self):
        answers = {"about": "parenting time", "papers": "served",
                   "registry": "Surrey", "danger": "yes",
                   "has_date": "yes"}
        result = route.route_intake(answers)
        self.assertEqual(result["first_stop"], "safety")
        self.assertEqual(result["second_stop"], "file-or-reply")
        self.assertEqual(result["deadlines_that_matter"], ["pcfr-reply-30"])
        self.assertEqual(result["deadline_status"], "NOT CHECKED")
        self.assertIn("confirm with the registry",
                      result["confirm_dates_line"])

    def test_starter_without_danger_starts_at_which_court(self):
        answers = {"about": "child support", "papers": "starting",
                   "registry": "Victoria", "danger": "no",
                   "has_date": "no"}
        result = route.route_intake(answers)
        self.assertEqual(result["first_stop"], "which-court")
        self.assertEqual(result["deadlines_that_matter"], [])
        self.assertIn("before-you-file", result["stops"])
        self.assertLess(result["stops"].index("before-you-file"),
                        result["stops"].index("file-or-reply"))

    def test_route_ops_through_the_real_request_route(self):
        import uclrcde_ui as ui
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

        status, loaded = call({"case_id": self.case, "op": "first_route_load"})
        self.assertEqual(status, 200)
        self.assertEqual(loaded["map"]["status"], "RECORDED")
        status, intake = call({"case_id": self.case, "op": "route_intake",
                               "answers": {"papers": "served",
                                           "danger": "yes"}})
        self.assertEqual(status, 200)
        self.assertEqual(intake["first_stop"], "safety")
        status, model = call({"case_id": self.case, "op": "map_open"})
        self.assertEqual(status, 200)
        self.assertEqual(model["stops_without_rule"], [])


if __name__ == "__main__":
    unittest.main()
