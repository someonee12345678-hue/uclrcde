"""Synthetic offline tests for Batch UAF-1 (independent restore search probe).

Made-up data only, in temporary folders and memory. No network. Run from code/ with
python3 test_uclrcde_p0_audit_fix.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_p0_audit_fix as fix
import uclrcde_p0_search as p0

MATTER = "MATTER-SYNTH-0001"
DOC_ID = "DOC-SYNTH-1"
DOC_TEXT = "Synthetic order.\nJane Roe paid the made-up deposit.\nThe hearing is adjourned."
DOC_HASH = hashlib.sha256(DOC_TEXT.encode("utf-8")).hexdigest()
QUERY = "made-up deposit"
NOW = "2026-11-18T10:00:00-08:00"


class UclrcdeBatchUAF1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: UAF1 = AUDITED -> correction")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_uaf1_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, DOC_ID, "Made-up order", DOC_TEXT, "ORDER")
        self.live = core.open_uclrcde_db(self.db)
        self.addCleanup(self.live.close)

    def tearDown(self):
        self.temp.cleanup()

    def empty_conn(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        return conn

    def probe(self):
        result = fix.build_restore_probe(MATTER, DOC_ID, QUERY, DOC_HASH)
        self.assertEqual(result["status"], "OK", result)
        return result["probe"]

    def evidence(self, **changes):
        row = {"stage": "pre_restore", "case_id": MATTER, "doc_id": DOC_ID, "sha256": DOC_HASH}
        row.update(changes)
        return row

    def snapshot(self):
        dest = self.empty_conn()
        result = p0.build_p0_sqlite_snapshot(self.live, dest, "SNAP-SYNTH-1", NOW)
        self.assertEqual(result["status"], "OK", result)
        return dest, result["manifest"]

    def test_uaf1_01_normal(self):
        result = fix.build_restore_probe(MATTER, DOC_ID, QUERY, DOC_HASH)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["operation"], "probe")
        self.assertEqual(result["probe"], {"case_id": MATTER, "doc_id": DOC_ID, "query": QUERY, "expected_sha256": DOC_HASH})

    def test_uaf1_01_bad_input(self):
        self.assertEqual(fix.build_restore_probe(MATTER, DOC_ID, QUERY, None)["status"], "BLOCKED")
        self.assertEqual(fix.build_restore_probe(MATTER, DOC_ID, QUERY, DOC_HASH.upper())["status"], "BLOCKED")
        self.assertEqual(fix.build_restore_probe("MATTER-0001", DOC_ID, QUERY, DOC_HASH)["status"], "BLOCKED")
        self.assertEqual(fix.build_restore_probe(MATTER, DOC_ID, "", DOC_HASH)["status"], "BLOCKED")
        self.assertEqual(fix.build_restore_probe(MATTER, DOC_ID, "two\nlines", DOC_HASH)["status"], "BLOCKED")
        self.assertEqual(fix.build_restore_probe(MATTER, "bad id!", QUERY, DOC_HASH)["status"], "BLOCKED")

    def test_uaf1_02_normal(self):
        row = self.live.execute("SELECT case_id, doc_id, sha256 FROM source_documents").fetchone()
        evidence = self.evidence(case_id=row[0], doc_id=row[1], sha256=row[2])
        result = fix.check_restore_fixture_input(self.probe(), evidence)
        self.assertEqual(result, {"status": "OK", "operation": "probe_binding"})

    def test_uaf1_02_bad_input(self):
        self.assertEqual(fix.check_restore_fixture_input(self.probe(), self.evidence(stage="post_restore"))["status"], "BLOCKED")
        self.assertEqual(fix.check_restore_fixture_input(self.probe(), self.evidence(sha256="0" * 64))["status"], "BLOCKED")
        self.assertEqual(fix.check_restore_fixture_input(self.probe(), "nope")["status"], "BLOCKED")
        self.assertEqual(fix.check_restore_fixture_input("nope", self.evidence())["status"], "BLOCKED")

    def test_uaf1_03_normal(self):
        snap, manifest = self.snapshot()
        restored = self.empty_conn()
        self.assertEqual(p0.check_p0_sqlite_restore(snap, restored, manifest)["status"], "OK")
        result = fix.check_expected_restore_hit(restored, self.probe())
        self.assertEqual(result, {"status": "OK", "operation": "restore_probe", "hit": True})

    def test_uaf1_03_bad_input(self):
        snap, manifest = self.snapshot()
        restored = self.empty_conn()
        p0.check_p0_sqlite_restore(snap, restored, manifest)
        other = fix.build_restore_probe(MATTER, "DOC-SYNTH-2", QUERY, DOC_HASH)["probe"]
        self.assertEqual(fix.check_expected_restore_hit(restored, other)["status"], "BLOCKED")
        wrong_hash = fix.build_restore_probe(MATTER, DOC_ID, QUERY, "1" * 64)["probe"]
        self.assertEqual(fix.check_expected_restore_hit(restored, wrong_hash)["status"], "BLOCKED")
        self.assertEqual(fix.check_expected_restore_hit("not a connection", self.probe())["status"], "BLOCKED")
        self.assertEqual(fix.check_expected_restore_hit(self.empty_conn(), self.probe())["status"], "BLOCKED")

    def test_uaf1_04_normal(self):
        snap, manifest = self.snapshot()
        restored = self.empty_conn()
        result = fix.build_checked_restore(snap, restored, manifest, self.probe(), self.evidence())
        self.assertEqual(result["status"], "OK", result)
        self.assertEqual(result["operation"], "restore")
        self.assertEqual(result["evidence_kind"], "fixture")
        self.assertIs(result["live_proof"], False)
        self.assertTrue(result["probe_hit"])
        self.assertEqual(result["restored_digests"]["tables"], manifest["tables"])

    def test_uaf1_04_bad_input(self):
        snap, manifest = self.snapshot()
        occupied = self.empty_conn()
        occupied.execute("CREATE TABLE keep_me (x)")
        occupied.execute("INSERT INTO keep_me VALUES (1)")
        result = fix.build_checked_restore(snap, occupied, manifest, self.probe(), self.evidence())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(occupied.execute("SELECT x FROM keep_me").fetchall(), [(1,)])
        self.assertEqual(occupied.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0], 1)
        post = fix.build_checked_restore(snap, self.empty_conn(), manifest, self.probe(), self.evidence(stage="post_restore"))
        self.assertEqual(post["status"], "BLOCKED")
        self.assertEqual(post["operation"], "probe_binding")

    def test_uaf1_05_normal(self):
        snap, manifest = self.snapshot()
        result = fix.build_checked_restore(snap, self.empty_conn(), manifest, self.probe(), self.evidence())
        receipt = fix.build_restore_audit_status(result, "RUN-SYNTH-7")
        self.assertEqual(receipt["status"], "OK", receipt)
        self.assertEqual(receipt["device_acceptance"], "NOT_CHECKED")
        self.assertEqual(receipt["receipt"], {"public_run_id": "RUN-SYNTH-7", "operation": "restore", "outcome": "success"})
        text = fix._canonical(receipt)
        for private in (MATTER, DOC_ID, "deposit", "made-up", DOC_HASH):
            self.assertNotIn(private, text)

    def test_uaf1_05_bad_input(self):
        snap, manifest = self.snapshot()
        result = fix.build_checked_restore(snap, self.empty_conn(), manifest, self.probe(), self.evidence())
        self.assertEqual(fix.build_restore_audit_status(result, "RUN-MATTER-SYNTH-0001")["status"], "BLOCKED")
        self.assertEqual(fix.build_restore_audit_status("nope", "RUN-SYNTH-7")["status"], "BLOCKED")
        self.assertNotIn("device_acceptance", fix.build_restore_audit_status(result, "bad id!"))


if __name__ == "__main__":
    unittest.main()
