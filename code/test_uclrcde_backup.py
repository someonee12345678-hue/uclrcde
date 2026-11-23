"""Synthetic offline tests for the three checked copies and the case-file backup (Batch DM-2).

Made-up matters only, in temporary folders. The only existing folder read is this
repository's own ui/ folder, read only. No network. Run from code/ with
python3 test_uclrcde_backup.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_backup as backup
import uclrcde_core as core

MATTER = "MATTER-SYNTH-0001"
AT = "2026-11-23T10:00:00-08:00"
UI_FOLDER = str(Path(__file__).resolve().parents[1] / "ui")
THREE_PLACES = [
    {"place": "phone", "kind": "device", "label": "Phone"},
    {"place": "sd", "kind": "removable", "label": "SD card, blue"},
    {"place": "usb", "kind": "removable", "label": "USB stick, grey"},
]


def _settings(places: list | None = None, **more: object) -> dict:
    """Checked settings for made-up places. Inputs: optional places and extra settings. Outputs: a settings dict. Errors: none."""
    data: dict = {"places": THREE_PLACES if places is None else places}
    data.update(more)
    return backup.load_backup_settings(json.dumps(data))


def _regular_file_count(folder: str) -> int:
    """Count the regular files under a folder. Inputs: a folder. Outputs: a number. Errors: none."""
    return sum(1 for path in Path(folder).rglob("*") if path.is_file() and not path.is_symlink())


class UclrcdeBatchDM2Tests(unittest.TestCase):
    """Tests for instructions DM-2-01 to DM-2-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: COPIES = MATCHED -> archivist")

    def setUp(self) -> None:
        """Make a temporary folder for the record database. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_dm2_")
        self.root = Path(self.temp.name)
        self.db = str(self.root / "records" / "synthetic.db")
        self.settings = _settings()

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _empty_folder(self, name: str) -> str:
        """Make an empty temporary folder. Inputs: a name. Outputs: its path. Errors: none."""
        folder = self.root / name
        folder.mkdir()
        return str(folder)

    def _record_ui(self, place: str, at: str = AT) -> dict:
        """Fingerprint the repository's ui/ folder as a place. Inputs: a place and a time. Outputs: the result. Errors: none."""
        return backup.record_folder_fingerprints(self.db, place, UI_FOLDER, self.settings, at)

    def test_dm2_01_reads_places_and_defaults(self) -> None:
        """DM-2-01: places and defaults are read. Inputs: none. Outputs: none. Errors: none."""
        result = self.settings
        self.assertEqual([item["place"] for item in result["places"]], ["phone", "sd", "usb"])
        self.assertEqual(result["data_class"], "CASE_FILE")
        self.assertEqual(result["copies_wanted"], 3)
        self.assertEqual(result["reminder_days"], 30)
        self.assertEqual(result["match_check_days"], 365)
        self.assertIn("copies_wanted", result["defaults_used"])
        self.assertNotIn("places", result["defaults_used"])

    def test_dm2_01_refuses_cloud_for_case_files_and_bad_settings(self) -> None:
        """DM-2-01: cloud is refused for case files and bad settings are refused. Inputs: none. Outputs: none. Errors: none."""
        cloud = THREE_PLACES + [{"place": "drive", "kind": "cloud", "label": "Cloud drive"}]
        with self.assertRaisesRegex(ValueError, "^BK_CLOUD_REFUSED"):
            _settings(cloud)
        self.assertEqual(_settings(cloud, data_class="MADE_UP")["data_class"], "MADE_UP")
        no_device = [item for item in THREE_PLACES if item["kind"] != "device"]
        for bad in (
            {"places": no_device},
            {"places": THREE_PLACES, "copies_wanted": 4},
            {"places": THREE_PLACES, "copies": 3},
            {"places": THREE_PLACES, "copies_wanted": True},
            {"places": THREE_PLACES, "reminder_days": 0},
            {"places": THREE_PLACES + [THREE_PLACES[0]]},
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "^BK_BAD_SETTINGS"):
                    backup.load_backup_settings(json.dumps(bad))
        for text in ("not json", "[]", "{}"):
            with self.assertRaisesRegex(ValueError, "^BK_BAD_SETTINGS"):
                backup.load_backup_settings(text)

    def test_dm2_02_fingerprints_a_folder_twice_the_same(self) -> None:
        """DM-2-02: the same folder gives the same manifest twice. Inputs: none. Outputs: none. Errors: none."""
        first = self._record_ui("phone")
        second = self._record_ui("phone")
        self.assertEqual(first["manifest_sha256"], second["manifest_sha256"])
        self.assertEqual(first["file_count"], _regular_file_count(UI_FOLDER))
        self.assertGreater(first["file_count"], 0)
        self.assertEqual(first["skipped"], [])
        self.assertNotEqual(first["manifest_id"], second["manifest_id"])
        conn = sqlite3.connect(self.db)
        try:
            files = json.loads(conn.execute("SELECT files_json FROM bk_manifests WHERE manifest_id = ?", (first["manifest_id"],)).fetchone()[0])
        finally:
            conn.close()
        self.assertEqual([item["path"] for item in files], sorted(item["path"] for item in files))
        self.assertTrue(all(len(item["sha256"]) == 64 for item in files))

    def test_dm2_02_lists_live_database_parts_and_refuses_bad_folders(self) -> None:
        """DM-2-02: live database parts are listed and bad folders refused. Inputs: none. Outputs: none. Errors: none."""
        folder = self._empty_folder("case")
        live = core.open_uclrcde_db(str(Path(folder) / "matter.db"))
        try:
            result = backup.record_folder_fingerprints(self.db, "phone", folder, self.settings, AT)
            parts = [item["path"] for item in result["live_database_parts"]]
            self.assertIn("matter.db-wal", parts)
            self.assertIn("P0-6", result["live_database_parts"][0]["line"])
            self.assertNotIn("matter.db-wal", [item["path"] for item in json.loads(self._files_json(result["manifest_id"]))])
        finally:
            live.close()
        with self.assertRaisesRegex(ValueError, "^BK_BAD_FOLDER"):
            backup.record_folder_fingerprints(self.db, "phone", str(self.root / "missing"), self.settings, AT)
        with self.assertRaisesRegex(ValueError, "^BK_DB_INSIDE_FOLDER"):
            backup.record_folder_fingerprints(str(Path(folder) / "records.db"), "phone", folder, self.settings, AT)
        with self.assertRaisesRegex(ValueError, "^BK_BAD_PLACE"):
            backup.record_folder_fingerprints(self.db, "nowhere", folder, self.settings, AT)
        with self.assertRaisesRegex(ValueError, "^BK_BAD_TIME"):
            backup.record_folder_fingerprints(self.db, "phone", folder, self.settings, "2026-11-23T10:00:00")
        with self.assertRaisesRegex(ValueError, "^BK_TOO_MANY_FILES"):
            backup.record_folder_fingerprints(self.db, "phone", UI_FOLDER, _settings(max_files=1), AT)
        small = backup.record_folder_fingerprints(self.db, "phone", UI_FOLDER, _settings(max_file_bytes=10), AT)
        self.assertTrue(all(item["reason"] == "too big" for item in small["skipped"]))
        self.assertEqual(small["file_count"], 0)

    def _files_json(self, manifest_id: int) -> str:
        """Read a manifest's files_json. Inputs: a manifest id. Outputs: JSON text. Errors: none."""
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute("SELECT files_json FROM bk_manifests WHERE manifest_id = ?", (manifest_id,)).fetchone()[0]
        finally:
            conn.close()

    def test_dm2_03_passes_a_matching_copy_and_finds_a_changed_file(self) -> None:
        """DM-2-03: a matching copy passes and a changed database file fails. Inputs: none. Outputs: none. Errors: none."""
        recorded = self._record_ui("phone")
        passed = backup.check_backup_copy(self.db, recorded["manifest_id"], "sd", UI_FOLDER, self.settings, AT)
        self.assertEqual(passed["result"], "PASS")
        self.assertEqual(passed["counts"]["MATCH"], recorded["file_count"])
        self.assertEqual(passed["problems"], [])
        case = self._empty_folder("matter")
        matter_db = str(Path(case) / "matter.db")
        core.init_uclrcde_db_and_register_matter(matter_db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")
        before = backup.record_folder_fingerprints(self.db, "phone", case, self.settings, AT)
        core.add_and_list_legal_docket_events(matter_db, MATTER, "2026-11-20", "Notice", "Made-up event", "")
        failed = backup.check_backup_copy(self.db, before["manifest_id"], "sd", case, self.settings, AT)
        self.assertEqual(failed["result"], "FAIL")
        self.assertEqual(failed["problems"], [{"path": "matter.db", "state": "CHANGED"}])

    def test_dm2_03_fails_an_empty_copy_and_refuses_tampered_manifests(self) -> None:
        """DM-2-03: an empty copy fails and tampered or unknown manifests are refused. Inputs: none. Outputs: none. Errors: none."""
        recorded = self._record_ui("phone")
        empty = self._empty_folder("empty")
        failed = backup.check_backup_copy(self.db, recorded["manifest_id"], "usb", empty, self.settings, AT)
        self.assertEqual(failed["result"], "FAIL")
        self.assertEqual(failed["counts"]["MISSING"], recorded["file_count"])
        self.assertEqual(failed["counts"]["MATCH"], 0)
        conn = sqlite3.connect(self.db)
        try:
            with conn:
                conn.execute("UPDATE bk_manifests SET files_json = '[]' WHERE manifest_id = ?", (recorded["manifest_id"],))
        finally:
            conn.close()
        with self.assertRaisesRegex(ValueError, "^BK_MANIFEST_CHANGED"):
            backup.check_backup_copy(self.db, recorded["manifest_id"], "sd", UI_FOLDER, self.settings, AT)
        with self.assertRaisesRegex(ValueError, "^BK_UNKNOWN_MANIFEST"):
            backup.check_backup_copy(self.db, 999, "sd", UI_FOLDER, self.settings, AT)

    def test_dm2_04_matches_three_copies_and_sets_the_next_check(self) -> None:
        """DM-2-04: three equal copies match and the next check is a year on. Inputs: none. Outputs: none. Errors: none."""
        for place in ("phone", "sd", "usb"):
            self._record_ui(place)
        matched = backup.check_copies_match(self.db, self.settings, AT)
        self.assertEqual(matched["result"], "MATCHED")
        self.assertEqual(matched["next_match_check"], "2027-11-23")
        self.assertFalse(matched["due"])
        self.assertEqual(matched["line"], "All 3 copies match. Next check by 2027-11-23.")
        backup.record_folder_fingerprints(self.db, "usb", self._empty_folder("blank"), self.settings, AT)
        later = backup.check_copies_match(self.db, self.settings, "2027-11-24T10:00:00-08:00")
        self.assertEqual(later["result"], "DIFFERENT")
        self.assertTrue(later["due"])
        self.assertEqual(later["line"], "Copies differ: usb. Next check by 2027-11-23.")
        self.assertEqual([item["place"] for item in later["places"] if item["same_as_device"] is False], ["usb"])

    def test_dm2_04_reports_missing_copies(self) -> None:
        """DM-2-04: missing copies are named and settings are checked. Inputs: none. Outputs: none. Errors: none."""
        self._record_ui("phone")
        self._record_ui("sd")
        result = backup.check_copies_match(self.db, self.settings, AT)
        self.assertEqual(result["result"], "NOT_ENOUGH_COPIES")
        self.assertEqual(result["line"], "Not enough copies yet: usb have none.")
        self.assertTrue(result["due"])
        self.assertIsNone(result["next_match_check"])
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM bk_checks").fetchone()[0], 0)
        finally:
            conn.close()
        with self.assertRaisesRegex(ValueError, "^BK_BAD_SETTINGS"):
            backup.check_copies_match(self.db, {}, AT)

    def test_dm2_05_sets_the_monthly_reminder_and_guide(self) -> None:
        """DM-2-05: a passing restore test sets the next due date, the reminder and the guide. Inputs: none. Outputs: none. Errors: none."""
        recorded = self._record_ui("phone", "2026-11-23T09:00:00-08:00")
        backup.check_backup_copy(self.db, recorded["manifest_id"], "sd", UI_FOLDER, self.settings, AT)
        status = backup.build_backup_status(self.db, self.settings, AT)
        sd = next(item for item in status["places"] if item["place"] == "sd")
        self.assertEqual((sd["last_test"], sd["result"], sd["next_due"], sd["overdue"]), ("2026-11-23", "PASS", "2026-12-23", False))
        self.assertIn("BEGIN:VEVENT", status["reminder"]["text"])
        self.assertEqual(status["guide"]["line_count"], 8)
        self.assertEqual(len(status["guide"]["text"].split("\n")), 8)
        self.assertIn("SD card, blue", status["guide"]["text"])
        self.assertEqual(status["lines"][0], "SD card, blue: last restore test 2026-11-23 (PASS); next due 2026-12-23.")

    def test_dm2_05_marks_overdue_and_untested_places(self) -> None:
        """DM-2-05: overdue and untested places are marked and settings are checked. Inputs: none. Outputs: none. Errors: none."""
        recorded = self._record_ui("phone")
        backup.check_backup_copy(self.db, recorded["manifest_id"], "sd", UI_FOLDER, self.settings, AT)
        status = backup.build_backup_status(self.db, self.settings, "2026-12-24T10:00:00-08:00")
        by_place = {item["place"]: item for item in status["places"]}
        self.assertTrue(by_place["sd"]["overdue"])
        self.assertTrue(status["lines"][0].endswith("next due 2026-12-23, overdue."))
        self.assertEqual(by_place["usb"]["next_due"], "2026-12-24")
        self.assertFalse(by_place["usb"]["overdue"])
        self.assertEqual(by_place["usb"]["last_test"], None)
        self.assertIn("last restore test never (none)", status["lines"][1])
        phone_only = _settings([THREE_PLACES[0], {"place": "disk", "kind": "device", "label": "Second disk"}], copies_wanted=2)
        note_status = backup.build_backup_status(self.db, phone_only, AT)
        self.assertIn("a place away from the phone", note_status["reminder"]["text"])
        with self.assertRaisesRegex(ValueError, "^BK_BAD_SETTINGS"):
            backup.build_backup_status(self.db, {}, AT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
