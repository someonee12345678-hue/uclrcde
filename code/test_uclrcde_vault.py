"""B22 vault part (apccs #590): SQLCipher vault, tamper-evidence triggers,
hash chain connection, chain-head file, migration and snapshots.

Binding tests run only where a SQLCipher Python binding is installed; where
it is missing they skip with a clear message, and the fail-closed tests run
everywhere. Made-up data only."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_backup as backup
import uclrcde_core as core
import uclrcde_vault as vault

BINDING = vault.binding_available()
NEEDS_BINDING = unittest.skipUnless(
    BINDING, "SQLCipher binding not installed here; binding tests run where it is "
             "installed (Termux: pkg install sqlcipher, then pip install sqlcipher3)")


class UclrcdeVaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.db = self.home / "case.sqlite3"
        core.init_uclrcde_db_and_register_matter(str(self.db), "MATTER-SYNTH-1", "Roe v Doe",
                                                 "BC", "Supreme", "APPLICANT")

    # --- fail closed, everywhere -----------------------------------------
    @unittest.skipIf(BINDING, "binding installed; the missing-binding refusal does not apply")
    def test_missing_binding_refuses_in_plain_words(self):
        with self.assertRaises(vault.VaultError) as caught:
            vault.open_vault(self.db, "a long made-up passphrase")
        self.assertIn("pkg install sqlcipher", str(caught.exception))

    def test_plain_database_is_not_mistaken_for_encrypted(self):
        self.assertFalse(vault.is_encrypted_database(self.db))
        self.assertFalse(vault.is_encrypted_database(self.home / "missing.sqlite3"))

    def test_short_passphrase_refused(self):
        with self.assertRaises(vault.VaultError):
            vault.open_vault(self.db, "short")

    # --- tamper evidence ---------------------------------------------------
    def test_triggers_refuse_update_and_delete_on_locked_rows(self):
        import uclrcde_database as database
        database._open(str(self.db)).close()
        conn = core.open_uclrcde_db(str(self.db))
        try:
            with conn:
                conn.execute("INSERT INTO source_documents (doc_id, case_id, title, sha256, source_type, "
                             "raw_text, locked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             ("DOC-SYNTH-1", "MATTER-SYNTH-1", "Synthetic order", "z", "ORDER",
                              "made-up words", "2026-01-01T00:00:00Z"))
            covered = vault.install_tamper_triggers(conn)
            conn.commit()
            self.assertIn("source_documents", covered)
            self.assertIn("docket_events", covered)
            self.assertIn("dm_change_log", covered)
            with self.assertRaises(sqlite3.DatabaseError):
                with conn:
                    conn.execute("UPDATE source_documents SET title = 'changed' WHERE doc_id = 'DOC-SYNTH-1'")
            with self.assertRaises(sqlite3.DatabaseError):
                with conn:
                    conn.execute("DELETE FROM source_documents WHERE doc_id = 'DOC-SYNTH-1'")
        finally:
            conn.close()

    # --- hash chain connection ---------------------------------------------
    def test_change_log_records_and_chain_head_file(self):
        entry = vault.log_case_change(str(self.db), {
            "case_id": "MATTER-SYNTH-1", "table": "source_documents", "row_key": "DOC-SYNTH-1",
            "action": "ADD", "by": "Owner", "why": "locked a made-up document",
            "at": "2026-12-25T00:00:00Z"})
        self.assertTrue(entry["chain_ok"])
        head = vault.record_chain_head(self.db, self.home / "ws", "2026-12-25")
        self.assertEqual(head, entry["entry_sha256"])
        log = (self.home / "ws" / "chain_heads.txt").read_text()
        self.assertIn(f"2026-12-25 {head}", log)
        again = vault.record_chain_head(self.db, self.home / "ws", "2026-12-25")
        self.assertEqual(again, head)
        self.assertEqual((self.home / "ws" / "chain_heads.txt").read_text().count(head), 1)

    # --- binding-only behaviour ---------------------------------------------
    @NEEDS_BINDING
    def test_wrong_key_refused_right_key_opens(self):
        target = self.home / "vault.sqlite3"
        vault.migrate_plain_to_vault(self.db, target, "a long made-up passphrase")
        with self.assertRaises(vault.VaultError):
            vault.open_vault(target, "a different wrong passphrase")
        conn = vault.open_vault(target, "a long made-up passphrase")
        conn.close()

    @NEEDS_BINDING
    def test_encrypted_file_holds_no_readable_case_text(self):
        target = self.home / "vault.sqlite3"
        conn = core.open_uclrcde_db(str(self.db))
        with conn:
            conn.execute("INSERT INTO source_documents (doc_id, case_id, title, sha256, source_type, "
                         "raw_text, locked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         ("DOC-SYNTH-2", "MATTER-SYNTH-1", "Synthetic", "z", "ORDER",
                          "UNIQUE-MADE-UP-FACT-12345", "2026-01-01T00:00:00Z"))
        conn.close()
        vault.migrate_plain_to_vault(self.db, target, "a long made-up passphrase")
        self.assertNotIn(b"UNIQUE-MADE-UP-FACT-12345", target.read_bytes())
        self.assertTrue(vault.is_encrypted_database(target))

    @NEEDS_BINDING
    def test_migration_keeps_rows_and_plain_file(self):
        target = self.home / "vault.sqlite3"
        result = vault.migrate_plain_to_vault(self.db, target, "a long made-up passphrase")
        self.assertEqual(result["status"], "MIGRATED")
        self.assertTrue(result["plain_kept"])
        self.assertTrue(self.db.is_file())
        self.assertGreaterEqual(result["rows"]["matters"], 1)

    @NEEDS_BINDING
    def test_snapshot_restore_test_and_bad_snapshot_removed(self):
        target = self.home / "vault.sqlite3"
        vault.migrate_plain_to_vault(self.db, target, "a long made-up passphrase")
        snap = self.home / "snap.sqlite3"
        manifest = backup.write_encrypted_backup(target, "a long made-up passphrase", snap)
        self.assertEqual(manifest["status"], "SNAPSHOT_OK")
        self.assertEqual(manifest["restore_test"], "PASS")
        bad = vault.restore_test_snapshot(snap, "a different wrong passphrase", manifest)
        self.assertEqual(bad["status"], "FAIL")

    @NEEDS_BINDING
    def test_session_locks_after_idle(self):
        target = self.home / "vault.sqlite3"
        vault.migrate_plain_to_vault(self.db, target, "a long made-up passphrase")
        session = vault.VaultSession(target, "a long made-up passphrase", idle_seconds=0)
        with self.assertRaises(vault.VaultError):
            session.connection()
        self.assertTrue(session.locked)


if __name__ == "__main__":
    print("Canary check: B22 vault -> locked")
    unittest.main(verbosity=2)
