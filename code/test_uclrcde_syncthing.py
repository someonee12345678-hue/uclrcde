"""Synthetic offline tests for B22 Syncthing backup (apccs #594).

Made-up data only. The publish gate is tested with injected snapshot
makers/testers (the real ones need the SQLCipher binding, covered by
test_uclrcde_vault.py where a binding exists); the config, audit, stale
warning and script dry runs run for real on a fake HOME.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_syncthing as sync

CODE_DIR = Path(__file__).resolve().parent
SCRIPT = CODE_DIR.parent / "phone" / "syncthing_backup.sh"
MATTER = "MATTER-SYNTH-0001"
AT = "2099-01-05T12:00:00Z"


def good_maker(db_path, passphrase, path):
    Path(path).write_bytes(b"ciphertext-bytes")
    return {"status": "SNAPSHOT_OK", "rows": {"t": 1}, "fingerprints": {"d": "x"}, "chain_head": "H1"}


def pass_tester(path, passphrase, manifest):
    return {"status": "PASS"}


class UclrcdeB22SyncthingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: SYNCTHING_B22 = RESTORE_FIRST -> gavel")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_sync_")
        self.ws = Path(self.temp.name) / "ws"
        self.ws.mkdir()
        self.db = self.ws / "uclrcde.sqlite3"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")

    def tearDown(self):
        self.temp.cleanup()

    # -- the publish gate --------------------------------------------------
    def test_good_snapshot_is_published_with_manifest(self):
        result = sync.publish_snapshot(self.db, "pw", self.ws, at=AT,
                                       maker=good_maker, tester=pass_tester)
        self.assertEqual(result["status"], "PUBLISHED")
        shared = sync.shared_dir(self.ws)
        self.assertEqual(len(list(shared.glob("snapshot-*.db"))), 1)
        entries = sync.read_manifest(self.ws)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["chain_head"], "H1")
        self.assertEqual(entries[0]["row_counts"], {"t": 1})
        self.assertEqual(len(entries[0]["sha256"]), 64)

    def test_corrupted_snapshot_fails_and_stays_out(self):
        def corrupt_tester(path, passphrase, manifest):
            return {"status": "FAIL", "why": "integrity_check said: database disk image is malformed"}
        result = sync.publish_snapshot(self.db, "pw", self.ws, at=AT,
                                       maker=good_maker, tester=corrupt_tester)
        self.assertEqual(result["status"], "RESTORE_FAILED")
        self.assertEqual(list(sync.shared_dir(self.ws).glob("snapshot-*.db")), [])
        self.assertTrue(list(sync.staging_dir(self.ws).glob("*.BAD")))
        self.assertEqual(sync.read_manifest(self.ws), [])

    def test_wrong_key_fails_the_restore_test(self):
        def wrong_key_tester(path, passphrase, manifest):
            return {"status": "FAIL", "why": "file is not a database"}
        result = sync.publish_snapshot(self.db, "wrong", self.ws, at=AT,
                                       maker=good_maker, tester=wrong_key_tester)
        self.assertEqual(result["status"], "RESTORE_FAILED")
        self.assertEqual(sync.read_manifest(self.ws), [])

    def test_row_count_and_fingerprint_mismatch_each_fail(self):
        for why in ("Row counts do not match the manifest.",
                    "Locked-original fingerprints do not match the manifest."):
            result = sync.publish_snapshot(
                self.db, "pw", self.ws, at=AT, maker=good_maker,
                tester=lambda p, pw, m, why=why: {"status": "FAIL", "why": why})
            self.assertEqual(result["status"], "RESTORE_FAILED")
        self.assertEqual(sync.read_manifest(self.ws), [])

    def test_failed_snapshot_keeps_last_good_current(self):
        first = sync.publish_snapshot(self.db, "pw", self.ws, at=AT,
                                      maker=good_maker, tester=pass_tester)
        self.assertEqual(first["status"], "PUBLISHED")
        second = sync.publish_snapshot(self.db, "pw", self.ws, at="2099-01-06T12:00:00Z",
                                       maker=good_maker,
                                       tester=lambda p, pw, m: {"status": "FAIL", "why": "bad"})
        self.assertEqual(second["status"], "RESTORE_FAILED")
        entries = sync.read_manifest(self.ws)
        self.assertEqual(len(entries), 1)
        self.assertEqual(sync.stale_warning(self.ws, "2099-01-06")["stale"], False)

    def test_snapshot_failure_is_reported_not_faked(self):
        def no_binding(db_path, passphrase, path):
            raise RuntimeError("no SQLCipher binding: pkg install sqlcipher && pip install sqlcipher3")
        result = sync.publish_snapshot(self.db, "pw", self.ws, at=AT, maker=no_binding)
        self.assertEqual(result["status"], "SNAPSHOT_FAILED")
        self.assertIn("sqlcipher3", result["reason"])

    # -- audit + stale ------------------------------------------------------
    def test_audit_refuses_a_plain_database_in_the_shared_folder(self):
        shared = sync.shared_dir(self.ws)
        shared.mkdir(parents=True, exist_ok=True)
        plain = shared / "live.db"
        conn = sqlite3.connect(plain)
        conn.execute("CREATE TABLE t (x)")
        conn.close()
        problems = sync.audit_shared_folder(self.ws)
        self.assertTrue(any("PLAIN" in problem for problem in problems))
        (shared / "uclrcde.sqlite3-wal").write_bytes(b"x")
        problems = sync.audit_shared_folder(self.ws)
        self.assertTrue(any("sidecar" in problem for problem in problems))

    def test_stale_warning_after_seven_days(self):
        self.assertTrue(sync.stale_warning(self.ws, "2099-01-05")["stale"])
        sync.publish_snapshot(self.db, "pw", self.ws, at=AT, maker=good_maker, tester=pass_tester)
        self.assertFalse(sync.stale_warning(self.ws, "2099-01-12")["stale"])
        self.assertTrue(sync.stale_warning(self.ws, "2099-01-13")["stale"])

    # -- config -------------------------------------------------------------
    def test_config_privacy_flags_and_only_one_folder(self):
        xml = sync.syncthing_config_xml(self.ws, "DEVICE-OWN", "DEVICE-PEER", "100.64.0.2:22000")
        for flag in ("<globalAnnounceEnabled>false</globalAnnounceEnabled>",
                     "<relaysEnabled>false</relaysEnabled>",
                     "<natEnabled>false</natEnabled>",
                     "<urAccepted>-1</urAccepted>",
                     "<address>127.0.0.1:8384</address>",
                     'type="sendonly"'):
            self.assertIn(flag, xml)
        self.assertEqual(xml.count("<folder "), 1)
        self.assertIn("backups_shared", xml)
        self.assertNotIn("uclrcde.sqlite3", xml.replace("backups_shared", ""))

    # -- script dry runs ------------------------------------------------------
    def run_script(self, *args):
        fakebin = Path(self.temp.name) / "bin"
        fakebin.mkdir(exist_ok=True)
        for name in ("syncthing", "pkg", "pkill"):
            tool = fakebin / name
            tool.write_text("#!/bin/sh\nexit 0\n")
            tool.chmod(0o755)
        env = {**os.environ, "HOME": str(Path(self.temp.name) / "home"),
               "PATH": f"{fakebin}:{os.environ['PATH']}",
               "UCLRCDE_DATA_DIR": str(self.ws), "UCLRCDE_CODE_DIR": str(CODE_DIR),
               "UCLRCDE_DRY_RUN": "1"}
        return subprocess.run(["bash", str(SCRIPT), *args], env=env,
                              capture_output=True, text=True, timeout=60)

    def test_script_dry_run_start_and_stop(self):
        if not SCRIPT.exists():
            raise unittest.SkipTest("phone/ scripts are not present in this copy (clean-copy proof)")
        started = self.run_script("start")
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        self.assertIn("DRY-RUN", started.stdout)
        stopped = self.run_script("stop")
        self.assertIn("DRY-RUN", stopped.stdout)


if __name__ == "__main__":
    unittest.main()
