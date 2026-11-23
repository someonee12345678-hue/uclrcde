"""Synthetic offline tests for database management (Batch DM-1).

Made-up matters, people and documents only, in temporary folders. No network. Run
from code/ with python3 test_uclrcde_database.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_database as database

MATTER = "MATTER-SYNTH-0001"
OTHER = "MATTER-SYNTH-0002"
AT = "2026-11-23T10:00:00-08:00"
CREATE_NOTES = (
    "CREATE TABLE IF NOT EXISTS dm_example_notes"
    "(note_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, body TEXT NOT NULL);"
)
VERIFY_NOTES = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dm_example_notes'"


def _change(change_id: str, requires: list, deploy: str, verify: str, note: str = "made-up change") -> dict:
    """One made-up change. Inputs: its fields. Outputs: a dict. Errors: none."""
    return {"change_id": change_id, "requires": requires, "deploy_sql": deploy, "verify_sql": verify, "note": note}


def _notes_change() -> dict:
    """The made-up notes table change. Inputs: none. Outputs: a dict. Errors: none."""
    return _change("example_notes", [], CREATE_NOTES, VERIFY_NOTES)


def _index_change() -> dict:
    """The made-up notes index change. Inputs: none. Outputs: a dict. Errors: none."""
    return _change(
        "example_notes_index", ["example_notes"],
        "CREATE INDEX IF NOT EXISTS dm_example_notes_case ON dm_example_notes(case_id);",
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'dm_example_notes_case'",
    )


def _plan_json(changes: list | None = None, plan_id: str = "PLAN-SYNTH-1") -> str:
    """A made-up plan as JSON text. Inputs: changes and a plan id. Outputs: text. Errors: none."""
    return json.dumps({"plan_id": plan_id, "changes": changes if changes is not None else [_notes_change(), _index_change()]})


def _log_change(**changes) -> dict:
    """A made-up data change. Inputs: field changes. Outputs: a dict. Errors: none."""
    built = {
        "case_id": MATTER, "table": "docket_events", "row_key": "1", "action": "ADD",
        "by": "Jane Roe", "why": "made-up reason", "at": AT,
    }
    built.update(changes)
    return built


def _grant(person: str, role: str, granted_by: str, case_id: str = MATTER) -> dict:
    """A made-up role grant. Inputs: the fields. Outputs: a dict. Errors: none."""
    return {"case_id": case_id, "person": person, "role": role, "granted_by": granted_by, "at": AT}


class UclrcdeBatchDM1Tests(unittest.TestCase):
    """Tests for instructions DM-1-01 to DM-1-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: CHANGE = VERIFIED -> registrar")

    def setUp(self) -> None:
        """Make a temporary database with one made-up matter. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_dm1_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _tables(self) -> set:
        """Names of the tables now in the database. Inputs: none. Outputs: a set. Errors: none."""
        conn = sqlite3.connect(self.db)
        try:
            return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            conn.close()

    def _count(self, table: str) -> int:
        """The number of rows in a table. Inputs: a table name. Outputs: a number. Errors: none."""
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    def test_dm1_01_reads_a_two_change_plan(self) -> None:
        """A two-change plan is read with statements and hashes. Inputs: none. Outputs: none. Errors: none."""
        plan = database.load_migration_plan(_plan_json())
        self.assertEqual([item["change_id"] for item in plan["changes"]], ["example_notes", "example_notes_index"])
        self.assertEqual(len(plan["changes"][0]["statements"]), 1)
        self.assertEqual(len(plan["changes"][1]["statements"]), 1)
        self.assertEqual(plan["changes"][0]["deploy_sha256"], database._sha(CREATE_NOTES))
        self.assertEqual(len(plan["plan_sha256"]), 64)
        self.assertEqual(plan, database.load_migration_plan(_plan_json()))
        two = _change("two_tables", [], CREATE_NOTES + "\nCREATE TABLE IF NOT EXISTS dm_example_tags(tag_id INTEGER PRIMARY KEY);", VERIFY_NOTES)
        self.assertEqual(len(database.load_migration_plan(_plan_json([two]))["changes"][0]["statements"]), 2)

    def test_dm1_01_refuses_unsafe_or_tangled_plans(self) -> None:
        """Unsafe or tangled plans are refused with DM_BAD_PLAN. Inputs: none. Outputs: none. Errors: none."""
        insert = _change("adds_row", [], "INSERT INTO dm_example_notes (note_id, case_id, body) VALUES (1, 'MATTER-SYNTH-0001', 'made-up');", VERIFY_NOTES)
        replace_word = _change(
            "flags", [], "CREATE TABLE IF NOT EXISTS dm_example_flags(flag TEXT DEFAULT 'REPLACE');", VERIFY_NOTES
        )
        pragma_verify = _change("looks", [], CREATE_NOTES, "PRAGMA table_info(matters)")
        later = _change("first", ["second"], CREATE_NOTES, VERIFY_NOTES)
        twice = [_notes_change(), _notes_change()]
        two_selects = _change("many", [], CREATE_NOTES, "SELECT 1; SELECT 2;")
        for changes in ([insert], [replace_word], [pragma_verify], [later, _change("second", [], CREATE_NOTES, VERIFY_NOTES)], twice, [two_selects]):
            with self.subTest(change=changes[0]["change_id"]):
                with self.assertRaisesRegex(ValueError, "^DM_BAD_PLAN"):
                    database.load_migration_plan(_plan_json(changes))
        for text in ("not json", "[]", json.dumps({"plan_id": "bad id!", "changes": [_notes_change()]}), _plan_json([])):
            with self.assertRaisesRegex(ValueError, "^DM_BAD_PLAN"):
                database.load_migration_plan(text)
        with self.assertRaisesRegex(ValueError, "^DM_BAD_PLAN"):
            database.load_migration_plan(_plan_json([dict(_notes_change(), extra="x")]))

    def test_dm1_02_deploys_once_then_skips(self) -> None:
        """A plan deploys once and is skipped the second time. Inputs: none. Outputs: none. Errors: none."""
        plan = database.load_migration_plan(_plan_json())
        first = database.deploy_migration_plan(self.db, plan, AT)
        self.assertEqual([item["result"] for item in first["results"]], ["VERIFIED", "VERIFIED"])
        self.assertEqual((first["deployed"], first["stopped_at"]), (2, None))
        self.assertEqual(first["results"][0]["verify_rows"], 1)
        self.assertIn("dm_example_notes", self._tables())
        second = database.deploy_migration_plan(self.db, plan, AT)
        self.assertEqual([item["result"] for item in second["results"]], ["SKIPPED", "SKIPPED"])
        self.assertEqual(second["deployed"], 0)
        self.assertEqual(self._count("dm_deployed_changes"), 2)

    def test_dm1_02_rolls_back_a_failed_change_and_refuses_rework(self) -> None:
        """A failed change leaves nothing behind, and a deployed change is never edited. Inputs: none. Outputs: none. Errors: none."""
        failing = _change(
            "bad_check", [], "CREATE TABLE IF NOT EXISTS dm_example_bad(bad_id INTEGER PRIMARY KEY);",
            "SELECT 1 FROM sqlite_master WHERE name = 'not_there'",
        )
        after = _change("after_bad", ["bad_check"], "CREATE TABLE IF NOT EXISTS dm_example_after(after_id INTEGER PRIMARY KEY);", VERIFY_NOTES)
        plan = database.load_migration_plan(_plan_json([failing, after], "PLAN-SYNTH-2"))
        result = database.deploy_migration_plan(self.db, plan, AT)
        self.assertEqual([item["result"] for item in result["results"]], ["FAILED", "NOT_DEPLOYED"])
        self.assertEqual(result["stopped_at"], "bad_check")
        self.assertNotIn("dm_example_bad", self._tables())
        self.assertNotIn("dm_example_after", self._tables())
        self.assertEqual(self._count("dm_deployed_changes"), 1)
        again = database.deploy_migration_plan(self.db, plan, AT)
        self.assertEqual(again["results"][0]["result"], "FAILED")
        database.deploy_migration_plan(self.db, database.load_migration_plan(_plan_json([_notes_change()], "PLAN-SYNTH-3")), AT)
        reworked = dict(_notes_change(), deploy_sql=CREATE_NOTES.replace("body TEXT NOT NULL", "body TEXT NOT NULL, extra TEXT"))
        with self.assertRaisesRegex(ValueError, "^DM_CHANGE_REWORKED"):
            database.deploy_migration_plan(self.db, database.load_migration_plan(_plan_json([reworked], "PLAN-SYNTH-3")), AT)

    def test_dm1_02_refuses_bad_plans_and_times(self) -> None:
        """A tampered plan and a bad time are refused. Inputs: none. Outputs: none. Errors: none."""
        plan = database.load_migration_plan(_plan_json())
        tampered = copy.deepcopy(plan)
        tampered["changes"][0]["deploy_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "^DM_BAD_PLAN"):
            database.deploy_migration_plan(self.db, tampered, AT)
        with self.assertRaisesRegex(ValueError, "^DM_BAD_PLAN"):
            database.deploy_migration_plan(self.db, {"plan_id": "x"}, AT)
        with self.assertRaisesRegex(ValueError, "^DM_BAD_TIME"):
            database.deploy_migration_plan(self.db, plan, "2026-11-23T10:00")
        self.assertNotIn("dm_example_notes", self._tables())

    def test_dm1_03_chains_three_changes(self) -> None:
        """Three changes make a chain. Inputs: none. Outputs: none. Errors: none."""
        results = [database.record_data_change(self.db, _log_change(row_key=str(number))) for number in (1, 2, 3)]
        self.assertEqual([item["seq"] for item in results], [1, 2, 3])
        self.assertEqual(results[0]["prev_sha256"], "0" * 64)
        self.assertEqual(results[1]["prev_sha256"], results[0]["entry_sha256"])
        self.assertEqual(results[2]["prev_sha256"], results[1]["entry_sha256"])
        self.assertTrue(all(item["chain_ok"] for item in results))
        self.assertEqual(results[2]["chain_length"], 3)

    def test_dm1_03_refuses_a_broken_log_and_bad_changes(self) -> None:
        """A tampered log and bad changes are refused. Inputs: none. Outputs: none. Errors: none."""
        for number in (1, 2, 3):
            database.record_data_change(self.db, _log_change(row_key=str(number)))
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("UPDATE dm_change_log SET why = 'changed later' WHERE seq = 2")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaisesRegex(ValueError, "^DM_LOG_BROKEN.*seq 2"):
            database.record_data_change(self.db, _log_change(row_key="4"))
        self.assertEqual(self._count("dm_change_log"), 3)

    def test_dm1_03_refuses_bad_shapes(self) -> None:
        """Bad tables, actions, matters, shapes and times are refused. Inputs: none. Outputs: none. Errors: none."""
        for bad in (_log_change(table="no_such_table"), _log_change(action="DELETE"), _log_change(by=""), {"case_id": MATTER}):
            with self.assertRaisesRegex(ValueError, "^DM_BAD_CHANGE"):
                database.record_data_change(self.db, bad)
        with self.assertRaisesRegex(ValueError, "^DM_UNKNOWN_MATTER"):
            database.record_data_change(self.db, _log_change(case_id="MATTER-SYNTH-9999"))
        with self.assertRaisesRegex(ValueError, "^DM_BAD_TIME"):
            database.record_data_change(self.db, _log_change(at="yesterday"))
        self.assertEqual(self._count("dm_change_log"), 0)

    def test_dm1_04_grants_and_takes_back_roles(self) -> None:
        """Roles are granted and taken back, each in the log. Inputs: none. Outputs: none. Errors: none."""
        first = database.record_case_role(self.db, _grant("Jane Roe", "OWNER", "Jane Roe"))
        self.assertEqual(first["roles"], {"Jane Roe": "OWNER"})
        database.record_case_role(self.db, _grant("John Doe", "READER", "Jane Roe"))
        last = database.record_case_role(self.db, _grant("John Doe", "NONE", "Jane Roe"))
        self.assertEqual(last["roles"], {"Jane Roe": "OWNER", "John Doe": "NONE"})
        self.assertEqual(self._count("dm_change_log"), 3)
        self.assertEqual(self._count("dm_case_roles"), 3)
        conn = sqlite3.connect(self.db)
        try:
            row = conn.execute("SELECT row_key, why, by_person, at FROM dm_change_log WHERE seq = 2").fetchone()
        finally:
            conn.close()
        self.assertEqual(row, (f"{MATTER}:John Doe", "role READER for John Doe", "Jane Roe", AT))

    def test_dm1_04_refuses_grants_by_others_and_the_last_owner(self) -> None:
        """Grants by others, a first non-owner grant and the last owner are refused. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^DM_BAD_GRANT"):
            database.record_case_role(self.db, _grant("Jane Roe", "READER", "Jane Roe"))
        with self.assertRaisesRegex(ValueError, "^DM_BAD_GRANT"):
            database.record_case_role(self.db, _grant("Jane Roe", "OWNER", "John Doe"))
        database.record_case_role(self.db, _grant("Jane Roe", "OWNER", "Jane Roe"))
        with self.assertRaisesRegex(ValueError, "^DM_NOT_OWNER"):
            database.record_case_role(self.db, _grant("John Doe", "OWNER", "John Doe"))
        with self.assertRaisesRegex(ValueError, "^DM_LAST_OWNER"):
            database.record_case_role(self.db, _grant("Jane Roe", "READER", "Jane Roe"))
        with self.assertRaisesRegex(ValueError, "^DM_UNKNOWN_MATTER"):
            database.record_case_role(self.db, _grant("Jane Roe", "OWNER", "Jane Roe", "MATTER-SYNTH-9999"))
        with self.assertRaisesRegex(ValueError, "^DM_BAD_GRANT"):
            database.record_case_role(self.db, _grant("Jane Roe", "BOSS", "Jane Roe"))
        with self.assertRaisesRegex(ValueError, "^DM_BAD_TIME"):
            database.record_case_role(self.db, dict(_grant("Jane Roe", "OWNER", "Jane Roe"), at="soon"))
        database.record_case_role(self.db, _grant("John Doe", "OWNER", "Jane Roe"))
        done = database.record_case_role(self.db, _grant("Jane Roe", "READER", "Jane Roe"))
        self.assertEqual(done["roles"], {"Jane Roe": "READER", "John Doe": "OWNER"})

    def _two_cases(self) -> None:
        """Make two made-up matters with one locked document each and an owner for the first. Inputs: none. Outputs: none. Errors: none."""
        core.init_uclrcde_db_and_register_matter(self.db, OTHER, "Other made-up matter", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "DOC-SYNTH-1", "Made-up first", "First made-up text.", "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, OTHER, "DOC-SYNTH-2", "Made-up second", "Second made-up text.", "MADE_UP")
        database.record_case_role(self.db, _grant("Jane Roe", "OWNER", "Jane Roe"))

    def test_dm1_05_shows_only_this_cases_rows(self) -> None:
        """The view shows only this case's rows and logs the read. Inputs: none. Outputs: none. Errors: none."""
        self._two_cases()
        query = {"table": "source_documents", "columns": ["doc_id", "title"], "where": {}, "limit": 10}
        seen = database.run_read_only_view(self.db, MATTER, "Jane Roe", query, AT)
        self.assertEqual(seen["rows"], [{"doc_id": "DOC-SYNTH-1", "title": "Made-up first"}])
        self.assertEqual((seen["row_count"], seen["truncated"]), (1, False))
        conn = sqlite3.connect(self.db)
        try:
            entry = conn.execute("SELECT action, row_key, why, by_person, at FROM dm_change_log WHERE seq = ?", (seen["logged_seq"],)).fetchone()
        finally:
            conn.close()
        self.assertEqual(entry, ("READ", "source_documents:1", "read-only view by Jane Roe", "Jane Roe", AT))
        filtered = database.run_read_only_view(self.db, MATTER, "Jane Roe", dict(query, where={"doc_id": "DOC-SYNTH-2"}), AT)
        self.assertEqual(filtered["rows"], [])

    def test_dm1_05_truncates_at_the_limit(self) -> None:
        """More rows than the limit are cut and flagged. Inputs: none. Outputs: none. Errors: none."""
        self._two_cases()
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "DOC-SYNTH-3", "Made-up third", "Third made-up text.", "MADE_UP")
        query = {"table": "source_documents", "columns": ["doc_id"], "where": {}, "limit": 1}
        seen = database.run_read_only_view(self.db, MATTER, "Jane Roe", query, AT)
        self.assertEqual((seen["row_count"], seen["truncated"]), (1, True))

    def test_dm1_05_refuses_without_a_role_or_with_a_bad_query(self) -> None:
        """No role, a non-case table and a bad query are refused. Inputs: none. Outputs: none. Errors: none."""
        self._two_cases()
        database.record_case_role(self.db, _grant("John Doe", "READER", "Jane Roe"))
        database.record_case_role(self.db, _grant("John Doe", "NONE", "Jane Roe"))
        good = {"table": "source_documents", "columns": ["doc_id"], "where": {}, "limit": 5}
        with self.assertRaisesRegex(ValueError, "^DM_NO_ACCESS"):
            database.run_read_only_view(self.db, MATTER, "John Doe", good, AT)
        with self.assertRaisesRegex(ValueError, "^DM_NO_ACCESS"):
            database.run_read_only_view(self.db, MATTER, "Nobody Here", good, AT)
        with self.assertRaisesRegex(ValueError, "^DM_NOT_CASE_TABLE"):
            database.run_read_only_view(self.db, MATTER, "Jane Roe", dict(good, table="matters", columns=["matter_id"]), AT)
        with self.assertRaisesRegex(ValueError, "^DM_NOT_CASE_TABLE"):
            database.run_read_only_view(self.db, MATTER, "Jane Roe", dict(good, table="no_such_table"), AT)
        with self.assertRaisesRegex(ValueError, "^DM_BAD_QUERY"):
            database.run_read_only_view(self.db, MATTER, "Jane Roe", dict(good, columns=["secret_column"]), AT)
        with self.assertRaisesRegex(ValueError, "^DM_BAD_QUERY"):
            database.run_read_only_view(self.db, MATTER, "Jane Roe", dict(good, where={"secret_column": "x"}), AT)
        for query in (dict(good, limit=0), dict(good, limit=501), dict(good, limit=True), dict(good, columns=[]), {"table": "x"}):
            with self.assertRaisesRegex(ValueError, "^DM_BAD_QUERY"):
                database.run_read_only_view(self.db, MATTER, "Jane Roe", query, AT)
        with self.assertRaisesRegex(ValueError, "^DM_UNKNOWN_MATTER"):
            database.run_read_only_view(self.db, "MATTER-SYNTH-9999", "Jane Roe", good, AT)
        with self.assertRaisesRegex(ValueError, "^DM_BAD_TIME"):
            database.run_read_only_view(self.db, MATTER, "Jane Roe", good, "today")

    def test_dm1_05_authorizer_allows_only_reading(self) -> None:
        """The view's authorizer denies everything but reading. Inputs: none. Outputs: none. Errors: none."""
        allowed = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION)
        for action in allowed:
            self.assertEqual(database._read_only_authorizer(action, None, None, None, None), sqlite3.SQLITE_OK)
        for action in (
            sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE, sqlite3.SQLITE_DROP_TABLE,
            sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_PRAGMA, sqlite3.SQLITE_TRANSACTION,
        ):
            self.assertEqual(database._read_only_authorizer(action, None, None, None, None), sqlite3.SQLITE_DENY)
        conn = core.open_uclrcde_db(self.db)
        try:
            conn.set_authorizer(database._read_only_authorizer)
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("INSERT INTO matters(matter_id, title, jurisdiction, court_level, filing_role, registered_at) VALUES ('x','x','x','x','x','x')")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM matters").fetchone()[0], 1)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
