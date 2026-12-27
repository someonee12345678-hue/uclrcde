"""Thousands of pages come in without copying anything (apccs #615).

A batch of files arrives at a case — many files at once, or
pictures. Every file is fingerprinted the moment it arrives. Exact
duplicates are linked to the first copy, never deleted. Work goes
in small steps that can stop and start again: each file is counted
and read in its own transaction, so a cut connection never loses
or doubles a page.

The count table, which must add up or the batch is NOT COMPLETE:

    files_received = files_stored + files_duplicate + files_held
    pages_found    = pages_read + pages_unreadable + pages_not_read

- Typed files are read with code. Pictures are never read here:
  where there is no AI they are marked NOT READ and counted that
  way (point 6); with an AI they would be read twice, by two
  different models, and disagreements listed worst first — that
  reader is the front end's, not this module's.
- A saved email (.eml) is a paper; each attachment becomes its own
  paper, linked to its message, and the original file is kept.
- Held, with a plain reason: a file with a password, a broken file,
  a file that isn't what it claims to be (a program wearing a
  paper's name, a ".pdf" with no PDF inside), a packed file that
  unpacks to something huge, and a page whose words are hidden
  (white text on white — words meant for an AI, not a person).
- Space (point 9): a shrunk photo is about 0.75 MB, so the person
  is told BEFORE a batch starts whether the device has room.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import io
import re
import sqlite3
import zipfile

PHOTO_BYTES = 750_000          # one shrunk photo, point 9
ZIP_TOTAL_CAP = 50_000_000     # a packed file may not unpack past this
_PDF_PAGE = re.compile(rb"/Type\s*/Page[^s]")
_PDF_TEXT = re.compile(rb"\((?:[^()\\]|\\.)*\)\s*Tj")
_PDF_ENCRYPT = re.compile(rb"/Encrypt\b")
_PDF_WHITE = re.compile(rb"1\s+1\s+1\s+rg")
_PROGRAM_MAGIC = (b"MZ", b"\x7fELF")
_PAPER_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".eml"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ingest_batches (
    id INTEGER PRIMARY KEY,
    case_id TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS ingest_files (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL,
    case_id TEXT NOT NULL,
    name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,          -- stored | duplicate | held
    reason TEXT NOT NULL DEFAULT '',
    link_to INTEGER,               -- duplicate -> first copy; attachment -> message
    pages INTEGER NOT NULL DEFAULT 0,
    pages_read INTEGER NOT NULL DEFAULT 0,
    pages_unreadable INTEGER NOT NULL DEFAULT 0,
    pages_not_read INTEGER NOT NULL DEFAULT 0,
    processed INTEGER NOT NULL DEFAULT 0,
    data BLOB NOT NULL
);
"""


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _ext(name: str) -> str:
    dot = name.rfind(".")
    return name[dot:].lower() if dot >= 0 else ""


def _classify(name: str, data: bytes) -> tuple[str, str]:
    """(kind, held_reason). kind is '' when the file is held."""
    ext = _ext(name)
    if data[:2] in _PROGRAM_MAGIC or data[:4] == b"\x7fELF":
        if ext in _PAPER_EXTS or not ext:
            return "", ("isn't what it claims to be — it looks like "
                        "a program, not a paper")
        return "", "a program, not a paper"
    if data[:4] == b"%PDF":
        if _PDF_ENCRYPT.search(data):
            return "", "has a password — take the password off and send it again"
        if not _PDF_PAGE.search(data):
            return "", "broken — no pages could be found in it"
        return "pdf", ""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "picture", ""
    if data[:3] == b"\xff\xd8\xff":
        return "picture", ""
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                total = sum(info.file_size for info in zf.infolist())
        except zipfile.BadZipFile:
            return "", "broken — the packed file could not be opened"
        if total > ZIP_TOTAL_CAP:
            return "", ("unpacks to something huge "
                        f"({total // 1_000_000} MB) — held, not unpacked")
        return "", "a packed file — unpack it and send the papers inside"
    if ext == ".eml" or (b"\nSubject:" in data[:4096] or data[:5] == b"From:"):
        return "email", ""
    if ext == ".pdf":
        return "", "isn't what it claims to be — it is named .pdf but has no PDF inside"
    if ext in (".png", ".jpg", ".jpeg"):
        return "", "isn't what it claims to be — it is named as a picture but isn't one"
    try:
        data.decode("utf-8")
        return "text", ""
    except UnicodeDecodeError:
        return "", "couldn't be read — not a paper this engine knows"


def _pdf_pages(data: bytes) -> list[bytes]:
    """Split a simple PDF into per-page chunks by its page objects.
    Good enough for counting and for the text each page carries;
    the original bytes are what is kept."""
    marks = [m.start() for m in _PDF_PAGE.finditer(data)]
    pages = []
    for i, start in enumerate(marks):
        end = marks[i + 1] if i + 1 < len(marks) else len(data)
        pages.append(data[start:end])
    return pages


def new_batch(db_path: str, case_id: str) -> int:
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO ingest_batches (case_id) VALUES (?)", (case_id,))
        return int(cur.lastrowid)


def add_file(db_path: str, batch_id: int, case_id: str, name: str,
             data: bytes, link_to: int | None = None) -> dict:
    """One file arrives. Fingerprinted at once; an exact duplicate
    is linked to the first copy and never stored twice."""
    sha = _sha(data)
    with _connect(db_path) as conn:
        first = conn.execute(
            "SELECT id FROM ingest_files WHERE case_id = ? AND sha256 = ? "
            "AND status = 'stored'", (case_id, sha)).fetchone()
        if first is not None:
            cur = conn.execute(
                "INSERT INTO ingest_files (batch_id, case_id, name, sha256,"
                " size, kind, status, reason, link_to, processed, data)"
                " VALUES (?, ?, ?, ?, ?, '', 'duplicate',"
                " 'the same file arrived before — linked, not kept twice',"
                " ?, 1, ?)",
                (batch_id, case_id, name, sha, len(data), int(first[0]),
                 b""))
            return {"file_id": int(cur.lastrowid), "status": "duplicate",
                    "link_to": int(first[0]), "sha256": sha}
        kind, reason = _classify(name, data)
        if not kind:
            cur = conn.execute(
                "INSERT INTO ingest_files (batch_id, case_id, name, sha256,"
                " size, kind, status, reason, link_to, processed, data)"
                " VALUES (?, ?, ?, ?, ?, '', 'held', ?, ?, 1, ?)",
                (batch_id, case_id, name, sha, len(data), reason,
                 link_to, data))
            return {"file_id": int(cur.lastrowid), "status": "held",
                    "reason": reason, "sha256": sha}
        pages = 0
        if kind == "pdf":
            pages = len(_pdf_pages(data))
        elif kind in ("picture", "text", "email"):
            pages = 1
        cur = conn.execute(
            "INSERT INTO ingest_files (batch_id, case_id, name, sha256,"
            " size, kind, status, reason, link_to, pages, processed, data)"
            " VALUES (?, ?, ?, ?, ?, ?, 'stored', '', ?, ?, 0, ?)",
            (batch_id, case_id, name, sha, len(data), kind, link_to,
             pages, data))
        file_id = int(cur.lastrowid)
    if kind == "email":
        _add_attachments(db_path, batch_id, case_id, file_id, data)
    return {"file_id": file_id, "status": "stored", "kind": kind,
            "pages": pages, "sha256": sha}


def _add_attachments(db_path: str, batch_id: int, case_id: str,
                     message_id: int, data: bytes) -> None:
    """Each attachment becomes its own paper, linked to its message."""
    try:
        msg = email.message_from_bytes(data, policy=email.policy.default)
    except Exception:
        return
    if not msg.is_multipart():
        return
    for part in msg.iter_attachments():
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        name = part.get_filename() or "attachment"
        add_file(db_path, batch_id, case_id, name, payload,
                 link_to=message_id)


def _read_file(kind: str, data: bytes) -> tuple[int, int, int, str]:
    """(read, unreadable, not_read, held_reason) for one stored file."""
    if kind == "picture":
        return 0, 0, 1, ""
    if kind in ("text", "email"):
        return 1, 0, 0, ""
    if kind == "pdf":
        read = unreadable = 0
        for page in _pdf_pages(data):
            if _PDF_WHITE.search(page):
                return 0, 0, 0, ("a page has words hidden on it "
                                 "(white text on white) — held for a "
                                 "person to look at")
            if _PDF_TEXT.search(page):
                read += 1
            else:
                unreadable += 1
        return read, unreadable, 0, ""
    return 0, 1, 0, ""


def process_batch(db_path: str, batch_id: int,
                  limit: int | None = None) -> dict:
    """Read pending files, in small steps. Safe to stop and call
    again: a file already processed is never counted twice."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, kind, data FROM ingest_files WHERE batch_id = ? "
            "AND status = 'stored' AND processed = 0 ORDER BY id",
            (batch_id,)).fetchall()
    done = 0
    for file_id, kind, data in rows:
        if limit is not None and done >= limit:
            break
        read, unreadable, not_read, held = _read_file(kind, bytes(data))
        with _connect(db_path) as conn:
            if held:
                conn.execute(
                    "UPDATE ingest_files SET status = 'held', reason = ?,"
                    " pages = 0, processed = 1 WHERE id = ?",
                    (held, file_id))
            else:
                conn.execute(
                    "UPDATE ingest_files SET pages_read = ?,"
                    " pages_unreadable = ?, pages_not_read = ?,"
                    " processed = 1 WHERE id = ?",
                    (read, unreadable, not_read, file_id))
        done += 1
    return counts(db_path, batch_id)


def counts(db_path: str, batch_id: int) -> dict:
    """The count table. The numbers must add up, or NOT COMPLETE."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*), COALESCE(SUM(pages), 0),"
            " COALESCE(SUM(pages_read), 0),"
            " COALESCE(SUM(pages_unreadable), 0),"
            " COALESCE(SUM(pages_not_read), 0),"
            " COALESCE(SUM(processed), 0)"
            " FROM ingest_files WHERE batch_id = ? GROUP BY status",
            (batch_id,)).fetchall()
    out = {"files_received": 0, "files_stored": 0, "files_duplicate": 0,
           "files_held": 0, "pages_found": 0, "pages_read": 0,
           "pages_unreadable": 0, "pages_not_read": 0,
           "files_pending": 0}
    for status, n, pages, read, unreadable, not_read, processed in rows:
        out["files_received"] += n
        out[f"files_{status}"] = n
        if status == "stored":
            out["pages_found"] += pages
            out["pages_read"] += read
            out["pages_unreadable"] += unreadable
            out["pages_not_read"] += not_read
            out["files_pending"] += n - processed
    out["files_add_up"] = (
        out["files_received"] == out["files_stored"]
        + out["files_duplicate"] + out["files_held"])
    out["pages_add_up"] = (
        out["pages_found"] == out["pages_read"] + out["pages_unreadable"]
        + out["pages_not_read"] or out["files_pending"] > 0)
    # While files are pending their pages are not yet split into
    # read / unreadable / not read, so the page table can only be
    # judged once nothing is pending.
    out["complete"] = bool(
        out["files_add_up"] and out["files_pending"] == 0
        and out["pages_found"] == out["pages_read"]
        + out["pages_unreadable"] + out["pages_not_read"])
    out["progress"] = (
        f"{out['pages_read'] + out['pages_unreadable'] + out['pages_not_read']}"
        f" of {out['pages_found']} read. "
        + ("Keep this page open. If you close it, it carries on from "
           "here next time." if out["files_pending"] else
           "This batch is finished."))
    return out


def space_check(photos: int, free_bytes: int) -> dict:
    """Point 9: tell the person BEFORE the batch starts."""
    needed = photos * PHOTO_BYTES
    return {"photos": photos, "needed_bytes": needed,
            "free_bytes": free_bytes, "enough": free_bytes >= needed,
            "line": (f"{photos} photos need about "
                     f"{needed / 1_000_000_000:.1f} GB. "
                     f"This device has {free_bytes / 1_000_000_000:.1f} GB "
                     "free. " + ("That is enough." if free_bytes >= needed
                                  else "That is NOT enough — free some "
                                  "space first; nothing will be half saved."))}


def held_list(db_path: str, batch_id: int) -> list[dict]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT name, reason FROM ingest_files WHERE batch_id = ? "
            "AND status = 'held' ORDER BY id", (batch_id,)).fetchall()
    return [{"name": name, "reason": reason} for name, reason in rows]
