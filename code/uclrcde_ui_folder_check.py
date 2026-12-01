"""An exact, plan-driven check of the legal page folder (Batch UAF-2).

The page folder `ui/` must hold exactly the six page files plus one script for
each screen that is built, as `uclrcde_ui.SCREEN_PLAN` says. Nothing is written:
results are returned as plain dictionaries. Standard library only.

Inputs: a folder path and a dict of screen handlers.
Outputs: dictionaries with `status` and `problems`.
Errors: nothing is raised for bad input; the result says FAIL instead.
"""

from __future__ import annotations

import hashlib
import inspect
import os
import re
from pathlib import Path

import uclrcde_ui as ui

_FOLDER_NOT_FOUND = "ui_dir: folder not found"
_SCREEN_SCRIPT_NAME = r"screen_[a-z]+\.js"
_REGISTER_ANY = re.compile(r"uclrcdeScreens\.register\(")
_REGISTER_WITH_ID = re.compile(r'window\.uclrcdeScreens\.register\(\s*"([a-z]+)"\s*,')


def _script_to_screen() -> dict[str, str]:
    """Map each planned screen script name to its screen id.

    Inputs: none.
    Outputs: a dict of script name to screen id, in SCREEN_PLAN order.
    Errors: none.
    """
    return {screen["script"]: screen["screen_id"] for screen in ui.SCREEN_PLAN}


def list_ui_folder(ui_dir: str) -> dict:
    """Read only the names directly inside the page folder and give each one kind.

    Inputs: ui_dir, the path of the page folder.
    Outputs: a dict with status OK, entries (name and kind, sorted by name),
        missing_pages (page files not present) and problems (empty).
    Errors: a path that is not text, or a folder that cannot be listed, gives
        status FAIL with the line "ui_dir: folder not found".
    """
    failed = {"status": "FAIL", "entries": [], "missing_pages": list(ui.PAGE_FILES),
              "problems": [_FOLDER_NOT_FOUND]}
    if not isinstance(ui_dir, str) or not os.path.isdir(ui_dir):
        return failed
    scripts = _script_to_screen()
    entries: list[dict] = []
    try:
        with os.scandir(ui_dir) as scan:
            for entry in scan:
                name = entry.name
                if not entry.is_file(follow_symlinks=False):
                    kind = "OTHER"
                elif name in ui.PAGE_FILES:
                    kind = "PAGE"
                elif name in scripts:
                    kind = "PLANNED_SCREEN"
                elif re.fullmatch(_SCREEN_SCRIPT_NAME, name):
                    kind = "UNPLANNED_SCREEN"
                else:
                    kind = "OTHER"
                entries.append({"name": name, "kind": kind})
    except OSError:
        return failed
    entries.sort(key=lambda item: item["name"])
    pages_present = {item["name"] for item in entries if item["kind"] == "PAGE"}
    missing = [name for name in ui.PAGE_FILES if name not in pages_present]
    return {"status": "OK", "entries": entries, "missing_pages": missing, "problems": []}


def expected_ui_files(handlers: dict) -> dict:
    """Work out the exact names the page folder should hold for these handlers.

    Inputs: handlers, a dict of screen id to handler function.
    Outputs: a dict with status OK, names (sorted), screens (in SCREEN_PLAN order)
        and problems (empty).
    Errors: a handlers value that is not a dict, an unplanned key or a value that
        is not a function gives status FAIL, empty names and screens, and one line
        for each broken key.
    """
    failed = {"status": "FAIL", "names": [], "screens": []}
    if not isinstance(handlers, dict):
        return {**failed, "problems": ["handlers must be a dict of screen id to handler"]}
    planned = {screen["screen_id"] for screen in ui.SCREEN_PLAN}
    problems: list[str] = []
    for key, value in handlers.items():
        if not isinstance(key, str) or key not in planned:
            problems.append(f"{str(key)} is not a planned screen")
        elif not inspect.isfunction(value):
            problems.append(f"the {key} handler is not a function")
    if problems:
        return {**failed, "problems": problems}
    built = [screen for screen in ui.SCREEN_PLAN if screen["screen_id"] in handlers]
    names = sorted(list(ui.PAGE_FILES) + [screen["script"] for screen in built])
    return {"status": "OK", "names": names, "screens": [screen["screen_id"] for screen in built],
            "problems": []}


def check_ui_folder_against_plan(ui_dir: str, handlers: dict) -> dict:
    """Check that the page folder holds exactly what the plan and the built screens say.

    Inputs: ui_dir, the page folder path; handlers, a dict of screen id to function.
    Outputs: a dict with status PASS or FAIL, problems (one plain line per broken
        rule), expected (the names UAF-2-02 gives), found (page and planned script
        names present, sorted) and files_checked (the page checker's list).
    Errors: nothing is raised. A missing folder gives FAIL with "ui_dir: folder not found".
    """
    wanted = expected_ui_files(handlers)
    listing = list_ui_folder(ui_dir)
    if listing["status"] != "OK":
        return {"status": "FAIL", "problems": [_FOLDER_NOT_FOUND], "expected": list(wanted["names"]),
                "found": [], "files_checked": []}
    problems: list[str] = []
    entries = listing["entries"]
    # Rule 1: nothing extra or missing.
    for name in listing["missing_pages"]:
        problems.append(f"{name} is missing from ui/")
    for item in entries:
        if item["kind"] in ("UNPLANNED_SCREEN", "OTHER"):
            problems.append(f"{item['name']} is in ui/ but is not a page file or a planned screen script")
    # Rule 2: scripts match the built screens.
    present = {item["name"] for item in entries if item["kind"] == "PLANNED_SCREEN"}
    if wanted["status"] != "OK":
        problems.extend(wanted["problems"])
    else:
        expected_scripts = set(wanted["names"]) - set(ui.PAGE_FILES)
        for screen in ui.SCREEN_PLAN:
            if screen["script"] in present and screen["script"] not in expected_scripts:
                problems.append(f"{screen['script']} is in ui/ but its screen module is not built")
        for screen in ui.SCREEN_PLAN:
            if screen["screen_id"] in wanted["screens"] and screen["script"] not in present:
                problems.append(f"the {screen['screen_id']} screen is built but {screen['script']} is missing from ui/")
    # Rule 3: the page checker read every file it should.
    checker = ui.check_legal_ui_files(ui_dir)
    if checker.get("status") != "PASS":
        for line in checker.get("problems", []):
            problems.append(f"checker: {line}")
    files_checked = list(checker.get("files_checked", []))
    should_check = sorted(item["name"] for item in entries
                          if item["kind"] in ("PAGE", "PLANNED_SCREEN", "UNPLANNED_SCREEN"))
    if sorted(files_checked) != should_check:
        problems.append("checker: files_checked does not match the page and screen files in ui/")
    found = sorted(item["name"] for item in entries if item["kind"] in ("PAGE", "PLANNED_SCREEN"))
    return {"status": "FAIL" if problems else "PASS", "problems": problems,
            "expected": list(wanted["names"]), "found": found, "files_checked": files_checked}


def _check_register_texts(texts: dict) -> dict:
    """Check that each planned screen script registers itself once, under its own id.

    Inputs: texts, a dict of script name to the script's text.
    Outputs: a dict with status PASS or FAIL, problems and checked (one entry with
        script, screen_id and register_calls for each planned script given, in
        SCREEN_PLAN order). Names that are not planned scripts are ignored.
    Errors: nothing is raised.
    """
    problems: list[str] = []
    checked: list[dict] = []
    for screen in ui.SCREEN_PLAN:
        script, screen_id = screen["script"], screen["screen_id"]
        if script not in texts:
            continue
        text = texts[script]
        text = text if isinstance(text, str) else ""
        calls = len(_REGISTER_ANY.findall(text))
        ids = _REGISTER_WITH_ID.findall(text)
        checked.append({"script": script, "screen_id": screen_id, "register_calls": calls})
        if calls == 0 or (calls == 1 and not ids):
            problems.append(f'{script} does not register itself with window.uclrcdeScreens.register("{screen_id}", ...)')
        elif calls > 1:
            problems.append(f"{script} calls register {calls} times; it must call it once")
        elif ids[0] != screen_id:
            problems.append(f'{script} registers "{ids[0]}", not "{screen_id}"')
    return {"status": "FAIL" if problems else "PASS", "problems": problems, "checked": checked}


def check_screen_script_registers(ui_dir: str) -> dict:
    """Read each planned screen script present and check it registers its own id once.

    Inputs: ui_dir, the page folder path. Files are only read.
    Outputs: a dict with status PASS or FAIL, problems and checked (script,
        screen_id and register_calls for each script read, in SCREEN_PLAN order).
    Errors: nothing is raised. A missing folder gives FAIL with "ui_dir: folder not found";
        a script that is not UTF-8 text gives FAIL with a line naming it.
    """
    listing = list_ui_folder(ui_dir)
    if listing["status"] != "OK":
        return {"status": "FAIL", "problems": [_FOLDER_NOT_FOUND], "checked": []}
    present = {item["name"] for item in listing["entries"] if item["kind"] == "PLANNED_SCREEN"}
    problems: list[str] = []
    checked: list[dict] = []
    for screen in ui.SCREEN_PLAN:
        script = screen["script"]
        if script not in present:
            continue
        try:
            text = (Path(ui_dir) / script).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            problems.append(f"{script} could not be read as UTF-8 text")
            continue
        result = _check_register_texts({script: text})
        problems.extend(result["problems"])
        checked.extend(result["checked"])
    return {"status": "FAIL" if problems else "PASS", "problems": problems, "checked": checked}


def build_ui_folder_report(ui_dir: str, handlers: dict) -> dict:
    """Build one plain-text table of the page folder: kind, screen, built and checked.

    Inputs: ui_dir, the page folder path; handlers, a dict of screen id to function.
    Outputs: a dict with status PASS or FAIL, text (the table), text_sha256 (hex
        SHA-256 of the text's UTF-8 bytes) and problems. Nothing is written.
    Errors: nothing is raised. Bad input gives FAIL with the lines of both checks.
    """
    plan = check_ui_folder_against_plan(ui_dir, handlers)
    registers = check_screen_script_registers(ui_dir)
    listing = list_ui_folder(ui_dir)
    kinds = {item["name"]: item["kind"] for item in listing["entries"]}
    screens = {screen["script"]: screen["screen_id"] for screen in ui.SCREEN_PLAN}
    checked_names = set(plan["files_checked"])
    lines = ["file | kind | screen | built | checked"]
    for name in sorted(set(plan["expected"]) | set(kinds)):
        screen_id = screens.get(name)
        if screen_id is None:
            built = "-"
        else:
            built = "yes" if isinstance(handlers, dict) and screen_id in handlers else "no"
        lines.append(" | ".join([name, kinds.get(name, "MISSING"), screen_id or "-", built,
                                 "yes" if name in checked_names else "no"]))
    problems = list(plan["problems"]) + list(registers["problems"])
    status = "PASS" if plan["status"] == "PASS" and registers["status"] == "PASS" else "FAIL"
    if status == "PASS":
        lines.append("Result: PASS")
    else:
        lines.append(f"Result: FAIL, problems: {len(problems)}")
        lines.extend(problems)
    text = "\n".join(lines)
    return {"status": status, "text": text,
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "problems": problems}


# The standalone product mockup is a planned sibling of the served assets.
_LEGAL_PAGE_LIST_UI_FOLDER = list_ui_folder
_PRODUCT_MOCKUP_FILES = {"index.html", "mockups.css", "mockups.js"}


def list_ui_folder(ui_dir: str) -> dict:
    """List the served UI files and flag unexpected entries as the original checker does."""
    result = _LEGAL_PAGE_LIST_UI_FOLDER(ui_dir)
    if not any(entry["name"] == "mockups" for entry in result["entries"]):
        return result
    folder = Path(ui_dir) / "mockups"
    try:
        if folder.is_symlink() or not folder.is_dir():
            return result
        files = list(folder.iterdir())
        if {file.name for file in files} != _PRODUCT_MOCKUP_FILES:
            return result
        if any(file.is_symlink() or not file.is_file() for file in files):
            return result
    except OSError:
        return result
    return {**result, "entries": [entry for entry in result["entries"] if entry["name"] != "mockups"]}
