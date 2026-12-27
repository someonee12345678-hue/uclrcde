"""B22 install part (apccs #589): installer dry run, start-a-case endpoint,
corrected server at the start path, the five-tab page at /, Steps pick lists
and the library lookup connection. Made-up data only."""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_core as core
import uclrcde_ui as ui
import uclrcde_ui_corrections as corrections

REPO = Path(__file__).resolve().parents[1]


def _request(path, method="GET", body=None, port=8530):
    headers = {"host": f"127.0.0.1:{port}"}
    if method == "POST":
        headers["content-type"] = "application/json"
    return {"method": method, "path": path, "headers": headers,
            "body": json.dumps(body).encode() if body is not None else b"",
            "client_ip": "127.0.0.1"}


class UclrcdeInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.db = self.home / "ws" / "uclrcde.sqlite3"
        self.db.parent.mkdir(parents=True)
        self.config = {"db_path": str(self.db), "ui_dir": str(REPO / "ui"), "port": 8530}

    # --- installer -------------------------------------------------------
    def _dry_run(self):
        env = {**os.environ, "HOME": str(self.home), "UCLRCDE_DRY_RUN": "1"}
        return subprocess.run(["bash", str(REPO / "phone" / "install_uclrcde.sh")],
                              capture_output=True, text=True, env=env, timeout=60)

    @unittest.skipUnless((REPO / "phone" / "install_uclrcde.sh").is_file(), "clean copy has no phone/")
    def test_installer_dry_run_workspace_and_boot(self):
        result = self._dry_run()
        self.assertEqual(result.returncode, 0, result.stderr)
        data = self.home / "uclrcde_data"
        self.assertTrue(data.is_dir())
        self.assertEqual(stat.S_IMODE(data.stat().st_mode), 0o700)
        self.assertFalse(str(data).startswith(str(REPO)))
        boot = self.home / ".termux" / "boot" / "start-uclrcde.sh"
        self.assertTrue(boot.is_file())
        self.assertIn("uclrcde_start_corrected.py", boot.read_text())
        self.assertIn("http://127.0.0.1:8530/", result.stdout)

    @unittest.skipUnless((REPO / "phone" / "install_uclrcde.sh").is_file(), "clean copy has no phone/")
    def test_installer_rerun_is_a_no_op(self):
        first = self._dry_run()
        self.assertEqual(first.returncode, 0, first.stderr)
        boot = self.home / ".termux" / "boot" / "start-uclrcde.sh"
        before = boot.read_bytes()
        second = self._dry_run()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(boot.read_bytes(), before)
        self.assertIn("already present", second.stdout)

    # --- start-a-case endpoint ------------------------------------------
    def _new_case(self, **overrides):
        body = {"title": "Roe v Doe practice", "province": "BC",
                "court_level": "Supreme", "role": "APPLICANT"}
        body.update(overrides)
        return ui.handle_legal_request(self.config, _request("/api/legal/app/cases/new", "POST", body))

    def test_new_case_good_input(self):
        reply = self._new_case()
        self.assertEqual(reply["http_status"], 200, reply["body"])
        result = json.loads(reply["body"])
        self.assertRegex(result["matter_id"], r"^MATTER-\d{8}-1$")
        self.assertIn("Practice mode", result["practice"])

    def test_new_case_bad_inputs_refused(self):
        for overrides in ({"province": "XX"}, {"role": "JUDGE"}, {"title": "  "},
                          {"court_level": "Night Court"}):
            reply = self._new_case(**overrides)
            self.assertEqual(reply["http_status"], 400, overrides)

    def test_new_case_ids_never_duplicate(self):
        first = json.loads(self._new_case()["body"])["matter_id"]
        second = json.loads(self._new_case(title="Doe v Roe practice")["body"])["matter_id"]
        self.assertNotEqual(first, second)

    # --- corrected server + five-tab page at / ---------------------------
    def test_root_serves_five_tab_page_and_classic_keeps_old(self):
        root = corrections.handle_corrected_request(self.config, _request("/"))
        self.assertEqual(root["http_status"], 200)
        page = root["body"].decode()
        self.assertIn("Start a practice case", page)
        self.assertIn(">Steps</button>", page)
        classic = corrections.handle_corrected_request(self.config, _request("/classic.html"))
        self.assertIn("tabbtn-main", classic["body"].decode())

    def test_start_corrected_module_uses_corrected_server(self):
        import uclrcde_start_corrected as start2
        self.assertIs(start2.run_corrected_legal_server, corrections.run_corrected_legal_server)

    # --- Steps pick lists + connected modules ----------------------------
    def _seed_map_and_doc(self):
        core.init_uclrcde_db_and_register_matter(str(self.db), "MATTER-TEST-1", "Roe v Doe",
                                                 "BC", "Supreme", "APPLICANT")
        conn = sqlite3.connect(self.db)
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS pe_procedure_maps (map_id TEXT, version INTEGER, "
                         "matter_type TEXT, map_json TEXT, map_sha256 TEXT)")
            conn.execute("INSERT INTO pe_procedure_maps VALUES (?, ?, ?, ?, ?)",
                         ("MAP-SYNTH-1", 1, "Supreme", json.dumps(
                             {"map_id": "MAP-SYNTH-1", "title": "Synthetic route",
                              "steps": [{"step_id": "STEP-SYNTH-1", "title": "File the form"}]}), "x"))
            conn.execute("INSERT INTO source_documents (doc_id, case_id, title, sha256, source_type, raw_text, locked_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)",
                         ("DOC-SYNTH-1", "MATTER-TEST-1", "Synthetic order", "y", "ORDER", "made-up text",
                          "2026-01-01T00:00:00Z"))
        conn.close()

    def test_choices_op_lists_maps_steps_documents(self):
        self._seed_map_and_doc()
        reply = ui.handle_legal_request(self.config, _request(
            "/api/legal/app/workspace", "POST",
            {"op": "choices", "case_id": "MATTER-TEST-1", "map": "MAP-SYNTH-1"}))
        self.assertEqual(reply["http_status"], 200, reply["body"])
        result = json.loads(reply["body"])
        self.assertEqual(result["maps"][0]["id"], "MAP-SYNTH-1")
        self.assertEqual(result["steps"][0]["id"], "STEP-SYNTH-1")
        self.assertEqual(result["documents"][0]["id"], "DOC-SYNTH-1")

    def test_law_lookup_op_reaches_library(self):
        self._seed_map_and_doc()
        reply = ui.handle_legal_request(self.config, _request(
            "/api/legal/app/workspace", "POST",
            {"op": "law_lookup", "case_id": "MATTER-TEST-1",
             "expression_uri": "urn:synth:none", "eid": "sec_1", "on_date": None}))
        # The library itself answers (a refusal from inside look_up_provision),
        # which proves the screen reaches the module instead of the old law op.
        self.assertEqual(reply["http_status"], 400)
        self.assertIn("LL_", reply["body"].decode())

    def test_court_cards_op_reaches_courts_module(self):
        self._seed_map_and_doc()
        reply = ui.handle_legal_request(self.config, _request(
            "/api/legal/app/workspace", "POST", {"op": "court_cards", "case_id": "MATTER-TEST-1"}))
        self.assertEqual(reply["http_status"], 200, reply["body"])
        self.assertIn("cards", json.loads(reply["body"]))

    # --- page rules -------------------------------------------------------
    def test_page_has_no_visible_id_fields_on_steps(self):
        page = (REPO / "ui" / "app2.html").read_text()
        steps = page.split('<section id="Steps"')[1].split("</section>")[0]
        self.assertNotIn('type="text"', steps)
        self.assertIn("<select id=\"stepmap\">", steps)
        script = (REPO / "ui" / "app2.js").read_text()
        self.assertIn("cases/new", script)
        self.assertIn("cardLines", script)


if __name__ == "__main__":
    print("Canary check: B22 install -> workspace")
    unittest.main(verbosity=2)
