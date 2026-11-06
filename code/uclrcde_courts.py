"""UCLRCDE Batch LS-I: BC court AI-rule cards.

Two verified cards (BC Provincial Court and the Civil Resolution Tribunal) are
stored in the local database and shown with their source. Four items stay on
hold as NOT CHECKED and are never stored or displayed as rules. The output is
procedural legal information, not legal advice.

Python 3.11+ standard library only. No network. Never imports APCCS code.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

import uclrcde_core as core
import uclrcde_oracle as oracle

VERIFIED_BC_COURT_AI_CARDS = (
    {
        "id": "bc_provincial",
        "source_url": "https://provincialcourt.bc.ca/news-notices-policies-and-practice-directions/enews/07-07-2026",
        "verified": "VERIFIED",
        "checked_date": "2026-11-05",
        "points": (
            "Check your material carefully and make sure it's accurate; be extra careful if AI helped make it.",
            "Before accepting what AI says about the law, check it.",
            "Look up any law or judgment it cites and read it yourself.",
            "If an AI summary is inaccurate, don't use it.",
            "CanLII is a good place to search by case name or citation.",
            "Include a hyperlink if possible, and note the section, paragraph or page you quote.",
            "If a judge asks how you used AI, answer truthfully.",
            "You may want to remove personal details about yourself or others before uploading anything to AI.",
        ),
    },
    {
        "id": "civil_resolution_tribunal",
        "source_url": "https://civilresolutionbc.ca/help/can-i-use-ai-tools-in-evidence-and-arguments/",
        "verified": "VERIFIED",
        "checked_date": "2026-11-05",
        "points": (
            "Must not include fake cases or legislation in their arguments, such as those created by an AI tool.",
            "Must not give fake evidence, such as evidence created or altered by an AI tool.",
            "Giving false or misleading information is an offence under the Civil Resolution Tribunal Act.",
            "Unreliable evidence or arguments may mean you might not get the decision you want, and you may be "
            "ordered to pay another participant's legal costs and for their lost time.",
        ),
    },
)

UNVERIFIED_COURT_ITEMS_ON_HOLD = {
    "bc_court_of_appeal": "Registrar's Filing Directive, March 12, 2024, s.7.3 primary text — NOT CHECKED",
    "gerber": "1182573 B.C. Ltd. v. Gerber, 2026 BCCA 399 — NOT CHECKED",
    "crt_standard_rule": "CRT \"Standard Rule 8.3(9)\" — NOT CHECKED",
    "zhang_chen": "Zhang v. Chen, 2024 BCSC 285 — NOT CHECKED",
}

NOT_A_VERIFIED_CARD = "NOT A VERIFIED CARD"
NOTE_HEADING = "Check AI before you use it"
NOTE_ENDING = "Never submit anything without reading it."
NOTICE = core.LEGAL_INFORMATION_NOTICE

# Words that identify each hold item inside a piece of text (case-insensitive).
_HOLD_PATTERNS = {
    "bc_court_of_appeal": re.compile(r"registrar['’]?s\s+filing\s+directive", re.IGNORECASE),
    "gerber": re.compile(r"\bgerber\b|\b2026\s+BCCA\s+399\b", re.IGNORECASE),
    "crt_standard_rule": re.compile(r"standard\s+rule\s+8\.3\s*\(\s*9\s*\)", re.IGNORECASE),
    "zhang_chen": re.compile(r"\bzhang\s+v\.?\s+chen\b|\b2024\s+BCSC\s+285\b", re.IGNORECASE),
}

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS bc_court_ai_cards ("
    "id TEXT PRIMARY KEY, source_url TEXT, points_json TEXT, verified TEXT, checked_date TEXT, rule_hash TEXT)",
    "CREATE TABLE IF NOT EXISTS bc_court_ai_audit ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, note TEXT, sha256 TEXT, ts TEXT)",
)

_PINPOINT = re.compile(
    r"\bparas?\.?\s*\d|\bparagraphs?\s*\d|¶\s*\d|\bat\s+\d|\bpp?\.\s*\d|\bpages?\s+\d"
    r"|\bss?\.\s*\d|\bsections?\s+\d|\bsubsections?\s+\d",
    re.IGNORECASE,
)
_PINPOINT_WINDOW = 60


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _points_hash(points) -> str:
    return _sha256(json.dumps(list(points), ensure_ascii=False))


def _open(db_path):
    conn = core.open_uclrcde_db(db_path)
    try:
        for statement in _SCHEMA:
            conn.execute(statement)
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def _log(conn, action: str, note: str) -> None:
    conn.execute(
        "INSERT INTO bc_court_ai_audit (action, note, sha256, ts) VALUES (?, ?, ?, ?)",
        (action, note, _sha256(note), datetime.now(timezone.utc).replace(microsecond=0).isoformat()),
    )


def _numbered(points) -> list[str]:
    return [f"{number}. {point}" for number, point in enumerate(points, start=1)]


def _verified_row(conn, card_id):
    """Return (row dict, points) for a stored, VERIFIED, untampered card, else None."""
    if not isinstance(card_id, str):
        return None
    row = conn.execute(
        "SELECT id, source_url, points_json, verified, checked_date, rule_hash FROM bc_court_ai_cards WHERE id = ?",
        (card_id,),
    ).fetchone()
    if row is None or row[3] != "VERIFIED":
        return None
    try:
        points = json.loads(row[2])
    except ValueError:
        return None
    if not isinstance(points, list) or _points_hash(points) != row[5]:
        return None
    return {"id": row[0], "source_url": row[1], "verified": row[3], "checked_date": row[4]}, points


def _display(card: dict, points) -> dict:
    shown = dict(card)
    shown["points"] = _numbered(points)
    return shown


# LS-I01
def load_verified_bc_court_ai_cards(db_path) -> list[dict]:
    """Store the VERIFIED court cards if absent and return their display dicts."""
    conn = _open(db_path)
    try:
        shown = []
        with conn:
            for card in VERIFIED_BC_COURT_AI_CARDS:
                if card["verified"] != "VERIFIED":
                    continue
                points = list(card["points"])
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO bc_court_ai_cards (id, source_url, points_json, verified, checked_date, rule_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (card["id"], card["source_url"], json.dumps(points, ensure_ascii=False), card["verified"],
                     card["checked_date"], _points_hash(points)),
                )
                if cursor.rowcount:
                    _log(conn, "CARD LOADED", card["id"])
        for card in VERIFIED_BC_COURT_AI_CARDS:
            found = _verified_row(conn, card["id"])
            if found is not None:
                shown.append(_display(*found))
        return shown
    finally:
        conn.close()


# LS-I02
def display_source(db_path, card_id) -> dict:
    """Show one verified card with numbered points; anything else is IGNORED and logged."""
    conn = _open(db_path)
    try:
        found = _verified_row(conn, card_id)
        if found is None:
            with conn:
                _log(conn, "REFUSED", NOT_A_VERIFIED_CARD)
            return {"status": "IGNORED", "card_id": card_id}
        return _display(*found)
    finally:
        conn.close()


# LS-I03
def check_pinpoint_reminder(db_path, payload_text) -> dict:
    """Remind the person which cited authorities have no section, paragraph or page near them."""
    if not isinstance(payload_text, str):
        raise ValueError("payload_text must be a string")
    citations = oracle.check_citations_in_library(db_path, payload_text)
    ordered = sorted(citations, key=lambda item: item["start"])
    missing = []
    for index, item in enumerate(ordered):
        stop = item["end"] + _PINPOINT_WINDOW
        if index + 1 < len(ordered):
            stop = min(stop, ordered[index + 1]["start"])
        if not _PINPOINT.search(payload_text[item["end"]:stop]):
            missing.append(item["citation"])
    if missing:
        return {"status": "REMINDER", "missing_pinpoints": missing}
    return {"status": "PINPOINT OK"}


# LS-I04
def plain_ai_note(db_path) -> dict:
    """A plain-language note made only from the verified BC Provincial Court points."""
    load_verified_bc_court_ai_cards(db_path)
    conn = _open(db_path)
    try:
        found = _verified_row(conn, "bc_provincial")
    finally:
        conn.close()
    if found is None:
        return {"status": "IGNORED", "card_id": "bc_provincial"}
    points = list(found[1])
    lines = [NOTE_HEADING, ""] + _numbered(points) + ["", NOTE_ENDING]
    return {"status": "OK", "points": points, "note": "\n".join(lines)}


# LS-I05
def check_fake_material_guard(db_path, evidence_text) -> dict:
    """Flag citations not found in the locked library; label hold-list authorities NOT CHECKED."""
    if not isinstance(evidence_text, str):
        raise ValueError("evidence_text must be a string")
    held = [name for name, pattern in _HOLD_PATTERNS.items() if pattern.search(evidence_text)]
    flagged = []
    for item in oracle.check_citations_in_library(db_path, evidence_text):
        if item["status"] == "FOUND_LOCKED":
            continue
        if any(_HOLD_PATTERNS[name].search(item["citation"]) for name in held):
            continue
        flagged.append({"citation": item["citation"], "status": item["status"]})
    not_checked = [{"item": name, "label": UNVERIFIED_COURT_ITEMS_ON_HOLD[name]} for name in held]
    if flagged or not_checked:
        conn = _open(db_path)
        try:
            with conn:
                for item in flagged:
                    _log(conn, "POSSIBLE FAKE", f"{item['citation']} {item['status']}")
                for item in not_checked:
                    _log(conn, "NOT CHECKED", item["item"])
        finally:
            conn.close()
    return {"proceed": not (flagged or not_checked), "flagged": flagged, "not_checked": not_checked}
