"""Three checked copies and the case-file backup to an SD card or USB stick (Batch DM-2).

The module reads a person's backup settings, fingerprints every file of a folder
(SHA-256 and size), keeps the fingerprints in the engine's own database
(add-only), proves a copy is the same file by file (the restore test), proves
the copies match once a year, and builds the monthly reminder and the one-page
"if everything breaks" guide. It only reads files inside the folder it is given
and never writes, moves or deletes one. Nothing goes to a cloud or an AI.

Inputs: a settings JSON text, a database path, folders and the times named in each function.
Outputs: plain dicts. No file is written and no AI model is used.
Errors: ValueError whose message starts with a BK_ code; DC_ errors from the
reminder builder and errors from uclrcde_core pass through unchanged.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta

import uclrcde_core as core
import uclrcde_ui_creator as creator

_SETTINGS_KEYS = (
    "places", "data_class", "copies_wanted", "reminder_days",
    "match_check_days", "max_files", "max_file_bytes",
)
_DEFAULTS = {
    "data_class": "CASE_FILE",
    "copies_wanted": 3,
    "reminder_days": 30,
    "match_check_days": 365,
    "max_files": 5000,
    "max_file_bytes": 200000000,
}
_RANGES = {
    "copies_wanted": (2, 5),
    "reminder_days": (1, 365),
    "match_check_days": (30, 730),
    "max_files": (1, 50000),
    "max_file_bytes": (1, 2000000000),
}
_PLACE_KEYS = {"place", "kind", "label"}
_KINDS = ("device", "removable", "cloud")
_DATA_CLASSES = ("CASE_FILE", "PUBLIC_LAW", "MADE_UP")
_PLACE_ID = re.compile(r"[a-z0-9_-]{1,40}")
_LABEL_MAX = 80
_CHUNK_BYTES = 1048576
_MAX_DEPTH = 10
_MAX_PROBLEMS = 200
_LIVE_SUFFIXES = ("-wal", "-shm", "-journal")
_LIVE_LINE = "A live database is copied only as a P0-6 snapshot (build_p0_sqlite_snapshot), never as its files."
_NO_PLACE_LABEL = "a place away from the phone"

RESTORE_GUIDE_LINES = (
    "If everything breaks: how to get your case files back",
    "1. Find a copy: <labels>.",
    "2. Put it on a working phone or computer. Do not change anything on it.",
    "3. Check it: every file's SHA-256 must match the list from the last restore test.",
    "4. Copy the folder back. The database is restored only from a P0-6 snapshot, never from -wal or -shm files.",
    "5. Open the legal workspace and search one document you know. If it is found, the restore worked.",
    "6. Make a new copy on the SD card or USB stick as soon as you can.",
    "Keep at least one copy away from the phone. A phone and a card inside it can be lost together.",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bk_manifests (
    manifest_id INTEGER PRIMARY KEY,
    place TEXT NOT NULL,
    files_json TEXT NOT NULL,
    file_count INTEGER NOT NULL,
    total_bytes INTEGER NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bk_checks (
    check_id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    place TEXT NOT NULL,
    manifest_id INTEGER NOT NULL,
    copy_manifest_id INTEGER NOT NULL,
    result TEXT NOT NULL,
    counts_json TEXT NOT NULL,
    at TEXT NOT NULL
);
"""


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: a BK_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Inputs: text. Outputs: its SHA-256 as lowercase hex. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _whole(value: object, low: int, high: int) -> bool:
    """Inputs: a value and a range. Outputs: True for a whole number (not a bool) in range. Errors: none."""
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _check_places(places: object) -> list[dict]:
    """Inputs: the places value. Outputs: a checked copy. Errors: BK_BAD_SETTINGS."""
    if not isinstance(places, list) or not 1 <= len(places) <= 5:
        raise _bad("BK_BAD_SETTINGS", "places must be a list of 1 to 5 places")
    seen: set[str] = set()
    for item in places:
        if not isinstance(item, dict) or set(item) != _PLACE_KEYS:
            raise _bad("BK_BAD_SETTINGS", "each place is exactly place, kind and label")
        name, kind, label = item["place"], item["kind"], item["label"]
        if not isinstance(name, str) or not _PLACE_ID.fullmatch(name) or name in seen:
            raise _bad("BK_BAD_SETTINGS", "a place name is 1 to 40 lowercase letters, digits, _ or -, used once")
        if kind not in _KINDS:
            raise _bad("BK_BAD_SETTINGS", "a place kind is device, removable or cloud")
        if not isinstance(label, str) or not label.strip() or len(label) > _LABEL_MAX:
            raise _bad("BK_BAD_SETTINGS", "a place label is 1 to 80 characters")
        seen.add(name)
    if not any(item["kind"] == "device" for item in places):
        raise _bad("BK_BAD_SETTINGS", "at least one place must be the device (the phone)")
    return copy.deepcopy(places)


def _parse_settings(data: object) -> dict:
    """Inputs: a parsed settings object. Outputs: checked settings with defaults_used. Errors: BK_BAD_SETTINGS, BK_CLOUD_REFUSED."""
    if not isinstance(data, dict):
        raise _bad("BK_BAD_SETTINGS", "settings are one JSON object")
    unknown = sorted(str(key) for key in data if key not in _SETTINGS_KEYS)
    if unknown:
        raise _bad("BK_BAD_SETTINGS", "unknown setting: " + ", ".join(unknown))
    if "places" not in data:
        raise _bad("BK_BAD_SETTINGS", "places is required")
    result: dict = {"places": _check_places(data["places"])}
    used: list[str] = []
    for key, default in _DEFAULTS.items():
        if key in data:
            result[key] = data[key]
        else:
            result[key] = default
            used.append(key)
    if result["data_class"] not in _DATA_CLASSES:
        raise _bad("BK_BAD_SETTINGS", "data_class is CASE_FILE, PUBLIC_LAW or MADE_UP")
    for key, (low, high) in _RANGES.items():
        if not _whole(result[key], low, high):
            raise _bad("BK_BAD_SETTINGS", f"{key} is a whole number from {low} to {high}")
    if result["copies_wanted"] > len(result["places"]):
        raise _bad("BK_BAD_SETTINGS", "copies_wanted is more than the number of places")
    if result["data_class"] == "CASE_FILE" and any(item["kind"] == "cloud" for item in result["places"]):
        raise _bad("BK_CLOUD_REFUSED", "case files never leave the phone")
    result["defaults_used"] = used
    return result


def load_backup_settings(settings_json: str) -> dict:
    """Read the person's backup settings (one JSON object) and check every value strictly.

    Inputs: a JSON text with places (required), data_class, copies_wanted, reminder_days, match_check_days, max_files and max_file_bytes.
    Outputs: the checked settings and defaults_used (the names of the settings left at their default).
    Errors: BK_BAD_SETTINGS for bad JSON, an unknown key or a bad value; BK_CLOUD_REFUSED for a cloud place with case files.
    """
    if not isinstance(settings_json, str):
        raise _bad("BK_BAD_SETTINGS", "settings are JSON text")
    try:
        data = json.loads(settings_json)
    except ValueError:
        raise _bad("BK_BAD_SETTINGS", "settings are not valid JSON") from None
    return _parse_settings(data)


def _check_settings(settings: object) -> dict:
    """Inputs: settings as load_backup_settings returned them. Outputs: checked settings. Errors: BK_BAD_SETTINGS, BK_CLOUD_REFUSED."""
    if not isinstance(settings, dict):
        raise _bad("BK_BAD_SETTINGS", "settings are the dict load_backup_settings returns")
    data = {key: value for key, value in settings.items() if key != "defaults_used"}
    return _parse_settings(data)


def _day(at: object) -> date:
    """Inputs: a time. Outputs: its date. Errors: BK_BAD_TIME unless ISO 8601 with an offset."""
    try:
        stamp = datetime.fromisoformat(at) if isinstance(at, str) else None
    except ValueError:
        stamp = None
    if stamp is None or stamp.tzinfo is None:
        raise _bad("BK_BAD_TIME", "the time is ISO 8601 with an offset")
    return stamp.date()


def _place_of(settings: dict, place: object) -> dict:
    """Inputs: settings and a place name. Outputs: that place's entry. Errors: BK_BAD_PLACE."""
    for item in settings["places"]:
        if item["place"] == place:
            return item
    raise _bad("BK_BAD_PLACE", "the place is not one of the settings' places")


def _open(db_path: str) -> sqlite3.Connection:
    """Inputs: a database path. Outputs: an open connection with the BK_ tables. Errors: those of core.open_uclrcde_db."""
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.executescript(_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    """Inputs: a connection and a table name. Outputs: True if the table exists. Errors: none."""
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return row is not None


def _inside(path: str, folder: str) -> bool:
    """Inputs: two real paths. Outputs: True if path is the folder or below it. Errors: none."""
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _hash_file(path: str) -> str:
    """Inputs: a file path. Outputs: its SHA-256, read in 1 MiB chunks. Errors: OSError if unreadable."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_CHUNK_BYTES)
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)


def _fingerprint_folder(folder: str, settings: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """Inputs: a real folder and checked settings. Outputs: (files, skipped, live parts). Errors: BK_TOO_MANY_FILES."""
    root = os.path.realpath(folder)
    files: list[dict] = []
    skipped: list[dict] = []
    live: list[dict] = []
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        relative_dir = os.path.relpath(current, root)
        depth = 0 if relative_dir == "." else relative_dir.count(os.sep) + 1
        prefix = "" if relative_dir == "." else relative_dir.replace(os.sep, "/") + "/"
        keep = []
        for name in dirnames:
            full = os.path.join(current, name)
            if os.path.islink(full):
                skipped.append({"path": prefix + name, "reason": "symbolic link"})
            elif depth + 1 > _MAX_DEPTH:
                skipped.append({"path": prefix + name, "reason": "too deep"})
            elif ".." in name:
                skipped.append({"path": prefix + name, "reason": "name holds .."})
            else:
                keep.append(name)
        dirnames[:] = keep
        for name in filenames:
            _fingerprint_one(root, current, prefix, name, settings, files, skipped, live)
    files.sort(key=lambda item: item["path"])
    skipped.sort(key=lambda item: item["path"])
    live.sort(key=lambda item: item["path"])
    return files, skipped, live


def _fingerprint_one(root: str, current: str, prefix: str, name: str, settings: dict,
                     files: list[dict], skipped: list[dict], live: list[dict]) -> None:
    """Inputs: the walk position, a file name, settings and the three result lists. Outputs: none (adds to a list). Errors: BK_TOO_MANY_FILES."""
    full = os.path.join(current, name)
    path = prefix + name
    if name.endswith(_LIVE_SUFFIXES):
        live.append({"path": path, "line": _LIVE_LINE})
    elif ".." in name:
        skipped.append({"path": path, "reason": "name holds .."})
    elif os.path.islink(full):
        skipped.append({"path": path, "reason": "symbolic link"})
    elif not _inside(os.path.realpath(full), root):
        skipped.append({"path": path, "reason": "outside the folder"})
    elif not os.path.isfile(full):
        skipped.append({"path": path, "reason": "not a regular file"})
    else:
        if len(files) >= settings["max_files"]:
            raise _bad("BK_TOO_MANY_FILES", f"more than {settings['max_files']} files")
        size = os.stat(full).st_size
        if size > settings["max_file_bytes"]:
            skipped.append({"path": path, "reason": "too big"})
        else:
            files.append({"path": path, "bytes": size, "sha256": _hash_file(full)})


def _check_folder(db_path: str, folder: object) -> None:
    """Inputs: the database path and a folder. Outputs: none. Errors: BK_BAD_FOLDER, BK_DB_INSIDE_FOLDER."""
    if not isinstance(folder, str) or not folder.strip() or not os.path.isdir(folder):
        raise _bad("BK_BAD_FOLDER", "the folder is missing or is not a folder")
    if db_path is not None and str(db_path).strip():
        real_db = os.path.realpath(str(db_path))
        if _inside(real_db, os.path.realpath(folder)):
            raise _bad("BK_DB_INSIDE_FOLDER", "the record database must not be inside the folder it fingerprints")


def _store_manifest(conn: sqlite3.Connection, place: str, files: list[dict], at: str) -> tuple[int, str, int]:
    """Inputs: a connection, a place, sorted files and a time. Outputs: (manifest_id, manifest_sha256, total_bytes). Errors: sqlite3 errors."""
    manifest_sha = _sha(_canonical(files))
    total = sum(item["bytes"] for item in files)
    with conn:
        cursor = conn.execute(
            "INSERT INTO bk_manifests (place, files_json, file_count, total_bytes, manifest_sha256, at) VALUES (?, ?, ?, ?, ?, ?)",
            (place, _canonical(files), len(files), total, manifest_sha, at),
        )
    return int(cursor.lastrowid), manifest_sha, total


def record_folder_fingerprints(db_path: str, place: str, folder: str, settings: dict, at: str) -> dict:
    """Fingerprint every regular file of a folder and keep the manifest in the database.

    Inputs: the database path, a place named in the settings, an existing folder, checked settings and a time with an offset.
    Outputs: manifest_id, place, file_count, total_bytes, manifest_sha256, skipped and live_database_parts.
    Errors: BK_BAD_PLACE, BK_BAD_FOLDER, BK_DB_INSIDE_FOLDER, BK_TOO_MANY_FILES, BK_BAD_TIME, BK_BAD_SETTINGS.
    """
    checked = _check_settings(settings)
    _day(at)
    _place_of(checked, place)
    _check_folder(db_path, folder)
    files, skipped, live = _fingerprint_folder(folder, checked)
    conn = _open(db_path)
    try:
        manifest_id, manifest_sha, total = _store_manifest(conn, place, files, at)
    finally:
        conn.close()
    return {
        "manifest_id": manifest_id, "place": place, "file_count": len(files), "total_bytes": total,
        "manifest_sha256": manifest_sha, "skipped": skipped, "live_database_parts": live,
    }


def _compare(recorded: list[dict], found: list[dict]) -> tuple[dict, list[dict]]:
    """Inputs: two file lists with path, bytes and sha256. Outputs: (counts, problems). Errors: none."""
    old = {item["path"]: item for item in recorded}
    new = {item["path"]: item for item in found}
    counts = {"MATCH": 0, "CHANGED": 0, "MISSING": 0, "EXTRA": 0}
    problems: list[dict] = []
    for path in sorted(set(old) | set(new)):
        if path not in new:
            state = "MISSING"
        elif path not in old:
            state = "EXTRA"
        elif old[path]["sha256"] == new[path]["sha256"] and old[path]["bytes"] == new[path]["bytes"]:
            state = "MATCH"
        else:
            state = "CHANGED"
        counts[state] += 1
        if state != "MATCH":
            problems.append({"path": path, "state": state})
    return counts, problems


def check_backup_copy(db_path: str, manifest_id: int, place: str, copy_folder: str, settings: dict, at: str) -> dict:
    """Restore test: read a copy back byte by byte and compare it with a recorded manifest.

    Inputs: the database path, a recorded manifest id, the place the copy lives in, its folder, checked settings and a time.
    Outputs: check_id, result (PASS or FAIL), counts (MATCH, CHANGED, MISSING, EXTRA), problems (at most 200) and copy_manifest_id.
    Errors: BK_UNKNOWN_MANIFEST, BK_MANIFEST_CHANGED and the refusals of record_folder_fingerprints.
    """
    checked = _check_settings(settings)
    _day(at)
    _place_of(checked, place)
    _check_folder(db_path, copy_folder)
    conn = _open(db_path)
    try:
        row = None
        if isinstance(manifest_id, int) and not isinstance(manifest_id, bool):
            row = conn.execute(
                "SELECT files_json, manifest_sha256 FROM bk_manifests WHERE manifest_id = ?", (manifest_id,)
            ).fetchone()
        if row is None:
            raise _bad("BK_UNKNOWN_MANIFEST", "no manifest has that id")
        recorded = json.loads(row[0])
        if _sha(_canonical(recorded)) != row[1]:
            raise _bad("BK_MANIFEST_CHANGED", "the recorded manifest no longer matches its own fingerprint")
        files, _skipped, _live = _fingerprint_folder(copy_folder, checked)
        copy_id, _sha_value, _total = _store_manifest(conn, place, files, at)
        counts, problems = _compare(recorded, files)
        result = "PASS" if counts["CHANGED"] == 0 and counts["MISSING"] == 0 else "FAIL"
        check_id = _store_check(conn, "RESTORE_TEST", place, manifest_id, copy_id, result, counts, at)
    finally:
        conn.close()
    return {
        "check_id": check_id, "result": result, "counts": counts,
        "problems": problems[:_MAX_PROBLEMS], "copy_manifest_id": copy_id,
    }


def _store_check(conn: sqlite3.Connection, kind: str, place: str, manifest_id: int, copy_id: int,
                 result: str, counts: dict, at: str) -> int:
    """Inputs: a connection and the check's fields. Outputs: the new check_id. Errors: sqlite3 errors."""
    with conn:
        cursor = conn.execute(
            "INSERT INTO bk_checks (kind, place, manifest_id, copy_manifest_id, result, counts_json, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (kind, place, manifest_id, copy_id, result, _canonical(counts), at),
        )
    return int(cursor.lastrowid)


def _newest_manifests(conn: sqlite3.Connection, settings: dict) -> dict:
    """Inputs: a connection and settings. Outputs: {place: (manifest_id, sha256, files)} for each place with a manifest. Errors: none."""
    found: dict = {}
    for item in settings["places"]:
        row = conn.execute(
            "SELECT manifest_id, manifest_sha256, files_json FROM bk_manifests WHERE place = ? ORDER BY manifest_id DESC LIMIT 1",
            (item["place"],),
        ).fetchone()
        if row is not None:
            found[item["place"]] = (row[0], row[1], json.loads(row[2]))
    return found


def _last_match_date(conn: sqlite3.Connection, this_match: str | None) -> date | None:
    """Inputs: a connection and this check's time if it matched. Outputs: the date of the newest MATCHED row, or None. Errors: none."""
    if this_match is not None:
        return _day(this_match)
    row = conn.execute(
        "SELECT at FROM bk_checks WHERE kind = 'COPIES_MATCH' AND result = 'MATCHED' ORDER BY check_id DESC LIMIT 1"
    ).fetchone()
    return _day(row[0]) if row else None


def check_copies_match(db_path: str, settings: dict, at: str) -> dict:
    """Prove that the newest copy in every place is the same, and say when the next yearly check is due.

    Inputs: the database path, checked settings and a time with an offset.
    Outputs: check_id (None when there are not enough copies), result (MATCHED, DIFFERENT or NOT_ENOUGH_COPIES), places, next_match_check, due and line.
    Errors: BK_BAD_SETTINGS, BK_BAD_TIME.
    """
    checked = _check_settings(settings)
    today = _day(at)
    conn = _open(db_path)
    try:
        newest = _newest_manifests(conn, checked)
        devices = [item["place"] for item in checked["places"] if item["kind"] == "device" and item["place"] in newest]
        if len(newest) < checked["copies_wanted"] or not devices:
            return _not_enough(conn, checked, newest, today)
        device = max(devices, key=lambda name: newest[name][0])
        places, counts_by_place = _compare_places(checked, newest, device)
        matched = all(item["same_as_device"] is not False for item in places)
        result = "MATCHED" if matched else "DIFFERENT"
        check_id = _store_check(
            conn, "COPIES_MATCH", "all", newest[device][0], newest[device][0], result, counts_by_place, at
        )
        last = _last_match_date(conn, at if matched else None)
    finally:
        conn.close()
    return _match_answer(checked, check_id, result, places, last, today)


def _compare_places(settings: dict, newest: dict, device: str) -> tuple[list[dict], dict]:
    """Inputs: settings, each place's newest manifest and the device place. Outputs: (places list, counts of differing places). Errors: none."""
    places: list[dict] = []
    counts_by_place: dict = {}
    for item in settings["places"]:
        name = item["place"]
        entry = {"place": name, "label": item["label"], "kind": item["kind"],
                 "manifest_id": None, "same_as_device": None, "counts": None}
        if name in newest:
            entry["manifest_id"] = newest[name][0]
            entry["same_as_device"] = newest[name][1] == newest[device][1]
            if not entry["same_as_device"]:
                entry["counts"], _problems = _compare(newest[device][2], newest[name][2])
                counts_by_place[name] = entry["counts"]
        places.append(entry)
    return places, counts_by_place


def _next_match(last: date | None, settings: dict) -> date | None:
    """Inputs: the newest match date and settings. Outputs: the next check date, or None. Errors: none."""
    return None if last is None else last + timedelta(days=settings["match_check_days"])


def _match_answer(settings: dict, check_id: int, result: str, places: list[dict], last: date | None, today: date) -> dict:
    """Inputs: the check's facts. Outputs: the check_copies_match result dict. Errors: none."""
    nxt = _next_match(last, settings)
    due = nxt is None or today >= nxt
    nxt_text = None if nxt is None else nxt.isoformat()
    if result == "MATCHED":
        line = f"All {sum(1 for item in places if item['manifest_id'] is not None)} copies match. Next check by {nxt_text}."
    else:
        differing = ", ".join(item["place"] for item in places if item["same_as_device"] is False)
        line = f"Copies differ: {differing}. Next check by {nxt_text}."
    return {"check_id": check_id, "result": result, "places": places,
            "next_match_check": nxt_text, "due": due, "line": line}


def _not_enough(conn: sqlite3.Connection, settings: dict, newest: dict, today: date) -> dict:
    """Inputs: a connection, settings, the newest manifests and today. Outputs: the NOT_ENOUGH_COPIES result (no row is kept). Errors: none."""
    places = []
    for item in settings["places"]:
        name = item["place"]
        places.append({
            "place": name, "label": item["label"], "kind": item["kind"],
            "manifest_id": newest[name][0] if name in newest else None, "same_as_device": None, "counts": None,
        })
    missing = [item["place"] for item in places if item["manifest_id"] is None]
    nxt = _next_match(_last_match_date(conn, None), settings)
    return {
        "check_id": None, "result": "NOT_ENOUGH_COPIES", "places": places,
        "next_match_check": None if nxt is None else nxt.isoformat(),
        "due": nxt is None or today >= nxt,
        "line": "Not enough copies yet: " + ", ".join(missing) + " have none.",
    }


def build_backup_status(db_path: str, settings: dict, at: str) -> dict:
    """Read the restore tests, work out what is overdue, and build the monthly reminder and the restore guide.

    Inputs: the database path, checked settings and a time with an offset. Reads only; nothing is recorded.
    Outputs: places (place, label, last_test, result, next_due, overdue), lines, reminder (the .ics result) and guide (text, line_count).
    Errors: BK_BAD_SETTINGS, BK_BAD_TIME, DC_BAD_REMINDER unchanged.
    """
    checked = _check_settings(settings)
    today = _day(at)
    conn = core.open_uclrcde_db(db_path)
    try:
        has_checks = _table_exists(conn, "bk_checks")
        places = [
            _status_for(conn, has_checks, item, checked, today)
            for item in checked["places"] if item["kind"] != "device"
        ]
    finally:
        conn.close()
    lines = [_status_line(item) for item in places]
    removable = [item["label"] for item in checked["places"] if item["kind"] == "removable"]
    note = "Copy the case folder to " + (", ".join(removable) or _NO_PLACE_LABEL) + ", then run the restore test."
    earliest = min([date.fromisoformat(item["next_due"]) for item in places], default=today)
    reminder = creator.build_reminder_ics("Back up your case files", earliest.isoformat(), note, at)
    away = [item["label"] for item in checked["places"] if item["kind"] != "device"]
    labels = ", ".join(away) or _NO_PLACE_LABEL
    guide_lines = [line.replace("<labels>", labels) for line in RESTORE_GUIDE_LINES]
    return {
        "places": places, "lines": lines, "reminder": reminder,
        "guide": {"text": "\n".join(guide_lines), "line_count": len(guide_lines)},
    }


def _status_for(conn: sqlite3.Connection, has_checks: bool, item: dict, settings: dict, today: date) -> dict:
    """Inputs: a connection, whether bk_checks exists, a place, settings and today. Outputs: that place's status dict. Errors: none."""
    last_row = passed_row = None
    if has_checks:
        base = "SELECT at, result FROM bk_checks WHERE kind = 'RESTORE_TEST' AND place = ?"
        last_row = conn.execute(base + " ORDER BY check_id DESC LIMIT 1", (item["place"],)).fetchone()
        passed_row = conn.execute(base + " AND result = 'PASS' ORDER BY check_id DESC LIMIT 1", (item["place"],)).fetchone()
    if passed_row is None:
        next_due = today
    else:
        next_due = _day(passed_row[0]) + timedelta(days=settings["reminder_days"])
    return {
        "place": item["place"], "label": item["label"],
        "last_test": _day(last_row[0]).isoformat() if last_row else None,
        "result": last_row[1] if last_row else None,
        "next_due": next_due.isoformat(), "overdue": today > next_due,
    }


def _status_line(item: dict) -> str:
    """Inputs: a place's status dict. Outputs: its one-line status. Errors: none."""
    tail = ", overdue" if item["overdue"] else ""
    return (f"{item['label']}: last restore test {item['last_test'] or 'never'} ({item['result'] or 'none'}); "
            f"next due {item['next_due']}{tail}.")


# ---------------------------------------------------------------- B22 vault (apccs #590)
# Encrypted backups only: a backup of the case database is made through the
# SQLCipher vault (online backup API, key on both sides) and counts only after
# its restore test passes. Plain copies are refused here.

def write_encrypted_backup(db_path, passphrase, snapshot_path):
    """Make one encrypted backup snapshot and restore-test it.

    Inputs: the case database path, the person's passphrase and where the
    snapshot goes. Outputs: the vault manifest (status SNAPSHOT_OK, with the
    snapshot's SHA-256, row counts, fingerprints and chain head).
    Errors: uclrcde_vault.VaultError when the binding is missing, the key is
    wrong, or the restore test fails (the bad snapshot is removed)."""
    import uclrcde_vault as vault

    return vault.vault_snapshot(db_path, passphrase, snapshot_path)
