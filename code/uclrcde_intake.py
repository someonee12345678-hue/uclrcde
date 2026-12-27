"""B25 job 2 (apccs #598): the way in for papers and laws.

Part A is the "add a law, as a lesson" flow: the official text is locked
first with uclrcde_source_registry.bc_laws_lookup, the person's paste is
compared with it word by word, the date line is recorded with
uclrcde_oracle.record_bc_law_currency and in-force dates with
uclrcde_sources.record_law_section_dates only when the page itself gives
them. A paste that cannot be checked online is saved as NOT CHECKED and
never promotes itself to VERIFIED.

Part B is "add a paper": the original bytes are stored first, under
originals/ in the workspace, named by SHA-256 and read-only, with an
arrival record. Text is read with the standard library only. PDFs and
photos are kept and shown as "Not read yet" until a person types or
pastes the words with a page number.

Inputs: a database path, a workspace folder, made-up or real local data.
Outputs: plain dicts. Errors: ValueError with a plain reason.
Made-up data only in tests. Information, not advice.
"""

from __future__ import annotations

import csv
import email
import hashlib
import io
import json
import os
import re
import stat
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from email import policy
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_source_registry as registry
import uclrcde_sources as sources

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_DOCX_UNPACKED_BYTES = 100 * 1024 * 1024
NOT_READ_YET = "Not read yet"

FRAMEABLE_HOSTS = {"www.bclaws.gov.bc.ca", "bclaws.gov.bc.ca"}
BESIDE_HOSTS = {
    "laws-lois.justice.gc.ca": "Justice Laws",
    "www.canlii.org": "CanLII",
    "canlii.org": "CanLII",
    "www.canlii.ca": "CanLII",
    "canlii.ca": "CanLII",
    "www2.gov.bc.ca": "gov.bc.ca",
    "gov.bc.ca": "gov.bc.ca",
    "www.gov.bc.ca": "gov.bc.ca",
}

LESSON_STEPS = (
    "Open the law on its official page.",
    "Read the date line at the top of the page.",
    "Find your rule on the page.",
    "Read the rule to its last word.",
    "Copy the whole rule.",
    "Paste it into the box below.",
)

_PROGRAM_MAGICS = (b"MZ", b"\x7fELF")
_ARCHIVE_SUFFIXES = (".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".xz", ".bz2")
_PROGRAM_SUFFIXES = (".exe", ".com", ".bat", ".cmd", ".msi", ".scr", ".dll", ".so", ".dylib", ".app", ".deb", ".rpm")
_READABLE_SUFFIXES = (".txt", ".md", ".markdown", ".csv", ".html", ".htm", ".eml", ".docx")
_NOT_READ_SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".heic")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS b25_papers (
    paper_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, doc_id TEXT,
    sha256 TEXT NOT NULL, original_name TEXT NOT NULL, size INTEGER NOT NULL,
    plain_title TEXT NOT NULL, status TEXT NOT NULL, message_paper_id INTEGER,
    created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS b25_arrivals (
    arrival_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, sha256 TEXT NOT NULL,
    original_name TEXT NOT NULL, size INTEGER NOT NULL, from_whom TEXT NOT NULL,
    how_arrived TEXT NOT NULL, arrived_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS b25_law_lessons (
    lesson_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, rule_name TEXT NOT NULL,
    rule_number TEXT NOT NULL, source_url TEXT NOT NULL, paste_text TEXT NOT NULL,
    status TEXT NOT NULL, fetched_on TEXT NOT NULL, created_at TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ensure(db_path) -> None:
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        conn.executescript(_SCHEMA)


def _require_matter(db_path, case_id: str) -> str:
    with closing(core.open_uclrcde_db(db_path)) as conn:
        return core._require_matter(conn, case_id)["matter_id"]


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text")
    return value.strip()


# ---------------------------------------------------------------- lesson plan

def lesson_for_url(source_url: str) -> dict:
    """Plan the two halves of the lesson screen for one official address.

    Inputs: the rule's own official address. Outputs: {framed, open_beside,
    source_name, steps}. BC Laws can be framed; Justice Laws, CanLII and
    gov.bc.ca refuse framing, so the pad opens those beside it instead.
    Errors: ValueError for a non-HTTPS or host-less address.
    """
    if not isinstance(source_url, str):
        raise ValueError("source_url must be text")
    parts = urlsplit(source_url.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("source_url must be an HTTPS address")
    host = parts.hostname.lower()
    framed = host in FRAMEABLE_HOSTS
    beside_name = BESIDE_HOSTS.get(host)
    return {
        "source_url": source_url.strip(),
        "framed": framed,
        "open_beside": not framed,
        "source_name": "BC Laws" if framed else (beside_name or "the official page"),
        "steps": list(LESSON_STEPS),
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


# ---------------------------------------------------------------- word compare

def _words(text: str) -> list:
    return text.split()


def compare_law_paste(official_text: str, paste_text: str) -> dict:
    """Compare a paste with the locked official text, word by word.

    Outputs: {"status": "MATCH"} or {"status": "MISMATCH", "word_number",
    "official_word", "paste_word", "first_different_word"} naming the
    first word that differs (None on the side that ran out of words).
    """
    official, paste = _words(official_text or ""), _words(paste_text or "")
    for index, (left, right) in enumerate(zip(official, paste)):
        if left != right:
            return {"status": "MISMATCH", "word_number": index + 1,
                    "official_word": left, "paste_word": right,
                    "first_different_word": right}
    if len(official) != len(paste):
        index = min(len(official), len(paste))
        longer = official if len(official) > len(paste) else paste
        return {"status": "MISMATCH", "word_number": index + 1,
                "official_word": official[index] if index < len(official) else None,
                "paste_word": paste[index] if index < len(paste) else None,
                "first_different_word": longer[index]}
    return {"status": "MATCH", "word_number": None, "official_word": None,
            "paste_word": None, "first_different_word": None}


# ---------------------------------------------------------------- law lesson

def _save_unchecked_lesson(db_path, case_id, rule_name, rule_number, source_url, paste_text, fetched_on) -> dict:
    _ensure(db_path)
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        cursor = conn.execute(
            "INSERT INTO b25_law_lessons (case_id, rule_name, rule_number, source_url, paste_text, status, fetched_on, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'NOT CHECKED', ?, ?)",
            (case_id, rule_name, rule_number, source_url, paste_text, fetched_on, _now()))
        lesson_id = cursor.lastrowid
    return {"status": "NOT CHECKED", "lesson_id": lesson_id, "rule_name": rule_name,
            "rule_number": rule_number, "source_url": source_url,
            "line": "Saved as NOT CHECKED. It will not turn into VERIFIED by itself; "
                    "check it against the official page when you are back online.",
            "notice": core.LEGAL_INFORMATION_NOTICE}


def finish_law_lesson(db_path, case_id, official_doc_id, *, rule_name, rule_number, source_url,
                      paste_text, paste_date_line, official_date_line, fetched_on, today,
                      checked_by="person", heading=None, twin=None, in_force_from=None,
                      in_force_to=None) -> dict:
    """Finish a lesson whose official text is already locked.

    Inputs: the locked official document id, the rule's name/number/address,
    the paste, the date line the person read on the page (paste_date_line)
    and the date line on the current page (official_date_line). `twin` may be
    {"rule_name", "rule_number", "heading", "text"} for another rule with the
    same heading. In-force dates are recorded only when in_force_from is
    given (the page itself gave them); a date is never filled in.
    Outputs: MATCH / MISMATCH / TWIN_RULE / OLD_DATE_LINE dicts.
    """
    case_id = _require_matter(db_path, case_id)
    rule_name = _text(rule_name, "rule_name")
    rule_number = _text(rule_number, "rule_number")
    lesson_for_url(source_url)
    if not isinstance(paste_text, str) or not paste_text.strip():
        raise ValueError("paste_text must be non-empty text")
    with closing(core.open_uclrcde_db(db_path)) as conn:
        official_text = core._verified_document(conn, official_doc_id)["raw_text"]
    if paste_date_line != official_date_line:
        return {"status": "OLD_DATE_LINE",
                "line": f"The date line you pasted ({paste_date_line}) is not the date line on the "
                        f"current page ({official_date_line}). Nothing was saved. Read the current "
                        f"page and copy the rule again.",
                "current_page": source_url, "current_date_line": official_date_line,
                "rule_name": rule_name, "rule_number": rule_number}
    compared = compare_law_paste(official_text, paste_text)
    if compared["status"] != "MATCH":
        if (isinstance(twin, dict) and twin.get("text") == paste_text
                and heading is not None and twin.get("heading") == heading):
            return {**compared, "status": "TWIN_RULE",
                    "line": f"That paste is {twin.get('rule_name')} {twin.get('rule_number')}, not "
                            f"{rule_name} {rule_number}. Both rules share the heading "
                            f"\"{heading}\". Nothing was saved.",
                    "pasted_rule": {"rule_name": twin.get("rule_name"), "rule_number": twin.get("rule_number")},
                    "wanted_rule": {"rule_name": rule_name, "rule_number": rule_number}}
        return {"status": "MISMATCH",
                "line": f"Word {compared['word_number']} differs: the official page says "
                        f"\"{compared['official_word']}\" and your paste says "
                        f"\"{compared['paste_word']}\". Nothing was saved.",
                **compared}
    oracle.record_bc_law_currency(db_path, official_doc_id, official_date_line, source_url, checked_by, today)
    dates = None
    if in_force_from:
        dates = sources.record_law_section_dates(
            db_path, official_doc_id, rule_number, in_force_from, in_force_to, source_url, checked_by)
    return {"status": "MATCH", "doc_id": official_doc_id, "rule_name": rule_name,
            "rule_number": rule_number, "source_url": source_url,
            "date_line": official_date_line, "fetched_on": fetched_on,
            "in_force_dates": dates,
            "line": f"Saved: {rule_name} {rule_number}, current to {official_date_line}, "
                    f"fetched on {fetched_on}.",
            "notice": core.LEGAL_INFORMATION_NOTICE}


def add_law_lesson(db_path, case_id, *, rule_name, rule_number, source_url, paste_text,
                   paste_date_line, official_date_line, fetched_on, today,
                   approved_by_person=False, base_url=None, clock=None, sleep=None,
                   document=None, online=True, checked_by="person", heading=None,
                   twin=None, in_force_from=None, in_force_to=None) -> dict:
    """Run the whole lesson: lock the official text first, then compare.

    The official text is locked with bc_laws_lookup (it asks before going
    online and stays inside the licence) when `document` (the CiviX index and
    document ids) and `base_url` are given. With no internet (online=False,
    or BC Laws unreachable) the paste is saved as NOT CHECKED.
    """
    case_id = _require_matter(db_path, case_id)
    if not online:
        return _save_unchecked_lesson(db_path, case_id, _text(rule_name, "rule_name"),
                                      _text(rule_number, "rule_number"), source_url,
                                      paste_text, fetched_on)
    if document is None or base_url is None:
        raise ValueError("document and base_url are needed to lock the official text first")
    import time as _time
    locked = registry.bc_laws_lookup(db_path, case_id, None, approved_by_person, base_url,
                                     clock or _time.time, sleep or _time.sleep, document=document)
    if locked["status"] == "UNREACHABLE":
        return _save_unchecked_lesson(db_path, case_id, _text(rule_name, "rule_name"),
                                      _text(rule_number, "rule_number"), source_url,
                                      paste_text, fetched_on)
    if locked["status"] != "LOCKED":
        return {"status": locked["status"], "line": locked.get("message", "The official text was not locked."),
                "notice": core.LEGAL_INFORMATION_NOTICE}
    return finish_law_lesson(db_path, case_id, locked["document"]["doc_id"], rule_name=rule_name,
                             rule_number=rule_number, source_url=source_url, paste_text=paste_text,
                             paste_date_line=paste_date_line, official_date_line=official_date_line,
                             fetched_on=fetched_on, today=today, checked_by=checked_by,
                             heading=heading, twin=twin, in_force_from=in_force_from,
                             in_force_to=in_force_to)


def list_law_lessons(db_path, case_id) -> list:
    """Saved NOT CHECKED lesson pastes for a matter. They never self-promote."""
    _ensure(db_path)
    with closing(core.open_uclrcde_db(db_path)) as conn:
        rows = conn.execute(
            "SELECT lesson_id, rule_name, rule_number, source_url, status, fetched_on "
            "FROM b25_law_lessons WHERE case_id = ? ORDER BY lesson_id", (case_id,)).fetchall()
    return [{"lesson_id": r[0], "rule_name": r[1], "rule_number": r[2], "source_url": r[3],
             "status": r[4], "fetched_on": r[5]} for r in rows]


# ---------------------------------------------------------------- originals

def originals_dir(workspace_dir) -> Path:
    folder = Path(workspace_dir) / "originals"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def store_original_bytes(workspace_dir, data: bytes) -> tuple:
    """Store exact bytes under originals/, named by SHA-256, read-only.

    Outputs: (sha256, path, already_stored). One copy of the bytes is kept
    however many times the same file arrives.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("data must be bytes")
    data = bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    path = originals_dir(workspace_dir) / sha
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError("the stored original no longer matches its SHA-256 name")
        return sha, path, True
    path.write_bytes(data)
    os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    return sha, path, False


def store_original_stream(workspace_dir, chunks, limit=MAX_UPLOAD_BYTES) -> tuple:
    """Stream chunks to disk as they arrive; refuse anything over the limit.

    Outputs: (sha256, path, size, already_stored). The bytes land in a
    temporary file first and are renamed to their SHA-256 only when the
    whole file has arrived, so a cut-off upload leaves no original behind.
    """
    folder = originals_dir(workspace_dir)
    digest = hashlib.sha256()
    size = 0
    temp = folder / f".upload-{os.getpid()}-{digest.hexdigest()[:8]}.part"
    counter = 0
    while temp.exists():
        counter += 1
        temp = folder / f".upload-{os.getpid()}-{counter}.part"
    try:
        with open(temp, "wb") as handle:
            for chunk in chunks:
                if not chunk:
                    continue
                size += len(chunk)
                if size > limit:
                    raise ValueError(f"the file is over the {limit} byte limit")
                digest.update(chunk)
                handle.write(chunk)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    sha = digest.hexdigest()
    path = folder / sha
    if path.exists():
        temp.unlink()
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError("the stored original no longer matches its SHA-256 name")
        return sha, path, size, True
    os.replace(temp, path)
    os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    return sha, path, size, False


def verify_original(workspace_dir, sha256: str) -> bool:
    """True only when the stored bytes still hash to their SHA-256 name."""
    path = originals_dir(workspace_dir) / str(sha256)
    if not path.is_file():
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() == str(sha256)


def verify_all_originals(db_path, case_id, workspace_dir) -> list:
    """One line per stored paper: its plain name and whether it is unchanged."""
    return [{"paper": paper["plain_name"], "sha256": paper["sha256"],
             "unchanged": verify_original(workspace_dir, paper["sha256"])}
            for paper in list_papers(db_path, case_id)]


# ---------------------------------------------------------------- file checks

def _zip_entries(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.infolist()
    except zipfile.BadZipFile:
        return None


def check_file_kind(original_name: str, data: bytes) -> None:
    """Refuse a file that is not what its name says. Errors: ValueError."""
    name = str(original_name or "")
    suffix = Path(name).suffix.lower()
    if suffix in _PROGRAM_SUFFIXES:
        raise ValueError(f"{name}: a program cannot be added as a paper")
    if data[:2] in _PROGRAM_MAGICS or data[:4] == b"\x7fELF" or data.startswith(b"#!"):
        if suffix not in (".py",):
            raise ValueError(f"{name}: the bytes are a program, whatever the name says")
    if suffix == ".pdf" and not data.startswith(b"%PDF"):
        raise ValueError(f"{name}: the bytes are not a PDF")
    if suffix in (".png",) and not data.startswith(b"\x89PNG"):
        raise ValueError(f"{name}: the bytes are not a PNG photo")
    if suffix in (".jpg", ".jpeg") and not data.startswith(b"\xff\xd8\xff"):
        raise ValueError(f"{name}: the bytes are not a JPEG photo")
    if suffix in (".docx", ".zip"):
        entries = _zip_entries(data)
        if entries is None:
            raise ValueError(f"{name}: the bytes are not the archive the name says")
        for entry in entries:
            if Path(entry.filename).suffix.lower() in _ARCHIVE_SUFFIXES:
                raise ValueError(f"{name}: an archive inside an archive is refused ({entry.filename})")
        if suffix == ".docx" and sum(entry.file_size for entry in entries) > MAX_DOCX_UNPACKED_BYTES:
            raise ValueError(f"{name}: the Word file unpacks to more than 100 MB")


# ---------------------------------------------------------------- text reading

class _TextStripper(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        if data.strip():
            self.parts.append(data.strip())


def _docx_text(data: bytes) -> str:
    """Read a .docx with stdlib only: body, footnotes, comments, tracked changes, each marked."""
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    w = "{%s}" % ns["w"]

    def walk(elem, out):
        for child in elem:
            if child.tag == w + "del":
                gone = "".join(node.text or "" for node in child.iter(w + "delText"))
                out.append(f"[tracked deletion: {gone}]")
            elif child.tag == w + "ins":
                added = "".join(node.text or "" for node in child.iter(w + "t"))
                out.append(f"[tracked insertion: {added}]")
            elif child.tag == w + "t":
                out.append(child.text or "")
            elif child.tag == w + "p":
                inner: list = []
                walk(child, inner)
                out.append("".join(inner) + "\n")
            else:
                walk(child, out)

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
        out: list = []
        walk(ElementTree.fromstring(archive.read("word/document.xml")), out)
        text = "".join(out)
        if "word/footnotes.xml" in names:
            root = ElementTree.fromstring(archive.read("word/footnotes.xml"))
            for note in root.findall(w + "footnote"):
                if note.get(w + "type") in ("separator", "continuationSeparator"):
                    continue
                words = "".join(node.text or "" for node in note.iter(w + "t")).strip()
                if words:
                    text += f"\n[footnote: {words}]"
        if "word/comments.xml" in names:
            root = ElementTree.fromstring(archive.read("word/comments.xml"))
            for comment in root.findall(w + "comment"):
                words = "".join(node.text or "" for node in comment.iter(w + "t")).strip()
                if words:
                    text += f"\n[comment: {words}]"
    return text.strip()


def extract_text(original_name: str, data: bytes) -> tuple:
    """Read the words out of one file. Outputs: (text, status).

    status is "READ" with the text, or "NOT_READ" for PDFs and photos,
    which are kept and shown as "Not read yet".
    """
    suffix = Path(str(original_name or "")).suffix.lower()
    if suffix in _NOT_READ_SUFFIXES or suffix in (".zip",):
        return "", "NOT_READ"
    if suffix == ".docx":
        return _docx_text(data), "READ"
    if suffix in (".html", ".htm"):
        stripper = _TextStripper()
        stripper.feed(data.decode("utf-8", errors="replace"))
        return "\n".join(stripper.parts), "READ"
    if suffix == ".csv":
        rows = list(csv.reader(io.StringIO(data.decode("utf-8", errors="replace"))))
        return "\n".join(", ".join(row) for row in rows), "READ"
    if suffix in (".txt", ".md", ".markdown"):
        return data.decode("utf-8", errors="replace"), "READ"
    if suffix == ".eml":
        message = email.message_from_bytes(data, policy=policy.default)
        parts = []
        body = message.get_body(preferencelist=("plain", "html"))
        if body is not None:
            content = body.get_content()
            if body.get_content_type() == "text/html":
                stripper = _TextStripper()
                stripper.feed(content)
                content = "\n".join(stripper.parts)
            parts.append(content)
        return "\n".join(parts).strip(), "READ"
    return "", "NOT_READ"


def _email_attachments(data: bytes) -> list:
    message = email.message_from_bytes(data, policy=policy.default)
    found = []
    for part in message.iter_attachments():
        found.append((part.get_filename() or "attachment", part.get_payload(decode=True) or b""))
    return found


# ---------------------------------------------------------------- papers

def _record_arrival(db_path, case_id, sha, original_name, size, from_whom, how_arrived, arrived_at):
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        conn.execute(
            "INSERT INTO b25_arrivals (case_id, sha256, original_name, size, from_whom, how_arrived, arrived_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (case_id, sha, original_name, size, from_whom or "", how_arrived or "", arrived_at or _now()))


def _insert_paper(db_path, case_id, doc_id, sha, original_name, size, plain_title, status, message_paper_id=None):
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        cursor = conn.execute(
            "INSERT INTO b25_papers (case_id, doc_id, sha256, original_name, size, plain_title, status, message_paper_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (case_id, doc_id, sha, original_name, size, plain_title, status, message_paper_id, _now()))
        return cursor.lastrowid


def paper_counts(db_path, case_id) -> dict:
    """After each add: received, stored, read, not read yet."""
    _ensure(db_path)
    with closing(core.open_uclrcde_db(db_path)) as conn:
        received = conn.execute("SELECT COUNT(*) FROM b25_arrivals WHERE case_id = ?", (case_id,)).fetchone()[0]
        stored = conn.execute("SELECT COUNT(DISTINCT sha256) FROM b25_papers WHERE case_id = ?", (case_id,)).fetchone()[0]
        read = conn.execute("SELECT COUNT(*) FROM b25_papers WHERE case_id = ? AND status = 'READ'", (case_id,)).fetchone()[0]
        not_read = conn.execute("SELECT COUNT(*) FROM b25_papers WHERE case_id = ? AND status = 'NOT_READ'", (case_id,)).fetchone()[0]
    return {"received": received, "stored": stored, "read": read, "not_read_yet": not_read}


def list_papers(db_path, case_id) -> list:
    """Papers under plain names ("Paper 3: letter from the landlord"), never ID codes."""
    _ensure(db_path)
    with closing(core.open_uclrcde_db(db_path)) as conn:
        rows = conn.execute(
            "SELECT paper_id, doc_id, sha256, original_name, size, plain_title, status, message_paper_id "
            "FROM b25_papers WHERE case_id = ? ORDER BY paper_id", (case_id,)).fetchall()
    papers = []
    for number, row in enumerate(rows, start=1):
        papers.append({"paper_id": row[0], "plain_name": f"Paper {number}: {row[5]}",
                       "title": row[5], "doc_id": row[1], "sha256": row[2],
                       "original_name": row[3], "size": row[4],
                       "status": row[6], "line": NOT_READ_YET if row[6] == "NOT_READ" else "Read",
                       "message_paper_id": row[7]})
    return papers


def _add_stored_paper(db_path, case_id, workspace_dir, sha, path, original_name,
                      from_whom, how_arrived, arrived_at, plain_title, message_paper_id=None) -> dict:
    data = path.read_bytes()
    size = len(data)
    _record_arrival(db_path, case_id, sha, original_name, size, from_whom, how_arrived, arrived_at)
    with closing(core.open_uclrcde_db(db_path)) as conn:
        existing = conn.execute(
            "SELECT paper_id FROM b25_papers WHERE case_id = ? AND sha256 = ?", (case_id, sha)).fetchone()
    title = (plain_title or Path(original_name).stem or "paper").strip()
    if existing is not None:
        paper_id = existing[0]
        papers = list_papers(db_path, case_id)
        plain = next(p["plain_name"] for p in papers if p["paper_id"] == paper_id)
        return {"status": "DUPLICATE", "paper_id": paper_id, "plain_name": plain, "sha256": sha,
                "line": f"That file is already here as {plain}. One copy of the bytes is kept; "
                        f"both arrival records are kept.",
                "counts": paper_counts(db_path, case_id), "notice": core.LEGAL_INFORMATION_NOTICE}
    check_file_kind(original_name, data)
    text, status = extract_text(original_name, data)
    doc_id = None
    if status == "READ" and text.strip():
        doc_id = f"PAPER-{sha[:20]}"
        core.ingest_and_lock_legal_source_document(
            db_path, case_id, doc_id, title, text, "OWN_CASE")
    else:
        status = "NOT_READ"
    paper_id = _insert_paper(db_path, case_id, doc_id, sha, original_name, size, title, status, message_paper_id)
    result = {"status": status, "paper_id": paper_id, "doc_id": doc_id, "sha256": sha,
              "plain_name": f"Paper {len(list_papers(db_path, case_id))}: {title}",
              "line": (f"{title}: read and locked." if status == "READ"
                       else f"{title}: {NOT_READ_YET}. Type or paste its words with the page number."),
              "counts": paper_counts(db_path, case_id), "notice": core.LEGAL_INFORMATION_NOTICE}
    if Path(original_name).suffix.lower() == ".eml":
        children = []
        for att_name, att_bytes in _email_attachments(data):
            children.append(add_paper_bytes(db_path, case_id, workspace_dir, att_name, att_bytes,
                                            from_whom, how_arrived, arrived_at, "",
                                            message_paper_id=paper_id))
        result["attachments"] = children
        result["counts"] = paper_counts(db_path, case_id)
    return result


def add_paper_bytes(db_path, case_id, workspace_dir, original_name, data, from_whom="",
                    how_arrived="", arrived_at="", plain_title="", message_paper_id=None) -> dict:
    """Add one paper from bytes: original first, then checks, then reading.

    A refused file (a program, an archive inside an archive, an oversize
    Word unpack) leaves no paper and no stored original behind.
    """
    case_id = _require_matter(db_path, case_id)
    _ensure(db_path)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("the file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"the file is over the {MAX_UPLOAD_BYTES} byte limit")
    original_name = _text(original_name, "original_name")
    sha, path, already = store_original_bytes(workspace_dir, bytes(data))
    try:
        return _add_stored_paper(db_path, case_id, workspace_dir, sha, path, original_name,
                                 from_whom, how_arrived, arrived_at, plain_title, message_paper_id)
    except ValueError:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            kept = conn.execute("SELECT 1 FROM b25_papers WHERE sha256 = ?", (sha,)).fetchone()
        if not already and not kept:
            os.chmod(path, stat.S_IRWXU)
            path.unlink()
        raise


def add_paper_stream(db_path, case_id, workspace_dir, original_name, chunks, from_whom="",
                     how_arrived="", arrived_at="", plain_title="") -> dict:
    """Add one paper from a chunk stream (the upload address): disk first, as it arrives."""
    case_id = _require_matter(db_path, case_id)
    _ensure(db_path)
    original_name = _text(original_name, "original_name")
    sha, path, _size, already = store_original_stream(workspace_dir, chunks)
    try:
        return _add_stored_paper(db_path, case_id, workspace_dir, sha, path, original_name,
                                 from_whom, how_arrived, arrived_at, plain_title)
    except ValueError:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            kept = conn.execute("SELECT 1 FROM b25_papers WHERE sha256 = ?", (sha,)).fetchone()
        if not already and not kept:
            os.chmod(path, stat.S_IRWXU)
            path.unlink()
        raise


def add_typed_words(db_path, case_id, paper_id, words, page_number) -> dict:
    """Type or paste a not-read paper's words, with the page number.

    The words are locked as their own document naming the page, and the
    paper is marked read. The original bytes stay untouched.
    """
    case_id = _require_matter(db_path, case_id)
    _ensure(db_path)
    if not isinstance(words, str) or not words.strip():
        raise ValueError("words must be non-empty text")
    if not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1:
        raise ValueError("page_number must be a whole number from 1")
    with closing(core.open_uclrcde_db(db_path)) as conn:
        row = conn.execute("SELECT sha256, plain_title, status FROM b25_papers WHERE paper_id = ? AND case_id = ?",
                           (paper_id, case_id)).fetchone()
    if row is None:
        raise ValueError("no such paper for this matter")
    sha, title, _status = row
    doc_id = f"PAPER-{sha[:20]}-P{page_number}"
    core.ingest_and_lock_legal_source_document(
        db_path, case_id, doc_id, f"{title} (page {page_number})",
        f"[Words typed from page {page_number}]\n{words.strip()}", "OWN_CASE")
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        conn.execute("UPDATE b25_papers SET status = 'READ', doc_id = COALESCE(doc_id, ?) WHERE paper_id = ?",
                     (doc_id, paper_id))
    return {"status": "READ", "paper_id": paper_id, "doc_id": doc_id,
            "counts": paper_counts(db_path, case_id), "notice": core.LEGAL_INFORMATION_NOTICE}
