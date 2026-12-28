"""Tests for the one drive that brings everything back (apccs #611, B26 job 6).

Run standalone from the code/ folder:  python3 test_uclrcde_drive.py

The sealing tests need the SQLCipher binding, the same gate as
test_uclrcde_vault.py: where the binding is missing they skip with a
clear message, and the fail-closed tests run everywhere. Everything
else -- the manifest, the fingerprints, the damage naming, the NOT
READY rules and the ready screen -- is tested on every run. All data
is made up.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uclrcde_case_spine as spine
import uclrcde_core as core
import uclrcde_drive as drive
import uclrcde_ui as ui
import uclrcde_vault as vault

WORDS = "synthetic recovery words for a made-up drive"
WRONG_WORDS = "completely different made-up words"
TODAY = "2026-12-26"
CASES = ("MATTER-SYNTH-0101", "MATTER-SYNTH-0102", "MATTER-SYNTH-0103")
BINDING = vault.binding_available()
NEEDS_BINDING = unittest.skipUnless(
    BINDING, "SQLCipher binding not installed here; sealing tests run where it is "
             "installed (the phone, or CI with the sqlcipher3 step)")


def build_workspace(db: str) -> None:
    """Three made-up cases, each with a locked original and history."""
    for number, case_id in enumerate(CASES, start=1):
        core.init_uclrcde_db_and_register_matter(
            db, case_id, f"Synthetic drive matter {number}", "BC",
            "Provincial Court", "RESPONDENT")
        core.ingest_and_lock_legal_source_document(
            db, case_id, f"DOC-SYNTH-{number}", f"Made-up paper {number}",
            f"Rule text for the made-up paper {number}, invented for tests.",
            "REGULATION")
        spine.add_thread(db, case_id, "TH-01", "issue",
                         f"Made-up issue {number}")
        spine.add_timeline_row(db, case_id, {
            "event_date": f"2026-12-0{number}", "date_certainty": "exact",
            "doc_date": f"2026-12-0{number}", "source_ref": "NONE",
            "verbatim_quote": "", "doc_type": "note", "parties": ["respondent"],
            "threads": ["TH-01"], "significance": "a made-up event",
            "links": []})


class DriveRulesTests(unittest.TestCase):
    """Rules that hold whether or not the sealing binding is installed."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = str(self.root / "workspace.db")
        build_workspace(self.db)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_611_no_drive_is_not_ready(self) -> None:
        status = drive.drive_status(self.root / "no-drive-here")
        self.assertEqual(status["status"], "NOT_READY")
        self.assertFalse(status["ready"])
        self.assertIn("NOT READY.", status["lines"][-1])

    def test_611_empty_words_refused(self) -> None:
        with self.assertRaises(ValueError):
            drive.make_drive(self.db, self.root / "drive", "")

    def test_611_restore_refuses_an_unfinished_drive(self) -> None:
        folder = self.root / "half"
        (folder / "payload").mkdir(parents=True)
        (folder / "drive.json").write_text(json.dumps({
            "format": "uclrcde-drive", "version": 1, "complete": False,
            "files": [], "cases": [], "sections_missing": [],
            "last_restore": None, "files_fingerprint": "x"}))
        self.assertEqual(drive.drive_status(folder)["status"], "NOT_READY")
        with self.assertRaises(ValueError):
            drive.restore_drive(folder, WORDS, str(self.root / "out.db"))

    def test_611_damage_is_named_per_case_from_fingerprints(self) -> None:
        """A hand-built manifest with real payload files: changing one
        byte in one case's file names that case; the others stay whole.
        No sealing is needed to prove the naming rule."""
        folder = self.root / "fingerprints"
        (folder / "payload").mkdir(parents=True)
        rows, cases = [], []
        for case_id in CASES:
            blob = f"sealed-bytes-for-{case_id}".encode()
            path = folder / "payload" / f"case-{case_id}.enc"
            path.write_bytes(blob)
            rows.append({"path": f"payload/case-{case_id}.enc",
                         "section": f"case:{case_id}", "case_id": case_id,
                         "sha256": drive._sha_bytes(blob), "size": len(blob)})
            cases.append({"case_id": case_id, "restart_sha256": "unused"})
        manifest = {"format": "uclrcde-drive", "version": 1,
                    "created_at": TODAY, "complete": True, "files": rows,
                    "cases": cases, "sections_missing": [],
                    "last_restore": None, "app_fingerprint": "unused"}
        manifest["files_fingerprint"] = drive._files_fingerprint(manifest)
        (folder / "drive.json").write_text(json.dumps(manifest))
        whole = drive.check_drive(folder)
        self.assertEqual(whole["damaged_cases"], [])
        target = folder / "payload" / f"case-{CASES[1]}.enc"
        data = bytearray(target.read_bytes())
        data[0] ^= 1
        target.write_bytes(bytes(data))
        hurt = drive.check_drive(folder)
        self.assertEqual(hurt["damaged_cases"], [CASES[1]])
        by_case = {row["case_id"]: row["whole"] for row in hurt["cases"]}
        self.assertTrue(by_case[CASES[0]])
        self.assertFalse(by_case[CASES[1]])
        self.assertTrue(by_case[CASES[2]])
        self.assertFalse(hurt["ready"])

    def test_611_ready_needs_a_real_restore_of_this_drive(self) -> None:
        """Even with every fingerprint matching, READY stays off until a
        restore of this exact file list is recorded."""
        folder = self.root / "unrestored"
        (folder / "payload").mkdir(parents=True)
        blob = b"sealed"
        path = folder / "payload" / "app.enc"
        path.write_bytes(blob)
        manifest = {"format": "uclrcde-drive", "version": 1,
                    "created_at": TODAY, "complete": True,
                    "files": [{"path": "payload/app.enc", "section": "app",
                               "case_id": None,
                               "sha256": drive._sha_bytes(blob), "size": len(blob)}],
                    "cases": [], "sections_missing": [], "last_restore": None,
                    "app_fingerprint": "unused"}
        manifest["files_fingerprint"] = drive._files_fingerprint(manifest)
        (folder / "drive.json").write_text(json.dumps(manifest))
        status = drive.drive_status(folder)
        self.assertFalse(status["ready"])
        self.assertIn("never", " ".join(status["lines"]))


@unittest.skipIf(BINDING, "binding installed; the missing-binding refusal does not apply")
class DriveFailClosedTests(unittest.TestCase):

    def test_611_make_drive_fails_closed_without_the_binding(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db = str(Path(temp) / "workspace.db")
            build_workspace(db)
            with self.assertRaises(vault.VaultError):
                drive.make_drive(db, Path(temp) / "drive", WORDS)


@NEEDS_BINDING
class DriveRoundTripTests(unittest.TestCase):

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = str(self.root / "workspace.db")
        build_workspace(self.db)
        self.folder = self.root / "drive"
        self.made = drive.make_drive(
            self.db, self.folder, WORDS,
            settings_json='{"places": [], "data_class": "MADE_UP"}', at=TODAY)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_611_drive_holds_everything_and_no_words(self) -> None:
        self.assertEqual(self.made["status"], "MADE")
        self.assertEqual(self.made["cases"], list(CASES))
        start_here = (self.folder / "START_HERE.txt").read_text()
        self.assertIn("No words, no way back", start_here)
        self.assertIn("needs no internet", start_here)
        for path in self.folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(WORDS.encode(), path.read_bytes(),
                                 f"the recovery words leaked into {path.name}")
        status = drive.drive_status(self.folder)
        self.assertEqual(status["sections_missing"], [])
        self.assertFalse(status["ready"])  # not restored yet

    def test_611_restore_into_an_empty_workspace_matches(self) -> None:
        target = str(self.root / "new-phone.db")
        back = drive.restore_drive(self.folder, WORDS, target, at=TODAY)
        self.assertEqual(back["restored"], list(CASES))
        self.assertEqual(back["problems"], [])
        self.assertTrue(back["drive_ready"])
        status = drive.drive_status(self.folder)
        self.assertTrue(status["ready"])
        self.assertEqual(status["last_restore_at"], TODAY)

    def test_611_wrong_words_show_nothing_and_change_nothing(self) -> None:
        target = self.root / "new-phone.db"
        with self.assertRaises(vault.VaultError):
            drive.restore_drive(self.folder, WRONG_WORDS, str(target), at=TODAY)
        self.assertFalse(target.exists())
        self.assertEqual(drive.check_drive(self.folder)["damaged_files"], [])

    def test_611_one_damaged_case_is_named_and_the_rest_come_back(self) -> None:
        path = self.folder / "payload" / f"case-{CASES[1]}.enc"
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.write_bytes(bytes(data))
        target = str(self.root / "new-phone.db")
        back = drive.restore_drive(self.folder, WORDS, target, at=TODAY)
        self.assertEqual(back["damaged"], [CASES[1]])
        self.assertEqual(back["restored"], [CASES[0], CASES[2]])
        self.assertTrue(any(CASES[1] in problem for problem in back["problems"]))

    def test_611_restore_refuses_a_busy_target(self) -> None:
        with self.assertRaises(ValueError):
            drive.restore_drive(self.folder, WORDS, self.db, at=TODAY)


@NEEDS_BINDING
class DrivePageTests(unittest.TestCase):
    """The drive ops through the real page over HTTP."""

    def test_611_through_the_page(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = str(root / "workspace.db")
            build_workspace(db)
            config = {"db_path": db,
                      "ui_dir": str(Path(__file__).resolve().parent.parent / "ui"),
                      "port": 0}
            ready = threading.Event()
            thread = threading.Thread(
                target=ui.run_legal_server, args=(config, "127.0.0.1", 0, ready),
                daemon=True)
            thread.start()
            self.assertTrue(ready.wait(10))
            port = ready.server_port

            def call(op, **fields):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
                conn.request("POST", "/api/legal/app/workspace",
                             json.dumps({"op": op, **fields}),
                             {"Content-Type": "application/json",
                              "Origin": f"http://127.0.0.1:{port}"})
                reply = conn.getresponse()
                body = json.loads(reply.read().decode("utf-8"))
                conn.close()
                return reply.status, body

            folder = str(root / "drive")
            status, made = call("drive_make", drive_dir=folder, passphrase=WORDS,
                                today=TODAY)
            self.assertEqual(status, 200, made)
            self.assertEqual(made["status"], "MADE")
            status, view = call("drive_status", drive_dir=folder)
            self.assertEqual(status, 200, view)
            self.assertFalse(view["ready"])
            status, back = call("drive_restore", drive_dir=folder,
                                passphrase=WORDS,
                                target_db=str(root / "new.db"), today=TODAY)
            self.assertEqual(status, 200, back)
            self.assertEqual(back["restored"], list(CASES))
            status, view = call("drive_status", drive_dir=folder)
            self.assertTrue(view["ready"])
            status, bad = call("drive_restore", drive_dir=folder,
                               passphrase=WORDS, target_db=str(root / "new.db"),
                               today=TODAY)
            self.assertEqual(status, 400, bad)


class UclrcdeBatch32Tests(unittest.TestCase):
    """apccs #625: a drive folder on the same phone is refused."""

    @classmethod
    def setUpClass(cls):
        print("Canary check: T = W -> compass")

    def test_625_a_folder_inside_the_app_is_refused(self) -> None:
        import uclrcde_drive as drive

        root = Path(tempfile.mkdtemp(prefix="b32-app-"))
        with self.assertRaises(ValueError) as caught:
            drive.make_drive(str(root / "case.sqlite3"),
                             str(root / "my USB stick"), WORDS,
                             app_root=root)
        self.assertIn("DR_SAME_PHONE", str(caught.exception))
        self.assertIn("on this phone", str(caught.exception))
        self.assertFalse((root / "my USB stick").exists(),
                         "nothing may be written before the refusal")

    def test_625_the_app_folder_itself_is_refused(self) -> None:
        import uclrcde_drive as drive

        root = Path(tempfile.mkdtemp(prefix="b32-app-"))
        with self.assertRaises(ValueError) as caught:
            drive.make_drive(str(root / "case.sqlite3"), str(root),
                             WORDS, app_root=root)
        self.assertIn("DR_SAME_PHONE", str(caught.exception))

    def test_625_a_folder_outside_the_app_is_not_refused_for_this_reason(self) -> None:
        import uclrcde_drive as drive

        root = Path(tempfile.mkdtemp(prefix="b32-app-"))
        stick = Path(tempfile.mkdtemp(prefix="b32-stick-"))
        try:
            drive.make_drive(str(root / "case.sqlite3"), str(stick),
                             WORDS, app_root=root)
        except ValueError as error:
            self.assertNotIn("DR_SAME_PHONE", str(error),
                             "an outside folder must not hit the same-phone refusal")
        except Exception:
            pass  # the seal may fail closed without the binding; that is a different, older rule


if __name__ == "__main__":
    unittest.main()
