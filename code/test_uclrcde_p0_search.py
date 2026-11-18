"""Synthetic offline tests for Phase 0 local search and snapshots (Batch P0-6).

Made-up data only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_p0_search.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_p0_search as p0

MATTER = "MATTER-SYNTH-0001"
OTHER_MATTER = "MATTER-SYNTH-0002"
DOC_ID = "DOC-SYNTH-1"
DOC_TEXT = "Synthetic order.\nJane Roe paid the made-up deposit.\nThe hearing is adjourned."
NOW = "2026-11-18T10:00:00-08:00"


class UclrcdeBatchP06Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: SEARCH = LOCAL -> source")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_p06_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")
        core.init_uclrcde_db_and_register_matter(self.db, OTHER_MATTER, "Jane Roe v. Rick Roe (made-up)", "BC", "Supreme Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, DOC_ID, "Made-up order", DOC_TEXT, "ORDER")
        self.live = core.open_uclrcde_db(self.db)
        self.addCleanup(self.live.close)

    def tearDown(self):
        self.temp.cleanup()

    def empty_conn(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        return conn

    def snapshot(self):
        dest = self.empty_conn()
        result = p0.build_p0_sqlite_snapshot(self.live, dest, "SNAP-SYNTH-1", NOW)
        self.assertEqual(result["status"], "OK", result)
        return dest, result["manifest"]

    # P0-6-01
    def test_p0_6_01_accepts_existing_fts(self):
        result = p0.check_p0_search_capability(self.live)
        self.assertEqual(result["status"], "OK")
        self.assertTrue(result["available"])
        self.assertEqual(result["sqlite_version"], sqlite3.sqlite_version)

    def test_p0_6_01_reports_missing_capability(self):
        bare = self.empty_conn()
        result = p0.check_p0_search_capability(bare)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["available"])
        self.assertIn("source_documents", result["reason"])
        plain = self.empty_conn()
        plain.executescript(
            "CREATE TABLE source_documents (doc_id, case_id, title, source_type, raw_text, sha256, locked_at);"
            "CREATE TABLE source_documents_fts (doc_id, case_id, body);"
        )
        again = p0.check_p0_search_capability(plain)
        self.assertEqual(again["status"], "BLOCKED")
        self.assertIn("FTS5", again["reason"])
        self.assertEqual(p0.check_p0_search_capability("not a connection")["status"], "BLOCKED")

    # P0-6-02
    def test_p0_6_02_returns_exact_local_hits(self):
        result = p0.build_p0_local_search(self.db, MATTER, "made-up deposit")
        self.assertEqual(result["status"], "OK")
        self.assertEqual(len(result["hits"]), 1)
        hit = result["hits"][0]
        self.assertEqual(hit["doc_id"], DOC_ID)
        self.assertEqual(hit["sha256"], core._sha256_text(DOC_TEXT))
        self.assertEqual(hit["excerpt"], "Jane Roe paid the made-up deposit.")
        self.assertIn(hit["excerpt"], DOC_TEXT)
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(p0.build_p0_local_search(self.db, MATTER, "no such phrase")["hits"], [])

    def test_p0_6_02_blocks_cross_case_or_tampered_source(self):
        self.assertEqual(p0.build_p0_local_search(self.db, OTHER_MATTER, "deposit")["hits"], [])
        for bad in [{"case_id": "MATTER-SYNTH-9999", "words": "deposit"}, {"case_id": MATTER, "words": "  "}]:
            with self.subTest(bad=bad):
                self.assertEqual(p0.build_p0_local_search(self.db, bad["case_id"], bad["words"])["status"], "BLOCKED")
        for limit in [0, 101, -1, 2.5, "5", True, None]:
            with self.subTest(limit=limit):
                self.assertEqual(p0.build_p0_local_search(self.db, MATTER, "deposit", limit)["status"], "BLOCKED")
        with self.live:
            self.live.execute("UPDATE source_documents SET raw_text = ? WHERE doc_id = ?", (DOC_TEXT + " Altered.", DOC_ID))
        tampered = p0.build_p0_local_search(self.db, MATTER, "deposit")
        self.assertEqual(tampered["status"], "BLOCKED")
        self.assertIn("SHA-256", tampered["reason"])
        self.assertNotIn("hits", tampered)

    # P0-6-03
    def test_p0_6_03_backs_up_live_wal_content(self):
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "DOC-SYNTH-2", "Second", "Another made-up line.", "ORDER")
        wal = Path(str(self.db) + "-wal")
        self.assertTrue(wal.exists() and wal.stat().st_size > 0, "test needs content still in the WAL")
        dest, manifest = self.snapshot()
        count = dest.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0]
        self.assertEqual(count, 2)
        self.assertEqual(manifest["manifest_id"], "SNAP-SYNTH-1")
        self.assertEqual(manifest["created_at"], NOW)
        self.assertEqual(manifest["tables"]["source_documents"]["rows"], 2)
        json.dumps(manifest)

    def test_p0_6_03_refuses_existing_or_self_destination(self):
        self.assertIn("source", p0.build_p0_sqlite_snapshot(self.live, self.live, "SNAP-1", NOW)["reason"])
        same_file = sqlite3.connect(str(self.db))
        self.addCleanup(same_file.close)
        self.assertEqual(p0.build_p0_sqlite_snapshot(self.live, same_file, "SNAP-1", NOW)["status"], "BLOCKED")
        occupied = self.empty_conn()
        occupied.execute("CREATE TABLE keep_me (x)")
        result = p0.build_p0_sqlite_snapshot(self.live, occupied, "SNAP-1", NOW)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual([r[0] for r in occupied.execute("SELECT name FROM sqlite_master")], ["keep_me"])
        for manifest_id, when in [("", NOW), ("SNAP-1", "2026-11-18T10:00:00"), ("SNAP-1", "yesterday")]:
            with self.subTest(manifest_id=manifest_id, when=when):
                self.assertEqual(p0.build_p0_sqlite_snapshot(self.live, self.empty_conn(), manifest_id, when)["status"], "BLOCKED")

    # P0-6-04
    def test_p0_6_04_restores_and_searches(self):
        snap, manifest = self.snapshot()
        restored = self.empty_conn()
        result = p0.check_p0_sqlite_restore(snap, restored, manifest)
        self.assertEqual(result["status"], "OK", result)
        self.assertEqual(result["search_proof"], {"doc_id": DOC_ID, "hit": True})
        self.assertEqual(result["restored_digests"]["tables"]["source_documents"], manifest["tables"]["source_documents"])
        text = restored.execute("SELECT raw_text FROM source_documents WHERE doc_id = ?", (DOC_ID,)).fetchone()[0]
        self.assertEqual(text, DOC_TEXT)

    def test_p0_6_04_blocks_bad_manifest_or_existing_target(self):
        snap, manifest = self.snapshot()
        forged = json.loads(json.dumps(manifest))
        forged["tables"]["source_documents"]["rows"] = 99
        self.assertEqual(p0.check_p0_sqlite_restore(snap, self.empty_conn(), forged)["status"], "BLOCKED")
        self.assertEqual(p0.check_p0_sqlite_restore(snap, self.empty_conn(), "nope")["status"], "BLOCKED")
        occupied = self.empty_conn()
        occupied.execute("CREATE TABLE keep_me (x)")
        self.assertEqual(p0.check_p0_sqlite_restore(snap, occupied, manifest)["status"], "BLOCKED")
        self.assertEqual(p0.check_p0_sqlite_restore(snap, snap, manifest)["status"], "BLOCKED")
        with snap:
            snap.execute("UPDATE source_documents SET title = 'Changed'")
        changed = p0.check_p0_sqlite_restore(snap, self.empty_conn(), manifest)
        self.assertEqual(changed["status"], "BLOCKED")
        self.assertIn("manifest", changed["reason"])
        empty_snap = self.empty_conn()
        empty_snap.executescript(core._SCHEMA)
        empty_manifest = p0.build_p0_sqlite_snapshot(empty_snap, self.empty_conn(), "SNAP-EMPTY", NOW)["manifest"]
        self.assertEqual(p0.check_p0_sqlite_restore(empty_snap, self.empty_conn(), empty_manifest)["status"], "BLOCKED")

    # P0-6-05
    def test_p0_6_05_emits_minimal_public_status(self):
        full = p0.build_p0_local_search(self.db, MATTER, "made-up deposit")
        local = p0.build_p0_search_control_receipt(full, "127.0.0.1", "RUN-0001")
        self.assertEqual(local["result"]["hits"][0]["excerpt"], "Jane Roe paid the made-up deposit.")
        server = p0.build_p0_search_control_receipt(full, "server-control", "RUN-0001")
        self.assertEqual(server["receipt"], {"public_run_id": "RUN-0001", "operation": "search", "outcome": "success"})
        blob = json.dumps(server)
        for private in [MATTER, DOC_ID, "deposit", "Jane", "sha256", core._sha256_text(DOC_TEXT)]:
            self.assertNotIn(private, blob)
        blocked = p0.build_p0_local_search(self.db, MATTER, "")
        self.assertEqual(p0.build_p0_search_control_receipt(blocked, "server-control", "RUN-0002")["receipt"]["outcome"], "blocked")

    def test_p0_6_05_blocks_private_export(self):
        full = p0.build_p0_local_search(self.db, MATTER, "made-up deposit")
        for destination in ["https://example.com", "192.168.0.5", "", None, "SERVER-CONTROL"]:
            with self.subTest(destination=destination):
                refused = p0.build_p0_search_control_receipt(full, destination, "RUN-0001")
                self.assertEqual(refused["status"], "BLOCKED")
                self.assertNotIn("result", refused)
        for run_id in [DOC_ID, "x " + MATTER, "", "run/../id", "a" * 65, 5, "made-up deposit"]:
            with self.subTest(run_id=run_id):
                self.assertEqual(p0.build_p0_search_control_receipt(full, "server-control", run_id)["status"], "BLOCKED")
        self.assertEqual(p0.build_p0_search_control_receipt({"status": "OK"}, "127.0.0.1", "RUN-1")["status"], "BLOCKED")
        self.assertEqual(p0.build_p0_search_control_receipt("text", "127.0.0.1", "RUN-1")["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
