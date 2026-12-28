"""One drive that brings everything back (apccs #611, bundle B26 job 6).

An SD card or USB stick (here: one folder standing for the drive) holds the
app at an exact version, the library, the locked law, every case with its
originals and history, and the settings, plus a plain page that says what to
do. No password, key or account goes on the drive. Every payload is sealed
with the same tool as the cases -- SQLCipher, through uclrcde_vault's own
connection and key functions, keyed by the person's recovery words (their
passphrase). The words are never written to the drive; without them there
is no way back, and the plain page on the drive says so.

Fail closed, like the vault: a missing SQLCipher binding, wrong words or a
damaged file opens nothing and says why in plain words. A case whose sealed
file no longer matches its fingerprint in the manifest is named damaged
and is never brought back as if it were whole; the other cases still come
back. A drive whose manifest was never finished (the drive was pulled out
halfway through making it) says NOT READY and restores nothing.

The drive counts as READY only after a real restore of that drive: the
manifest records the restore against the fingerprint of its file list, so
changing any file afterwards takes READY away again.

Inputs: a workspace database path, a drive folder, the person's words.
Outputs: plain dicts. Errors: ValueError (DR_ codes) and
uclrcde_vault.VaultError for binding, key and seal failures.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path

import uclrcde_core as core
import uclrcde_home as home
import uclrcde_vault as vault

FORMAT = "uclrcde-drive"
FORMAT_VERSION = 1
MANIFEST_NAME = "drive.json"
START_HERE_NAME = "START_HERE.txt"
_PAYLOAD_DIR = "payload"
_BLOB_TABLE = "drive_files"

START_HERE_LINES = (
    "This drive brings your legal workspace back.",
    "",
    "What is on it: the app at one exact version, the library, the locked",
    "law, every case with its originals and history, and your settings.",
    "Everything except this page is sealed with the same tool as your",
    "cases. No password, key or account is stored on this drive.",
    "",
    "To bring it back on a new phone or computer:",
    "1. Install the app from the app section of this drive (or the same",
    "   version from your usual source).",
    "2. Open the app, choose 'One drive that brings everything back',",
    "   point it at this drive and type your recovery words.",
    "3. The app checks every file against its fingerprint, then rebuilds",
    "   each whole case. A damaged case is named, never half-restored.",
    "",
    "Your recovery words are on paper, somewhere else -- not on this",
    "drive. No words, no way back. There is no reset and no one to call",
    "who can open the drive without them.",
    "",
    "Bringing everything back needs no internet. What still needs the",
    "internet or a new sign-in afterwards: downloading app updates, and",
    "any outside account you chose to use with the app. The drive holds",
    "none of those sign-ins.",
    "",
    "Check 'Is my drive ready?' in the app after making a drive, and",
    "after any restore. READY means a real restore of this drive passed.",
)


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: a DR_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha_bytes(data: bytes) -> str:
    """Inputs: bytes. Outputs: their SHA-256 hex digest. Errors: none."""
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    """Inputs: a file path. Outputs: the SHA-256 of its bytes. Errors: OSError passes through."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1048576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _today(at: str | None) -> str:
    """Inputs: an optional date text. Outputs: the date to stamp. Errors: none."""
    if at:
        return at
    import time

    return time.strftime("%Y-%m-%d", time.localtime())


# ---------------------------------------------------------------- sealing
# One payload section is a small SQLite database of name -> bytes rows,
# sealed into a SQLCipher database with the vault's own connection and key
# functions: the same tool as the cases. The plain staging database is
# built in a temporary folder and never reaches the drive.


def _seal_section(files: dict[str, bytes], out_path: Path, passphrase: str) -> None:
    """Seal one payload section. Errors: VaultError when the binding is
    missing or the seal does not read back with the same bytes."""
    with tempfile.TemporaryDirectory() as staging:
        plain = Path(staging) / "plain.db"
        conn = sqlite3.connect(str(plain))
        try:
            conn.execute(
                f"CREATE TABLE {_BLOB_TABLE} (name TEXT PRIMARY KEY, data BLOB NOT NULL)")
            conn.executemany(
                f"INSERT INTO {_BLOB_TABLE} (name, data) VALUES (?, ?)",
                [(name, sqlite3.Binary(data)) for name, data in sorted(files.items())])
            conn.commit()
        finally:
            conn.close()
        sealed = vault._connect(out_path)
        try:
            vault._key(sealed, passphrase)
            escaped = str(plain).replace("'", "''")
            sealed.execute(f"ATTACH DATABASE '{escaped}' AS plaintext KEY ''")
            sealed.execute("SELECT sqlcipher_export('main', 'plaintext')")
            sealed.execute("DETACH DATABASE plaintext")
            sealed.commit()
        finally:
            sealed.close()
    back = _open_section(out_path, passphrase)
    if back != files:
        raise vault.VaultError(
            "A sealed section did not read back with the same bytes. "
            "The drive was not finished; make it again.")


def _open_section(path: Path, passphrase: str) -> dict[str, bytes]:
    """Open one sealed section. Errors: VaultError when the words are
    wrong, the binding is missing or the file is not a sealed section.
    Nothing is shown and nothing is changed on failure."""
    conn = vault._connect(path)
    try:
        vault._key(conn, passphrase)
        rows = conn.execute(f"SELECT name, data FROM {_BLOB_TABLE}").fetchall()
    except vault.VaultError:
        raise
    except Exception:
        conn.close()
        raise vault.VaultError(
            "Those words did not open the drive. Nothing was shown and nothing was changed.")
    conn.close()
    return {name: bytes(data) for name, data in rows}


# ---------------------------------------------------------------- sections


def _app_files(app_root: Path) -> dict[str, bytes]:
    """Every app file under code/ and ui/, keyed by its path in the app."""
    files: dict[str, bytes] = {}
    for part in ("code", "ui"):
        folder = app_root / part
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                files[f"{part}/{path.relative_to(folder).as_posix()}"] = path.read_bytes()
    return files


def _app_fingerprint(app_files: dict[str, bytes]) -> str:
    """The exact version of the app on the drive: one fingerprint over
    every app file's name and fingerprint, in order."""
    lines = [f"{name} {_sha_bytes(data)}" for name, data in sorted(app_files.items())]
    return _sha_bytes("\n".join(lines).encode("utf-8"))


def _law_files(db_path) -> dict[str, bytes]:
    """Every locked source document, one blob each, keyed by document id."""
    conn = core.open_uclrcde_db(db_path)
    try:
        rows = conn.execute(
            "SELECT doc_id, case_id, title, source_type, sha256, raw_text"
            " FROM source_documents ORDER BY doc_id, case_id").fetchall()
    finally:
        conn.close()
    files: dict[str, bytes] = {}
    for doc_id, case_id, title, kind, digest, text in rows:
        record = {"doc_id": doc_id, "case_id": case_id, "title": title,
                  "source_type": kind, "sha256": digest, "raw_text": text}
        files[f"{doc_id}.json"] = _canonical(record).encode("utf-8")
    return files


def _case_ids(db_path) -> list[str]:
    """Every case id in the workspace, in the home page's order."""
    return [item["case_id"] for item in home.list_cases(db_path)["cases"]]


def _restart_fingerprint(restart: dict) -> str:
    """The fingerprint a restore must match: the case itself, every paper
    (id, title, kind and hash -- the originals), the facts, the open
    questions, the stop on the map and the timeline (the history). These
    are exactly the fields restore_drive compares, the same fields the
    restart-file test in test_uclrcde_home.py compares."""
    proven = {
        "case": restart["case"]["case_id"], "title": restart["case"]["title"],
        "papers": sorted((p["doc_id"], p["title"], p["source_type"], p["sha256"])
                         for p in restart["papers"]),
        "facts": restart["facts"], "open_questions": restart["open_questions"],
        "stop_on_map": restart["stop_on_map"], "timeline": restart["timeline"],
        "threads": sorted((t["thread_id"], t["kind"], t["title"])
                          for t in restart["threads"]),
    }
    return _sha_bytes(_canonical(proven).encode("utf-8"))


# ---------------------------------------------------------------- make


def make_drive(db_path, drive_dir, passphrase: str, *, settings_json: str | None = None,
               app_root=None, at: str | None = None) -> dict:
    """Make the drive in drive_dir from the workspace at db_path.

    The manifest is written last and only then says complete; a drive
    pulled out before that says NOT READY. Refuses when a drive already
    exists in drive_dir. Errors: VaultError (fail closed, e.g. the
    SQLCipher binding is missing) and DR_ ValueErrors."""
    if not passphrase:
        raise _bad("DR_NO_WORDS", "the recovery words are empty; the drive would open for anyone")
    drive = Path(drive_dir)
    if (drive / MANIFEST_NAME).exists():
        raise _bad("DR_DRIVE_EXISTS", "a drive is already made in that folder; "
                                      "nothing was changed. Use a fresh folder for a new drive.")
    root = Path(app_root) if app_root else Path(__file__).resolve().parent.parent
    made_on = _today(at)

    app_files = _app_files(root)
    if not app_files:
        raise _bad("DR_NO_APP", "no app files were found to put on the drive")
    import uclrcde_library_data as library_data

    sections: dict[str, dict[str, bytes]] = {
        "app": app_files,
        "library": {"library.json": _canonical(library_data.LIBRARY_SEED).encode("utf-8")},
        "law": _law_files(db_path),
    }
    missing: list[str] = []
    if settings_json:
        sections["settings"] = {"settings.json": settings_json.encode("utf-8")}
    else:
        missing.append("settings")

    case_records: list[dict] = []
    for case_id in _case_ids(db_path):
        restart = home.build_restart_file(db_path, case_id, today=made_on)
        blob = _canonical(restart).encode("utf-8")
        sections[f"case:{case_id}"] = {"restart.json": blob}
        case_records.append({"case_id": case_id,
                             "restart_sha256": _restart_fingerprint(restart)})

    payload_dir = drive / _PAYLOAD_DIR
    payload_dir.mkdir(parents=True, exist_ok=True)
    (drive / START_HERE_NAME).write_text("\n".join(START_HERE_LINES) + "\n", encoding="utf-8")

    file_rows: list[dict] = []
    for section, files in sections.items():
        if section.startswith("case:"):
            case_id: str | None = section.split(":", 1)[1]
            name = f"case-{case_id}.enc"
        else:
            case_id = None
            name = f"{section}.enc"
        out = payload_dir / name
        _seal_section(files, out, passphrase)
        file_rows.append({"path": f"{_PAYLOAD_DIR}/{name}", "section": section,
                          "case_id": case_id, "sha256": _sha_file(out),
                          "size": out.stat().st_size})
    manifest = {
        "format": FORMAT, "version": FORMAT_VERSION, "created_at": made_on,
        "app_fingerprint": _app_fingerprint(app_files),
        "complete": True, "files": file_rows, "cases": case_records,
        "sections_missing": missing, "last_restore": None,
    }
    manifest["files_fingerprint"] = _files_fingerprint(manifest)
    (drive / MANIFEST_NAME).write_text(_canonical(manifest) + "\n", encoding="utf-8")
    return {"status": "MADE", "drive": str(drive), "created_at": made_on,
            "cases": [row["case_id"] for row in case_records],
            "files": len(file_rows), "sections_missing": missing,
            "app_fingerprint": manifest["app_fingerprint"],
            "files_fingerprint": manifest["files_fingerprint"],
            "total_bytes": sum(row["size"] for row in file_rows)}


def _files_fingerprint(manifest: dict) -> str:
    """One fingerprint over the manifest's file list: the identity a real
    restore is recorded against."""
    rows = [(row["path"], row["sha256"], row["size"]) for row in manifest["files"]]
    return _sha_bytes(_canonical(rows).encode("utf-8"))


# ---------------------------------------------------------------- check


def _load_manifest(drive: Path) -> dict | None:
    """The drive's manifest, or None when there is none or it is unreadable."""
    path = drive / MANIFEST_NAME
    if not path.is_file():
        return None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        return None
    return manifest


def check_drive(drive_dir) -> dict:
    """Real checks on the drive as it stands, no words needed: is the
    manifest finished, does every file still match its fingerprint, which
    cases are whole and which are damaged, what is not on it, and whether
    a real restore of this exact drive has passed (READY)."""
    drive = Path(drive_dir)
    manifest = _load_manifest(drive)
    if manifest is None:
        return {"status": "NOT_READY", "ready": False, "complete": False,
                "reason": "no finished drive was found in that folder "
                          "(it may have been pulled out while it was being made)",
                "cases": [], "damaged_cases": [], "damaged_files": [],
                "sections_missing": [], "last_restore_at": None, "created_at": None}
    damaged_files: list[str] = []
    for row in manifest["files"]:
        path = drive / row["path"]
        if not path.is_file() or path.stat().st_size != row["size"] or _sha_file(path) != row["sha256"]:
            damaged_files.append(row["path"])
    damaged_cases = sorted({row["case_id"] for row in manifest["files"]
                            if row["case_id"] and row["path"] in damaged_files})
    cases = [{"case_id": row["case_id"], "whole": row["case_id"] not in damaged_cases}
             for row in manifest["cases"]]
    last = manifest.get("last_restore") or None
    restored_this_drive = bool(
        last and last.get("files_fingerprint") == manifest.get("files_fingerprint")
        and not damaged_files)
    ready = bool(manifest.get("complete")) and not damaged_files and restored_this_drive
    return {"status": "READY" if ready else "NOT_READY", "ready": ready,
            "complete": bool(manifest.get("complete")),
            "created_at": manifest.get("created_at"),
            "files_match": not damaged_files, "damaged_files": damaged_files,
            "cases": cases, "damaged_cases": damaged_cases,
            "sections_missing": manifest.get("sections_missing", []),
            "last_restore_at": last.get("at") if last else None,
            "app_fingerprint": manifest.get("app_fingerprint"),
            "files_fingerprint": manifest.get("files_fingerprint")}


def drive_status(drive_dir, *, at: str | None = None) -> dict:
    """The 'Is my drive ready?' screen: the real checks, in plain lines."""
    check = check_drive(drive_dir)
    lines = []
    if check["created_at"]:
        lines.append(f"Made: {check['created_at']}.")
    else:
        lines.append("Made: no finished drive was found.")
    if check["complete"] and check.get("files_match"):
        lines.append("Every file still matches its fingerprint.")
    elif check["damaged_files"]:
        lines.append("These files no longer match their fingerprints: "
                     + ", ".join(check["damaged_files"]) + ".")
    if check["damaged_cases"]:
        lines.append("Cases not whole on this drive: " + ", ".join(check["damaged_cases"]) + ".")
    if check["last_restore_at"]:
        lines.append(f"Last brought back for real: {check['last_restore_at']}.")
    else:
        lines.append("Last brought back for real: never. A backup that has "
                     "never been restored does not count.")
    if check["sections_missing"]:
        lines.append("Not on this drive: " + ", ".join(check["sections_missing"]) + ".")
    lines.append("READY." if check["ready"] else "NOT READY.")
    return {**check, "lines": lines}


# ---------------------------------------------------------------- restore


def restore_drive(drive_dir, passphrase: str, target_db, *, at: str | None = None) -> dict:
    """Bring everything back from the drive into a new workspace at
    target_db, with no internet. Every sealed section is opened before
    anything is written, so wrong words change nothing. Damaged cases
    are named and left out; whole cases are rebuilt and their rebuilt
    restart file must match the fingerprint recorded when the drive was
    made. A real restore is recorded on the drive itself."""
    drive = Path(drive_dir)
    manifest = _load_manifest(drive)
    if manifest is None or not manifest.get("complete"):
        raise _bad("DR_NOT_READY", "that drive is not finished, so nothing was restored")
    target = Path(target_db)
    if target.exists() and target.stat().st_size > 0:
        raise _bad("DR_TARGET_EXISTS", "the place to bring things back to is not empty; "
                                       "nothing was changed")
    check = check_drive(drive)
    damaged = set(check["damaged_cases"])

    opened: dict[str, dict[str, bytes]] = {}
    for row in manifest["files"]:
        if row["path"] in check["damaged_files"]:
            continue
        opened[row["section"]] = _open_section(drive / row["path"], passphrase)

    restored: list[str] = []
    problems: list[str] = []
    for record in manifest["cases"]:
        case_id = record["case_id"]
        if case_id in damaged:
            problems.append(f"case {case_id}: its file on the drive is damaged; it was not brought back")
            continue
        section = opened.get(f"case:{case_id}")
        if section is None or "restart.json" not in section:
            problems.append(f"case {case_id}: its restart file is missing from the drive")
            continue
        restart = json.loads(section["restart.json"].decode("utf-8"))
        result = home.rebuild_case(target_db, restart, today=_today(at))
        for problem in result.get("problems", []):
            problems.append(f"case {case_id}: {problem}")
        back = home.build_restart_file(target_db, case_id, today=_today(at))
        if _restart_fingerprint(back) != record["restart_sha256"]:
            problems.append(f"case {case_id}: what came back does not match the drive's fingerprint")
            continue
        restored.append(case_id)

    restored_on = _today(at)
    manifest["last_restore"] = {
        "at": restored_on, "files_fingerprint": manifest["files_fingerprint"],
        "restored": restored,
        "damaged": sorted(damaged),
    }
    (drive / MANIFEST_NAME).write_text(_canonical(manifest) + "\n", encoding="utf-8")
    return {"status": "RESTORED", "restored": restored,
            "damaged": sorted(damaged), "problems": problems,
            "restored_at": restored_on,
            "needs_internet": ["app updates", "any outside account sign-in you chose to use"],
            "drive_ready": check_drive(drive)["ready"]}


# ---------------------------------------------------------------- B32 job 2: not on this phone
# Existing bytes above are unchanged. A drive folder inside the app's
# own folder is on the same phone, in the program's own storage — a
# person who typed the name of their USB stick and landed here was
# told MADE while the copy sat inside the app. Refuse it plainly.

_B32_PREV_MAKE_DRIVE = make_drive


def make_drive(db_path, drive_dir, passphrase: str, *, settings_json: str | None = None,
               app_root=None, at: str | None = None) -> dict:
    """B32 layer: refuse a drive folder inside the app's own folder, then make the drive as before."""
    root = Path(app_root) if app_root else Path(__file__).resolve().parent.parent
    target = Path(drive_dir).resolve()
    home = root.resolve()
    if target == home or home in target.parents:
        raise _bad("DR_SAME_PHONE", "that folder is inside the app's own folder, on this phone. "
                                    "The copy would sit inside the program, not on your drive. "
                                    "Pick the SD card or USB stick itself and try again.")
    return _B32_PREV_MAKE_DRIVE(db_path, drive_dir, passphrase,
                                settings_json=settings_json, app_root=app_root, at=at)
