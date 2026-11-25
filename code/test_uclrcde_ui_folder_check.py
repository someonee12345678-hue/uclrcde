"""Synthetic offline tests for the exact page folder check (Batch UAF-2).

Made-up files only, in temporary folders. The repository's own ui/ folder is only read.
No test pins the number or the names of the screens that exist today: they come from
ui.SCREEN_PLAN and ui.build_screen_handlers(). Run from code/ with
python3 test_uclrcde_ui_folder_check.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

import uclrcde_ui as ui
import uclrcde_ui_folder_check as check

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"


def _private_handler(config: dict, request: dict) -> dict:
    """A made-up screen handler that is a plain function.

    Inputs: config and request, both ignored.
    Outputs: an empty dict.
    Errors: none.
    """
    return {}


def _copy_ui_folder(target: str) -> Path:
    """Copy every regular file of the repository's ui/ folder into a temporary folder.

    Inputs: target, the temporary folder path.
    Outputs: the path of the copy.
    Errors: none.
    """
    destination = Path(target) / "ui"
    destination.mkdir()
    for source in sorted(UI_FOLDER.iterdir()):
        if source.is_file():
            shutil.copyfile(source, destination / source.name)
    return destination


class UclrcdeBatchUAF2Tests(unittest.TestCase):
    """Tests for Batch UAF-2: an exact, plan-driven check of the legal page folder."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once.

        Inputs: none.
        Outputs: none.
        Errors: none.
        """
        print("Canary check: FOLDER = PLANNED -> exact")

    def test_uaf2_01_sorts_the_folder_names(self) -> None:
        """Each name in a made-up folder gets exactly one kind.

        Inputs: none.
        Outputs: none.
        Errors: fails when a kind or the missing page list is wrong.
        """
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ("index.html", "screen_route.js", "screen_extra.js", "notes.txt"):
                (folder / name).touch()
            (folder / "screen_dir.js").mkdir()
            result = check.list_ui_folder(str(folder))
        self.assertEqual(result["status"], "OK")
        kinds = {item["name"]: item["kind"] for item in result["entries"]}
        self.assertEqual(kinds, {"index.html": "PAGE", "screen_route.js": "PLANNED_SCREEN",
                                 "screen_extra.js": "UNPLANNED_SCREEN", "notes.txt": "OTHER",
                                 "screen_dir.js": "OTHER"})
        names = [item["name"] for item in result["entries"]]
        self.assertEqual(names, sorted(names))
        self.assertEqual(result["missing_pages"], [n for n in ui.PAGE_FILES if n != "index.html"])
        self.assertEqual(result["problems"], [])

    def test_uaf2_01_missing_folder_fails(self) -> None:
        """A path that does not exist and a value that is not text both fail.

        Inputs: none.
        Outputs: none.
        Errors: fails when the refusal line is not given.
        """
        with tempfile.TemporaryDirectory() as tmp:
            absent = str(Path(tmp) / "nowhere")
            for bad in (absent, 5):
                result = check.list_ui_folder(bad)
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(result["problems"], ["ui_dir: folder not found"])
                self.assertEqual(result["entries"], [])
                self.assertEqual(result["missing_pages"], list(ui.PAGE_FILES))

    def test_uaf2_02_expected_names_follow_the_plan(self) -> None:
        """The expected names come from the plan and the handlers given.

        Inputs: none.
        Outputs: none.
        Errors: fails when a name or screen id is wrong.
        """
        empty = check.expected_ui_files({})
        self.assertEqual(empty["status"], "OK")
        self.assertEqual(empty["names"], sorted(ui.PAGE_FILES))
        self.assertEqual(empty["screens"], [])
        two = check.expected_ui_files({"creator": _private_handler, "route": _private_handler})
        self.assertEqual(two["names"], sorted(list(ui.PAGE_FILES) + ["screen_creator.js", "screen_route.js"]))
        self.assertEqual(two["screens"], ["route", "creator"])
        built = ui.build_screen_handlers()
        every = check.expected_ui_files(built)
        scripts = [s["script"] for s in ui.SCREEN_PLAN if s["screen_id"] in built]
        self.assertEqual(every["names"], sorted(list(ui.PAGE_FILES) + scripts))

    def test_uaf2_02_refuses_unknown_or_broken_handlers(self) -> None:
        """An unplanned key, a value that is not a function and a non-dict all fail.

        Inputs: none.
        Outputs: none.
        Errors: fails when a refusal line is missing.
        """
        unknown = check.expected_ui_files({"teleport": _private_handler})
        self.assertEqual(unknown["status"], "FAIL")
        self.assertEqual(unknown["problems"], ["teleport is not a planned screen"])
        self.assertEqual((unknown["names"], unknown["screens"]), ([], []))
        broken = check.expected_ui_files({"route": "not a function"})
        self.assertEqual(broken["problems"], ["the route handler is not a function"])
        listed = check.expected_ui_files(["route"])
        self.assertEqual(listed["status"], "FAIL")
        self.assertEqual(listed["problems"], ["handlers must be a dict of screen id to handler"])

    def test_uaf2_03_repository_folder_matches_the_plan(self) -> None:
        """The repository's own ui/ folder holds exactly the planned files.

        Inputs: none.
        Outputs: none.
        Errors: fails when a file is extra, missing or unchecked.
        """
        result = check.check_ui_folder_against_plan(str(UI_FOLDER), ui.build_screen_handlers())
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["found"], result["expected"])

    def test_uaf2_03_catches_extra_or_missing_files(self) -> None:
        """A stray file, a missing script and unbuilt screens each fail with their own line.

        Inputs: none.
        Outputs: none.
        Errors: fails when a problem line is wrong.
        """
        built = ui.build_screen_handlers()
        with tempfile.TemporaryDirectory() as tmp:
            folder = _copy_ui_folder(tmp)
            (folder / "notes.txt").touch()
            extra = check.check_ui_folder_against_plan(str(folder), built)
            self.assertEqual(extra["status"], "FAIL")
            self.assertEqual(extra["problems"],
                             ["notes.txt is in ui/ but is not a page file or a planned screen script"])
            (folder / "notes.txt").unlink()
            (folder / "screen_route.js").unlink()
            missing = check.check_ui_folder_against_plan(str(folder), built)
            self.assertEqual(missing["status"], "FAIL")
            self.assertIn("the route screen is built but screen_route.js is missing from ui/", missing["problems"])
            shutil.copyfile(UI_FOLDER / "screen_route.js", folder / "screen_route.js")
            none_built = check.check_ui_folder_against_plan(str(folder), {})
            present = [s["script"] for s in ui.SCREEN_PLAN if (folder / s["script"]).is_file()]
            self.assertEqual(none_built["status"], "FAIL")
            self.assertEqual(none_built["problems"],
                             [f"{name} is in ui/ but its screen module is not built" for name in present])
            gone = check.check_ui_folder_against_plan(str(Path(tmp) / "nowhere"), built)
            self.assertEqual(gone["problems"], ["ui_dir: folder not found"])

    def test_uaf2_04_each_script_registers_its_own_id(self) -> None:
        """Every planned script present in the repository's ui/ folder registers itself once.

        Inputs: none.
        Outputs: none.
        Errors: fails when a script registers twice, never or under another id.
        """
        result = check.check_screen_script_registers(str(UI_FOLDER))
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["status"], "PASS")
        present = [s for s in ui.SCREEN_PLAN if (UI_FOLDER / s["script"]).is_file()]
        self.assertEqual([c["script"] for c in result["checked"]], [s["script"] for s in present])
        self.assertTrue(all(c["register_calls"] == 1 for c in result["checked"]))

    def test_uaf2_04_catches_a_wrong_or_double_registration(self) -> None:
        """A wrong id, a double call and no call each fail with their own line.

        Inputs: none.
        Outputs: none.
        Errors: fails when a problem line is wrong.
        """
        wrong = check._check_register_texts(
            {"screen_route.js": 'window.uclrcdeScreens.register("creator", mount);'})
        self.assertEqual(wrong["status"], "FAIL")
        self.assertEqual(wrong["problems"], ['screen_route.js registers "creator", not "route"'])
        twice_text = 'window.uclrcdeScreens.register("route", a);\nwindow.uclrcdeScreens.register("route", b);'
        twice = check._check_register_texts({"screen_route.js": twice_text})
        self.assertEqual(twice["problems"], ["screen_route.js calls register 2 times; it must call it once"])
        none = check._check_register_texts({"screen_route.js": "var nothing = 1;"})
        self.assertEqual(none["problems"], [
            'screen_route.js does not register itself with window.uclrcdeScreens.register("route", ...)'])
        good = check._check_register_texts(
            {"screen_route.js": 'window.uclrcdeScreens.register("route", mount);', "other.js": "x"})
        self.assertEqual(good["status"], "PASS")
        self.assertEqual(good["checked"], [{"script": "screen_route.js", "screen_id": "route", "register_calls": 1}])

    def test_uaf2_05_report_for_the_repository_folder(self) -> None:
        """The report for the repository's own ui/ folder passes and is repeatable.

        Inputs: none.
        Outputs: none.
        Errors: fails when a line, the result or the hash is wrong.
        """
        built = ui.build_screen_handlers()
        report = check.build_ui_folder_report(str(UI_FOLDER), built)
        self.assertEqual(report["status"], "PASS")
        lines = report["text"].split("\n")
        self.assertEqual(lines[0], "file | kind | screen | built | checked")
        expected = check.expected_ui_files(built)["names"]
        self.assertEqual(len(lines), len(expected) + 2)
        self.assertEqual([line.split(" | ")[0] for line in lines[1:-1]], expected)
        self.assertEqual(lines[-1], "Result: PASS")
        again = check.build_ui_folder_report(str(UI_FOLDER), built)
        self.assertEqual(report["text_sha256"], again["text_sha256"])
        self.assertEqual(report["text_sha256"], hashlib.sha256(report["text"].encode("utf-8")).hexdigest())

    def test_uaf2_05_report_shows_failures(self) -> None:
        """A stray file makes the report fail with one problem line.

        Inputs: none.
        Outputs: none.
        Errors: fails when the notes.txt line or the result line is wrong.
        """
        with tempfile.TemporaryDirectory() as tmp:
            folder = _copy_ui_folder(tmp)
            (folder / "notes.txt").touch()
            report = check.build_ui_folder_report(str(folder), ui.build_screen_handlers())
        self.assertEqual(report["status"], "FAIL")
        lines = report["text"].split("\n")
        self.assertTrue(any(line.startswith("notes.txt | OTHER") for line in lines))
        self.assertIn("Result: FAIL, problems: 1", lines)
        self.assertEqual(len(report["problems"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
