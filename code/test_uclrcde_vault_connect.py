"""B25 job 6 (apccs #602, steps 6-9): the vault connected to the engine.

The one opener in uclrcde_core opens an encrypted case through SQLCipher,
its errors arrive as sqlite3 errors, the four direct file opens go through
it too, the app serves a passphrase screen until the passphrase is typed,
a backup says exactly how far it got, and practice mode stays on until a
case has been encrypted, opened, backed up and restored once.

Binding tests run only where a SQLCipher Python binding is installed;
where it is missing they skip with a clear message. Made-up data only."""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_core as core
import uclrcde_mcp as mcp
import uclrcde_source_registry as registry
import uclrcde_start_corrected as start_corrected
import uclrcde_syncthing as syncthing
import uclrcde_ui as ui
import uclrcde_vault as vault

BINDING = vault.binding_available()
NEEDS_BINDING = unittest.skipUnless(
    BINDING, "SQLCipher binding not installed here; binding tests run where it is "
             "installed (Termux: pkg install sqlcipher, then pip install sqlcipher3)")
PASS = "a long made-up passphrase"
WRONG = "a different wrong passphrase"
UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
PORT = 8530


def _request(method="GET", path="/", body=None):
    headers = {"Host": f"127.0.0.1:{PORT}"}
    if method == "POST":
        headers["Content-Type"] = "application/json"
        headers["Origin"] = f"http://127.0.0.1:{PORT}"
    if isinstance(body, dict):
        body = json.dumps(body).encode("utf-8")
    return {"method": method, "path": path, "headers": headers, "body": body, "client_ip": "127.0.0.1"}


class UclrcdeBatchB25VaultConnectTests(unittest.TestCase):
    """B25 job 6: encryption and backup that really run, connected to the app."""

    @classmethod
    def setUpClass(cls):
        print("Canary check: B25 vault connect -> one opener", flush=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_vault_")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.plain = self.home / "case.sqlite3"
        self.enc = self.home / "vault.sqlite3"
        core.init_uclrcde_db_and_register_matter(
            str(self.plain), "MATTER-SYNTH-1", "Roe v Doe", "BC", "Supreme", "APPLICANT")
        self.addCleanup(core.forget_vault_passphrase, str(self.enc))

    def _migrate(self):
        vault.migrate_plain_to_vault(self.plain, self.enc, PASS)
        return str(self.enc)

    def _config(self, db):
        folder = self.home / "ui"
        folder.mkdir(exist_ok=True)
        for name in ui.PAGE_FILES:
            source = UI_FOLDER / name
            if source.is_file():
                (folder / name).write_bytes(source.read_bytes())
        return {"db_path": str(db), "ui_dir": str(folder), "port": PORT}

    # --- the one opener ----------------------------------------------------
    def test_plain_database_still_opens_as_a_plain_sqlite_connection(self):
        conn = core.open_uclrcde_db(str(self.plain))
        try:
            self.assertIsInstance(conn, sqlite3.Connection)
            self.assertFalse(core.is_encrypted_db_file(self.plain))
        finally:
            conn.close()

    @NEEDS_BINDING
    def test_encrypted_database_needs_the_passphrase_and_never_falls_back(self):
        db = self._migrate()
        self.assertTrue(core.is_encrypted_db_file(db))
        with self.assertRaises(ValueError):
            core.open_uclrcde_db(db)
        with self.assertRaises(vault.VaultError):
            core.open_uclrcde_db(db, passphrase=WRONG)
        conn = core.open_uclrcde_db(db, passphrase=PASS)
        try:
            rows = conn.execute("SELECT matter_id FROM matters").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("MATTER-SYNTH-1",)])

    @NEEDS_BINDING
    def test_engine_functions_run_on_an_encrypted_case(self):
        db = self._migrate()
        core.open_uclrcde_db(db, passphrase=PASS).close()
        result = core.init_uclrcde_db_and_register_matter(
            db, "MATTER-SYNTH-2", "Doe v Roe", "BC", "Supreme", "RESPONDENT")
        self.assertEqual(result["matter_id"], "MATTER-SYNTH-2")
        conn = core.open_uclrcde_db(db)
        try:
            count = conn.execute("SELECT count(*) FROM matters").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 2)

    @NEEDS_BINDING
    def test_duplicate_record_error_arrives_as_sqlite_integrity_error(self):
        db = self._migrate()
        conn = core.open_uclrcde_db(db, passphrase=PASS)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO matters VALUES ('MATTER-SYNTH-1', 'x', 'BC', 'Supreme', "
                    "'APPLICANT', '2026-01-01')")
            conn.rollback()
            cursor = conn.cursor()
            with self.assertRaises(sqlite3.IntegrityError):
                cursor.execute(
                    "INSERT INTO matters VALUES ('MATTER-SYNTH-1', 'x', 'BC', 'Supreme', "
                    "'APPLICANT', '2026-01-01')")
            conn.rollback()
        finally:
            conn.close()

    # --- the four direct opens ----------------------------------------------
    @NEEDS_BINDING
    def test_source_registry_direct_opens_use_the_vault(self):
        db = self._migrate()
        core.forget_vault_passphrase(db)
        with self.assertRaises(ValueError):
            registry._recorded_vaults(db)
        core.open_uclrcde_db(db, passphrase=PASS).close()
        self.assertEqual(registry._recorded_vaults(db), ())
        self.assertEqual(registry._retired_source_vaults(db), ())

    @NEEDS_BINDING
    def test_mcp_case_memory_direct_open_uses_the_vault(self):
        db = self._migrate()
        context = {"db_path": db, "case_memory_local": True, "code_version": "test"}
        core.forget_vault_passphrase(db)
        refused = mcp._case_memory_answer({"case_id": "MATTER-SYNTH-1"}, context)
        self.assertNotEqual(refused["status"], "OK")
        core.open_uclrcde_db(db, passphrase=PASS).close()
        opened = mcp._case_memory_answer({"case_id": "MATTER-SYNTH-1"}, context)
        self.assertEqual(opened["status"], "OK")
        self.assertEqual(opened["case_id"], "MATTER-SYNTH-1")

    # --- the passphrase screen, through the page -----------------------------
    @NEEDS_BINDING
    def test_page_start_passphrase_use_stop_start_again(self):
        db = self._migrate()
        config = self._config(db)
        core.forget_vault_passphrase(db)
        first = ui.handle_legal_request(config, _request())
        self.assertEqual(first["http_status"], 200)
        self.assertIn(b"passphrase", first["body"].lower())
        self.assertIn(b"Open your case", first["body"])
        blocked = ui.handle_legal_request(
            config, _request("POST", "/api/legal/app/workspace", {"op": "vault_status", "case_id": "x"}))
        self.assertEqual(blocked["http_status"], 200)  # vault ops are answered while locked
        wrong = ui.handle_legal_request(
            config, _request("POST", "/api/legal/app/workspace", {"op": "vault_unlock", "passphrase": WRONG}))
        self.assertEqual(wrong["http_status"], 400)
        still = ui.handle_legal_request(config, _request())
        self.assertIn(b"Open your case", still["body"])
        opened = ui.handle_legal_request(
            config, _request("POST", "/api/legal/app/workspace", {"op": "vault_unlock", "passphrase": PASS}))
        self.assertEqual(opened["http_status"], 200)
        self.assertEqual(json.loads(opened["body"])["status"], "OPEN")
        page = ui.handle_legal_request(config, _request())
        self.assertEqual(page["http_status"], 200)
        self.assertNotIn(b"Open your case", page["body"])
        status = ui.handle_legal_request(
            config, _request("POST", "/api/legal/app/workspace", {"op": "vault_status"}))
        self.assertEqual(json.loads(status["body"])["encrypted"], True)
        # stop: lock again (a fresh start holds no passphrase), start again: the screen is back.
        locked = ui.handle_legal_request(
            config, _request("POST", "/api/legal/app/workspace", {"op": "vault_lock"}))
        self.assertEqual(json.loads(locked["body"])["status"], "LOCKED")
        again = ui.handle_legal_request(config, _request())
        self.assertIn(b"Open your case", again["body"])

    @NEEDS_BINDING
    def test_backup_op_says_exactly_how_far_it_got(self):
        db = self._migrate()
        config = self._config(db)
        core.open_uclrcde_db(db, passphrase=PASS).close()
        reply = ui.handle_legal_request(
            config, _request("POST", "/api/legal/app/workspace", {"op": "vault_backup"}))
        body = json.loads(reply["body"])
        self.assertEqual(reply["http_status"], 200)
        self.assertEqual(body["status"], "PUBLISHED")
        self.assertEqual((body["saved"], body["read_back"], body["restore_tested"]), (True, True, True))
        shared = Path(db).parent / "backups_shared"
        self.assertTrue(any(shared.glob("snapshot-*.db")))

    @NEEDS_BINDING
    def test_damaged_backup_fails_its_restore_test_and_is_never_sent(self):
        db = self._migrate()
        snap = self.home / "snap.sqlite3"
        manifest = vault.vault_snapshot(db, PASS, snap)
        self.assertEqual(manifest["status"], "SNAPSHOT_OK")
        damaged = self.home / "damaged.sqlite3"
        data = bytearray(snap.read_bytes())
        data[len(data) // 2] ^= 0xFF
        damaged.write_bytes(bytes(data))
        result = vault.restore_test_snapshot(damaged, PASS, manifest)
        self.assertEqual(result["status"], "FAIL")
        outcome = syncthing.publish_snapshot(
            db, PASS, self.home / "ws", at="2026-12-25T00:00:00+00:00",
            tester=lambda path, pw, mf: {"status": "FAIL", "why": "made-up damage"})
        self.assertEqual(outcome["status"], "RESTORE_FAILED")
        self.assertFalse(outcome["shared"])
        self.assertFalse(list((self.home / "ws" / "backups_shared").glob("snapshot-*.db")))

    @NEEDS_BINDING
    def test_real_server_start_passphrase_use_stop_start_again(self):
        import http.client
        import threading

        db = self._migrate()
        config = self._config(db)
        config["port"] = 0
        core.forget_vault_passphrase(db)

        def serve():
            ready = threading.Event()
            thread = threading.Thread(target=ui.run_legal_server, args=(config, "127.0.0.1", 0, ready), daemon=True)
            thread.start()
            self.assertTrue(ready.wait(10))
            return ready

        def call(method, path, payload=None, port=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            body = json.dumps(payload).encode() if payload is not None else None
            headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"} if payload is not None else {}
            conn.request(method, path, body=body, headers=headers)
            reply = conn.getresponse()
            data = reply.read()
            conn.close()
            return reply.status, data

        ready = serve()
        try:
            status, page = call("GET", "/", port=ready.server_port)
            self.assertEqual(status, 200)
            self.assertIn(b"Open your case", page)
            status, _ = call("POST", "/api/legal/app/workspace", {"op": "vault_unlock", "passphrase": WRONG}, port=ready.server_port)
            self.assertEqual(status, 400)
            status, body = call("POST", "/api/legal/app/workspace", {"op": "vault_unlock", "passphrase": PASS}, port=ready.server_port)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["status"], "OPEN")
            status, page = call("GET", "/", port=ready.server_port)
            self.assertEqual(status, 200)
            self.assertNotIn(b"Open your case", page)
            status, body = call("POST", "/api/legal/app/workspace", {"op": "vault_status"}, port=ready.server_port)
            self.assertEqual(json.loads(body)["unlocked"], True)
        finally:
            ready.server.shutdown()
        # stop, then start again: a fresh process would hold no passphrase;
        # forgetting it here is the same state, and the screen must be back.
        core.forget_vault_passphrase(db)
        ready = serve()
        try:
            status, page = call("GET", "/", port=ready.server_port)
            self.assertEqual(status, 200)
            self.assertIn(b"Open your case", page)
        finally:
            ready.server.shutdown()

    # --- practice mode (step 9) ----------------------------------------------
    @NEEDS_BINDING
    def test_practice_mode_stays_on_until_the_full_cycle_is_done(self):
        db = self._migrate()
        self.assertEqual(start_corrected.practice_notice_for(db),
                         "Practice mode: use made-up details only.")
        core.open_uclrcde_db(db, passphrase=PASS).close()
        self.assertEqual(start_corrected.practice_notice_for(db),
                         "Practice mode: use made-up details only.")
        outcome = syncthing.publish_snapshot(db, PASS, self.home, at="2026-12-25T00:00:00+00:00")
        self.assertEqual(outcome["status"], "PUBLISHED")
        self.assertIn("Encrypted case database", start_corrected.practice_notice_for(db))
        self.assertEqual(start_corrected.practice_notice_for(str(self.plain)),
                         "Practice mode: use made-up details only.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
