"""Legal library pilot: BC Acts as Akoma Ntoso-shaped records built from locked originals (Batch LL-1).

The module gives every Act and version a standard address, finds every provision
of a locked Act and its address, builds an open-standard record (JSON and XML)
that holds offsets into the locked original and never a changed copy of its
words, opens one provision by its address with its words and recorded in-force
dates, and lists which provisions changed between two versions. It works on
public-law text only and never says what a provision means. Nothing goes to a
cloud, an AI or the internet, and no file is written.

Inputs: an identity dict, Act text, a database path and the ids named in each function.
Outputs: plain dicts. Records are kept add-only in the engine's own database.
Errors: ValueError whose message starts with an LL_ code; errors from
uclrcde_core and uclrcde_sources pass through unchanged where a function says so.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import date, datetime

import uclrcde_core as core
import uclrcde_sources as sources

AKN_NAMESPACE = "http://docs.oasis-open.org/legaldocml/ns/akn/3.0"
NAMING_NOTE = (
    "Shaped like the Akoma Ntoso naming convention (/akn/<country>/<type>/<subtype>/<year>/<number>); "
    "NOT CHECKED against the OASIS text."
)
LICENCE_NOTE = (
    "Indigo and Peachjam lend ideas only; no code is copied. "
    "Indigo's licence (LGPL-3+ or the README's GPL): NOT CHECKED."
)
NO_DATES_NOTE = "in-force dates are kept per section"
NOT_CHECKED = "NOT CHECKED"

_IDENTITY_KEYS = {"series", "year", "chapter", "short_title", "version_date", "source_url", "licence"}
_SERIES = ("rsbc", "sbc")
_CHAPTER = re.compile(r"\d[\d.]{0,9}")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MAX_TEXT = 2000000
_LEVELS = ("part", "division", "section", "subsection", "paragraph", "subparagraph")
_PART_LINE = re.compile(r"Part (\d+)(?= |$|—|-)")
_DIVISION_LINE = re.compile(r"Division (\d+)(?= |$|—|-)")
_SECTION_LINE = re.compile(r"(\d+(?:\.\d+)?) (?=[A-Z(])")
_SUBSECTION_AT = re.compile(r"\((\d+)\)")
_LETTER_LABEL = re.compile(r"\(([a-z]+)\)")
_ROMAN = re.compile(r"x{0,3}(?:ix|iv|v?i{0,3})")
_TABLE = """
CREATE TABLE IF NOT EXISTS ll_records (
    record_id INTEGER PRIMARY KEY,
    library_case_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    work_uri TEXT NOT NULL,
    expression_uri TEXT NOT NULL UNIQUE,
    version_date TEXT NOT NULL,
    record_json TEXT NOT NULL,
    record_sha256 TEXT NOT NULL,
    xml_sha256 TEXT NOT NULL,
    provision_count INTEGER NOT NULL,
    public_law_basis TEXT NOT NULL,
    at TEXT NOT NULL
)
"""


def _bad(code: str, why: str) -> ValueError:
    """Inputs: a code and a reason. Outputs: a ValueError whose message starts with the code. Errors: none."""
    return ValueError(f"{code}: {why}")


def _sha(text: str) -> str:
    """Inputs: text. Outputs: its SHA-256 as lowercase hex of the UTF-8 bytes. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    """Inputs: a JSON value. Outputs: its canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _real_date(value: object) -> bool:
    """Inputs: any value. Outputs: True for a real calendar date written YYYY-MM-DD. Errors: none."""
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _check_time(at: object) -> None:
    """Inputs: a time. Outputs: none. Errors: LL_BAD_TIME unless ISO 8601 with an offset."""
    try:
        stamp = datetime.fromisoformat(at) if isinstance(at, str) else None
    except ValueError:
        stamp = None
    if stamp is None or stamp.tzinfo is None:
        raise _bad("LL_BAD_TIME", "the time is ISO 8601 with an offset")


def _in_range(value: object, low: int, high: int) -> bool:
    """Inputs: a value and limits. Outputs: True for text of low to high characters with a visible one. Errors: none."""
    return isinstance(value, str) and low <= len(value) <= high and value.strip() != ""


def build_work_identity(identity: dict) -> dict:
    """Build the three standard addresses of an Act and its version (LL-1-01).

    Inputs: a dict of exactly series (rsbc or sbc), year, chapter, short_title, version_date, source_url and licence.
    Outputs: work_uri, expression_uri, manifestation_uri, country, short_title, version_date, source_url, licence and naming_note.
    Errors: LL_BAD_IDENTITY.
    """
    if not isinstance(identity, dict) or set(identity) != _IDENTITY_KEYS:
        raise _bad("LL_BAD_IDENTITY", "the identity has exactly series, year, chapter, short_title, version_date, source_url and licence")
    year = identity["year"]
    url = identity["source_url"]
    checks = (
        (identity["series"] in _SERIES, "series is rsbc or sbc"),
        (isinstance(year, int) and not isinstance(year, bool) and 1871 <= year <= 2100, "year is a whole number from 1871 to 2100"),
        (isinstance(identity["chapter"], str) and _CHAPTER.fullmatch(identity["chapter"]) is not None, "chapter is 1 to 10 digits and dots, starting with a digit"),
        (_in_range(identity["short_title"], 1, 200), "short_title is 1 to 200 characters"),
        (_real_date(identity["version_date"]), "version_date is a real date written YYYY-MM-DD"),
        (isinstance(url, str) and url.startswith("https://") and len(url) <= 500, "source_url starts with https:// and is at most 500 characters"),
        (_in_range(identity["licence"], 1, 200), "licence is 1 to 200 characters"),
    )
    for passed, why in checks:
        if not passed:
            raise _bad("LL_BAD_IDENTITY", why)
    work_uri = f"/akn/ca-bc/act/{identity['series']}/{year}/{identity['chapter']}"
    expression_uri = f"{work_uri}/eng@{identity['version_date']}"
    return {
        "work_uri": work_uri,
        "expression_uri": expression_uri,
        "manifestation_uri": f"{expression_uri}/!main.xml",
        "country": "ca-bc",
        "short_title": identity["short_title"],
        "version_date": identity["version_date"],
        "source_url": url,
        "licence": identity["licence"],
        "naming_note": NAMING_NOTE,
    }


def _letter_kind(label: str, current: dict) -> str:
    """Inputs: a lowercase bracketed label and the open provisions by level. Outputs: paragraph or subparagraph. Errors: none."""
    numeral = _ROMAN.fullmatch(label) is not None
    paragraph = current.get(4)
    if not numeral or paragraph is None:
        return "paragraph"
    if len(label) > 1:
        return "subparagraph"
    before = paragraph["num"][1:-1]
    if len(before) == 1 and ord(before) == ord(label) - 1:
        return "paragraph"
    return "subparagraph"


def split_act_provisions(text: str) -> dict:
    """Find every provision of an Act and give each a standard address (LL-1-02).

    Inputs: the Act's text. The text is never changed; start and end are character offsets into it.
    Outputs: provisions (eid, kind, num, start, end, end_with_children), counts per kind and unplaced_lines.
    Errors: LL_BAD_TEXT, LL_NO_PROVISIONS, LL_REPEATED_EID.
    """
    if not isinstance(text, str) or not text.strip() or len(text) > _MAX_TEXT:
        raise _bad("LL_BAD_TEXT", "the text is not blank and at most 2,000,000 characters")
    provisions: list[dict] = []
    levels: list[int] = []
    current: dict = {}
    unplaced: list[str] = []
    seen: set[str] = set()
    last_section = (-1, -1)

    def add(kind: str, num: str, eid: str, start: int) -> None:
        """Inputs: a provision's kind, label, address and start. Outputs: none. Errors: LL_REPEATED_EID."""
        nonlocal current
        if eid in seen:
            raise _bad("LL_REPEATED_EID", f"the address {eid} would repeat")
        seen.add(eid)
        level = _LEVELS.index(kind)
        item = {"eid": eid, "kind": kind, "num": num, "start": start, "end": len(text), "end_with_children": len(text)}
        if provisions:
            provisions[-1]["end"] = start
        for index, other in enumerate(provisions):
            if levels[index] >= level and other["end_with_children"] == len(text):
                other["end_with_children"] = start
        provisions.append(item)
        levels.append(level)
        current = {key: value for key, value in current.items() if key < level}
        current[level] = item

    offset = 0
    for line in text.split("\n"):
        start = offset
        offset += len(line) + 1
        part = _PART_LINE.match(line)
        division = _DIVISION_LINE.match(line)
        section = _SECTION_LINE.match(line)
        if part:
            add("part", f"Part {part.group(1)}", f"part_{part.group(1)}", start)
            continue
        if division:
            parent = current.get(0)
            prefix = f"{parent['eid']}__" if parent else ""
            add("division", f"Division {division.group(1)}", f"{prefix}dvs_{division.group(1)}", start)
            continue
        if section:
            pair = tuple(int(piece) for piece in (section.group(1).split(".") + ["0"])[:2])
            if pair > last_section:
                last_section = pair
                add("section", section.group(1), "sec_" + section.group(1).replace(".", "-"), start)
                rest = section.end()
                inner = _SUBSECTION_AT.match(line, rest)
                if inner:
                    add("subsection", inner.group(0), f"{current[2]['eid']}__subsec_{inner.group(1)}", start + rest)
                continue
        inner = _SUBSECTION_AT.match(line)
        if inner and 2 in current:
            add("subsection", inner.group(0), f"{current[2]['eid']}__subsec_{inner.group(1)}", start)
            continue
        letters = _LETTER_LABEL.match(line)
        if letters and 2 in current:
            label = letters.group(1)
            if _letter_kind(label, current) == "subparagraph":
                add("subparagraph", letters.group(0), f"{current[4]['eid']}__subpara_{label}", start)
            else:
                parent = current.get(3) or current[2]
                add("paragraph", letters.group(0), f"{parent['eid']}__para_{label}", start)
            continue
        if not provisions and line.strip():
            unplaced.append(line)
    counts = {kind: sum(1 for item in provisions if item["kind"] == kind) for kind in _LEVELS}
    if counts["section"] == 0:
        raise _bad("LL_NO_PROVISIONS", "no section was found")
    return {"provisions": provisions, "counts": counts, "unplaced_lines": unplaced}


def _own_text(text: str, item: dict) -> str:
    """Inputs: the Act's text and one provision. Outputs: its own words, label and outer spaces taken off. Errors: none."""
    words = text[item["start"]:item["end"]]
    words = words[len(item["num"]):] if words.startswith(item["num"]) else words
    words = words.strip()
    if item["kind"] in ("part", "division") and words[:1] in ("—", "-"):
        words = words[1:].lstrip()
    return words


def _build_xml(text: str, ids: dict, provisions: list) -> str:
    """Inputs: the Act's text, the three addresses with dates and the provisions. Outputs: the Akoma Ntoso XML text. Errors: none."""
    root = ET.Element("akomaNtoso", {"xmlns": AKN_NAMESPACE})
    act = ET.SubElement(root, "act")
    identification = ET.SubElement(ET.SubElement(act, "meta"), "identification")
    for name, address in (("FRBRWork", ids["work_uri"]), ("FRBRExpression", ids["expression_uri"]), ("FRBRManifestation", ids["manifestation_uri"])):
        level = ET.SubElement(identification, name)
        ET.SubElement(level, "FRBRthis", {"value": address})
        ET.SubElement(level, "FRBRuri", {"value": address})
        ET.SubElement(level, "FRBRdate", {"date": ids["version_date"], "name": "version"})
        if name == "FRBRWork":
            ET.SubElement(level, "FRBRcountry", {"value": "ca-bc"})
        if name == "FRBRExpression":
            ET.SubElement(level, "FRBRlanguage", {"language": "eng"})
    body = ET.SubElement(act, "body")
    open_items: list[tuple[int, ET.Element]] = []
    for item in provisions:
        level = _LEVELS.index(item["kind"])
        while open_items and open_items[-1][0] >= level:
            open_items.pop()
        parent = open_items[-1][1] if open_items else body
        element = ET.SubElement(parent, item["kind"], {"eId": item["eid"]})
        ET.SubElement(element, "num").text = item["num"]
        ET.SubElement(ET.SubElement(element, "content"), "p").text = _own_text(text, item)
        open_items.append((level, element))
    return ET.tostring(root, encoding="unicode")


def _public_law_basis(conn: sqlite3.Connection, doc_id: str) -> str:
    """Inputs: an open connection and a document id. Outputs: the provenance table that holds the document, or NOT CHECKED. Errors: none."""
    for table in ("source_provenance", "official_law_provenance"):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is None:
            continue
        if conn.execute(f"SELECT 1 FROM {table} WHERE doc_id = ? LIMIT 1", (doc_id,)).fetchone() is not None:
            return table
    return NOT_CHECKED


def _locked_original(conn: sqlite3.Connection, doc_id: str) -> tuple:
    """Inputs: an open connection and a document id. Outputs: its (case_id, raw_text, sha256) row, or None. Errors: none."""
    return conn.execute("SELECT case_id, raw_text, sha256 FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()


def build_library_record(db_path: str, library_case_id: str, doc_id: str, identity: dict, at: str) -> dict:
    """Build and keep the open-standard record of one locked Act version (LL-1-03).

    Inputs: the database path, the library matter's id, the locked original's id, an identity (see build_work_identity) and a time with an offset.
    Outputs: record_id, work_uri, expression_uri, provision_count, record_sha256, xml_text, xml_sha256, public_law_basis, already_recorded and licence_note.
    Errors: LL_NOT_LOCKED, LL_ORIGINAL_CHANGED, LL_EXPRESSION_EXISTS, LL_BAD_TIME, LL_BAD_IDENTITY, LL_BAD_TEXT, LL_NO_PROVISIONS, LL_REPEATED_EID; core's errors pass through.
    """
    _check_time(at)
    ids = build_work_identity(identity)
    conn = core.open_uclrcde_db(db_path)
    try:
        row = _locked_original(conn, doc_id) if isinstance(doc_id, str) else None
        if row is None or row[0] != library_case_id:
            raise _bad("LL_NOT_LOCKED", "the document is not a locked original of the library matter")
        text = row[1]
        if _sha(text) != row[2]:
            raise _bad("LL_ORIGINAL_CHANGED", "the locked original no longer matches its sealed SHA-256")
        provisions = split_act_provisions(text)["provisions"]
        record = {"akomaNtoso": {"act": {
            "meta": {
                "identification": {
                    "FRBRWork": {"this": ids["work_uri"], "country": "ca-bc", "name": ids["short_title"]},
                    "FRBRExpression": {"this": ids["expression_uri"], "language": "eng", "date": ids["version_date"]},
                    "FRBRManifestation": {"this": ids["manifestation_uri"]},
                },
                "source": {"doc_id": doc_id, "sha256": row[2], "source_url": ids["source_url"], "licence": ids["licence"]},
            },
            "body": provisions,
        }}}
        record_json = _canonical(record)
        xml_text = _build_xml(text, ids, provisions)
        basis = _public_law_basis(conn, doc_id)
        conn.execute(_TABLE)
        old = conn.execute(
            "SELECT record_id, library_case_id, doc_id, record_sha256, xml_sha256, provision_count, public_law_basis FROM ll_records WHERE expression_uri = ?",
            (ids["expression_uri"],),
        ).fetchone()
        if old is not None:
            if old[1:5] != (library_case_id, doc_id, _sha(record_json), _sha(xml_text)):
                raise _bad("LL_EXPRESSION_EXISTS", "this expression is already recorded from other words or another document")
            record_id, already, basis = old[0], True, old[6]
        else:
            try:
                with conn:
                    cursor = conn.execute(
                        "INSERT INTO ll_records (library_case_id, doc_id, work_uri, expression_uri, version_date, record_json, record_sha256, "
                        "xml_sha256, provision_count, public_law_basis, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (library_case_id, doc_id, ids["work_uri"], ids["expression_uri"], ids["version_date"], record_json,
                         _sha(record_json), _sha(xml_text), len(provisions), basis, at),
                    )
            except sqlite3.IntegrityError as error:
                raise _bad("LL_EXPRESSION_EXISTS", "this expression is already recorded") from error
            record_id, already = cursor.lastrowid, False
    finally:
        conn.close()
    return {
        "record_id": record_id,
        "work_uri": ids["work_uri"],
        "expression_uri": ids["expression_uri"],
        "provision_count": len(provisions),
        "record_sha256": _sha(record_json),
        "xml_text": xml_text,
        "xml_sha256": _sha(xml_text),
        "public_law_basis": basis,
        "already_recorded": already,
        "licence_note": LICENCE_NOTE,
    }


def _newest_record(db_path: str, expression_uri: object) -> tuple:
    """Inputs: the database path and an expression address. Outputs: (record dict, doc_id, original text). Errors: LL_UNKNOWN_EXPRESSION, LL_ORIGINAL_CHANGED."""
    conn = core.open_uclrcde_db(db_path)
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'll_records'").fetchone() is None:
            raise _bad("LL_UNKNOWN_EXPRESSION", "no library record is kept for this expression")
        row = conn.execute(
            "SELECT record_json, doc_id FROM ll_records WHERE expression_uri = ? ORDER BY record_id DESC LIMIT 1", (expression_uri,)
        ).fetchone()
        if row is None:
            raise _bad("LL_UNKNOWN_EXPRESSION", "no library record is kept for this expression")
        original = _locked_original(conn, row[1])
    finally:
        conn.close()
    record = json.loads(row[0])
    if original is None or _sha(original[1]) != original[2] or original[2] != record["akomaNtoso"]["act"]["meta"]["source"]["sha256"]:
        raise _bad("LL_ORIGINAL_CHANGED", "the locked original no longer matches the record")
    return record, row[1], original[1]


def look_up_provision(db_path: str, expression_uri: str, eid: str, on_date: str | None) -> dict:
    """Open one provision by its address: its exact words, its source and its recorded in-force status (LL-1-04).

    Inputs: the database path, an expression address, a provision address and a date (or None for no date check).
    Outputs: expression_uri, eid, kind, num, text, quote_check, in_force (None without a date, or for a part or division), in_force_note, source and notice.
    Errors: LL_UNKNOWN_EXPRESSION, LL_UNKNOWN_EID, LL_BAD_DATE, LL_ORIGINAL_CHANGED.
    """
    if on_date is not None and not _real_date(on_date):
        raise _bad("LL_BAD_DATE", "on_date is a real date written YYYY-MM-DD")
    record, doc_id, original = _newest_record(db_path, expression_uri)
    act = record["akomaNtoso"]["act"]
    body = act["body"]
    item = next((entry for entry in body if entry["eid"] == eid), None)
    if item is None:
        raise _bad("LL_UNKNOWN_EID", "this expression has no provision with that address")
    words = original[item["start"]:item["end_with_children"]].strip()
    quote_check = sources.verify_quote_in_locked_document(db_path, doc_id, words)
    if quote_check.get("verified") is not True:
        raise _bad("LL_ORIGINAL_CHANGED", "the provision's words are not found in the locked original")
    in_force, note = None, None
    if on_date is not None:
        if item["kind"] in ("part", "division"):
            note = NO_DATES_NOTE
        else:
            section = next(entry for entry in body if entry["eid"] == eid.split("__")[0])
            in_force = sources.check_section_in_force_on(db_path, doc_id, section["num"], on_date)
    return {
        "expression_uri": expression_uri,
        "eid": eid,
        "kind": item["kind"],
        "num": item["num"],
        "text": words,
        "quote_check": quote_check,
        "in_force": in_force,
        "in_force_note": note,
        "source": dict(act["meta"]["source"]),
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def compare_expressions(db_path: str, older_uri: str, newer_uri: str) -> dict:
    """List which provisions changed between two recorded versions of one Act (LL-1-05).

    Inputs: the database path and the addresses of an older and a newer expression of the same work.
    Outputs: work_uri, older, newer, counts (SAME, CHANGED, ADDED, REMOVED), changes, lines and notice. It says what changed in the words, never what the change means.
    Errors: LL_UNKNOWN_EXPRESSION, LL_DIFFERENT_WORKS, LL_BAD_ORDER, LL_ORIGINAL_CHANGED.
    """
    old_record, old_doc, old_text = _newest_record(db_path, older_uri)
    new_record, new_doc, new_text = _newest_record(db_path, newer_uri)
    old_ident = old_record["akomaNtoso"]["act"]["meta"]["identification"]
    new_ident = new_record["akomaNtoso"]["act"]["meta"]["identification"]
    old_work = old_ident["FRBRWork"]["this"]
    if old_work != new_ident["FRBRWork"]["this"]:
        raise _bad("LL_DIFFERENT_WORKS", "the two expressions are not versions of the same work")
    old_date = old_ident["FRBRExpression"]["date"]
    new_date = new_ident["FRBRExpression"]["date"]
    if not old_date < new_date:
        raise _bad("LL_BAD_ORDER", "the older expression's version date must be earlier")

    def words(record: dict, text: str) -> dict:
        """Inputs: a record and its original text. Outputs: each address with its own words, spaces made single. Errors: none."""
        return {entry["eid"]: " ".join(_own_text(text, entry).split()) for entry in record["akomaNtoso"]["act"]["body"]}

    before, after = words(old_record, old_text), words(new_record, new_text)
    changes = []
    counts = {"SAME": 0, "CHANGED": 0, "ADDED": 0, "REMOVED": 0}
    for eid, now in after.items():
        state = "ADDED" if eid not in before else ("SAME" if before[eid] == now else "CHANGED")
        counts[state] += 1
        if state != "SAME":
            changes.append({"eid": eid, "state": state})
    for eid in before:
        if eid not in after:
            counts["REMOVED"] += 1
            changes.append({"eid": eid, "state": "REMOVED"})
    return {
        "work_uri": old_work,
        "older": {"expression_uri": older_uri, "version_date": old_date, "doc_id": old_doc},
        "newer": {"expression_uri": newer_uri, "version_date": new_date, "doc_id": new_doc},
        "counts": counts,
        "changes": changes,
        "lines": [f"{entry['eid']}: {entry['state']}" for entry in changes],
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }
