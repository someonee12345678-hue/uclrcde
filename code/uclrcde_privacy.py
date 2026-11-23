"""Personal-information check and a person's review before anything leaves the phone (Batch SL-2, safety layer S4).

The module reads a person's privacy settings, finds personal words in a text by
plain rules anyone can read, builds a copy with the personal parts taken out,
lists every release request in the engine's own database (add-only), and marks a
release as allowed only when a named person looked at exactly that text. Code
never sends anything. The rules catch patterns, not meaning: the person's own
review is the real check.

Inputs: a settings JSON text, texts, a database path and the requests named in each function.
Outputs: plain dicts. Nothing is written to a file and no AI model is used.
Errors: ValueError whose message starts with a PV_ code; errors from uclrcde_core pass through unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime

import uclrcde_core as core
import uclrcde_ui_review as review

PV_KINDS = ("EMAIL", "PHONE", "POSTAL_CODE", "SIN", "CARD", "BIRTH_DATE", "STREET_ADDRESS")

_KIND_ORDER = ("NAME", "TERM") + PV_KINDS
_SETTINGS_KEYS = ("names", "terms", "kinds", "max_chars")
_DEFAULT_MAX_CHARS = 200000
_MAX_CHARS_LIMIT = 2000000
_MAX_LIST = 200
_TEXT_MIN = 2
_TEXT_MAX = 80
_LABEL_MAX = 200
_PERSON_MAX = 80
_NAME_PUNCTUATION = ".'-"

_STATUS_NEEDS_REVIEW = "NEEDS_REVIEW"
_DECISIONS = ("RELEASE", "HOLD")
_REASON_CHANGED = "the text changed after the request; make a new request"

_WORDS = {
    "NAME": ("name", "names"),
    "TERM": ("listed word", "listed words"),
    "EMAIL": ("email address", "email addresses"),
    "PHONE": ("phone number", "phone numbers"),
    "POSTAL_CODE": ("postal code", "postal codes"),
    "SIN": ("SIN", "SINs"),
    "CARD": ("card number", "card numbers"),
    "BIRTH_DATE": ("birth date", "birth dates"),
    "STREET_ADDRESS": ("street address", "street addresses"),
}

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)")
_POSTAL = re.compile(r"\b[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z] ?\d[ABCEGHJ-NPRSTV-Z]\d\b", re.IGNORECASE)
_SIN = re.compile(r"(?<!\d)(?:\d{3} \d{3} \d{3}|\d{3}-\d{3}-\d{3}|\d{9})(?!\d)")
_CARD = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
_BIRTH_TRIGGER = re.compile(r"\bborn\b|\bDOB\b|\bD\.O\.B\.|\bdate of birth\b", re.IGNORECASE)
_MONTHS = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December"
    r"|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?"
)
_BIRTH_DATE_TEXT = re.compile(
    r"(?<!\d)(?:\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"|" + _MONTHS + r" (?:0?[1-9]|[12]\d|3[01]), \d{4})(?!\d)",
    re.IGNORECASE,
)
_BIRTH_WINDOW = 30
_STREET = re.compile(
    r"\b\d{1,6}(?: [A-Za-z][A-Za-z.'-]*){1,4}? "
    r"(?:Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Boulevard|Blvd|Way|Crescent|Cres|Lane|Ln|Court|Ct|Place|Pl)\b",
    re.IGNORECASE,
)
_SPACE_RUN = re.compile(r" +")

_REQUEST_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS pv_release_requests("
    "request_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, what TEXT NOT NULL, destination TEXT NOT NULL, "
    "text_sha256 TEXT NOT NULL, chars INTEGER NOT NULL, counts_json TEXT NOT NULL, clean INTEGER NOT NULL, "
    "at TEXT NOT NULL, row_sha256 TEXT NOT NULL)"
)
_DECISION_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS pv_release_decisions("
    "decision_id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL UNIQUE, decision TEXT NOT NULL, "
    "reviewed_by TEXT NOT NULL, accept_findings INTEGER NOT NULL, text_sha256 TEXT NOT NULL, "
    "allowed INTEGER NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL)"
)


def _bad(code: str, detail: str) -> ValueError:
    """Make a PV_ error. Inputs: a PV_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Inputs: text. Outputs: its SHA-256 as lowercase hex. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_time(at: object) -> datetime:
    """Inputs: a time. Outputs: the parsed time. Errors: PV_BAD_TIME when it is not ISO 8601 text with an offset."""
    try:
        if isinstance(at, str) and "T" in at:
            moment = datetime.fromisoformat(at)
            if moment.tzinfo is not None:
                return moment
    except ValueError:
        pass
    raise _bad("PV_BAD_TIME", "the time must be ISO 8601 text with an offset")


def _check_label(value: object, field: str, limit: int, code: str) -> str:
    """Inputs: a value, its field name, a length limit and an error code. Outputs: the text. Errors: the given code."""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise _bad(code, f"{field} must be text of 1 to {limit} characters")
    return value


def _has_control(text: str) -> bool:
    """Inputs: text. Outputs: True when it holds a control character. Errors: none."""
    return any(ord(char) < 32 or ord(char) == 127 for char in text)


def _check_name(value: object) -> str:
    """Inputs: a name. Outputs: the name. Errors: PV_BAD_SETTINGS when it is not 2 to 80 letters, spaces, . ' or -."""
    if not isinstance(value, str) or not _TEXT_MIN <= len(value) <= _TEXT_MAX:
        raise _bad("PV_BAD_SETTINGS", "a name must be 2 to 80 characters")
    if not all(char.isalpha() or char == " " or char in _NAME_PUNCTUATION for char in value):
        raise _bad("PV_BAD_SETTINGS", "a name holds only letters, spaces, . ' and -")
    if not any(char.isalpha() for char in value):
        raise _bad("PV_BAD_SETTINGS", "a name must hold a letter")
    return value


def _check_term(value: object) -> str:
    """Inputs: a listed word. Outputs: the text. Errors: PV_BAD_SETTINGS when it is not 2 to 80 characters without control characters."""
    if not isinstance(value, str) or not _TEXT_MIN <= len(value) <= _TEXT_MAX or _has_control(value) or not value.strip():
        raise _bad("PV_BAD_SETTINGS", "a listed word must be 2 to 80 characters with no control character")
    return value


def _check_list(value: object, field: str) -> list:
    """Inputs: a value and its field name. Outputs: the list. Errors: PV_BAD_SETTINGS when it is not a list of at most 200."""
    if not isinstance(value, list) or len(value) > _MAX_LIST:
        raise _bad("PV_BAD_SETTINGS", f"{field} must be a list of at most {_MAX_LIST}")
    return value


def _check_values(names: object, terms: object, kinds: object, max_chars: object) -> dict:
    """The one shared checker for settings. Inputs: the four values. Outputs: the checked, sorted settings. Errors: PV_BAD_SETTINGS."""
    names = [_check_name(item) for item in _check_list(names, "names")]
    terms = [_check_term(item) for item in _check_list(terms, "terms")]
    seen: set = set()
    for item in names + terms:
        folded = item.casefold()
        if folded in seen:
            raise _bad("PV_BAD_SETTINGS", "a name or listed word is repeated")
        seen.add(folded)
    kinds = _check_list(kinds, "kinds")
    if any(not isinstance(item, str) or item not in PV_KINDS for item in kinds) or len(set(kinds)) != len(kinds):
        raise _bad("PV_BAD_SETTINGS", "kinds must be built-in kinds, each once")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 1 <= max_chars <= _MAX_CHARS_LIMIT:
        raise _bad("PV_BAD_SETTINGS", "max_chars must be a whole number from 1 to 2000000")
    return {
        "names": sorted(names, key=str.casefold),
        "terms": sorted(terms, key=str.casefold),
        "kinds": [kind for kind in PV_KINDS if kind in kinds],
        "max_chars": max_chars,
    }


def _check_settings(settings: object) -> dict:
    """Inputs: the result of load_privacy_settings. Outputs: the checked settings. Errors: PV_BAD_SETTINGS."""
    if not isinstance(settings, dict) or any(key not in settings for key in _SETTINGS_KEYS):
        raise _bad("PV_BAD_SETTINGS", "settings must be the result of load_privacy_settings")
    if set(settings) - set(_SETTINGS_KEYS) - {"defaults_used"}:
        raise _bad("PV_BAD_SETTINGS", "settings hold an unknown key")
    return _check_values(settings["names"], settings["terms"], settings["kinds"], settings["max_chars"])


def load_privacy_settings(settings_json: str) -> dict:
    """Read the person's privacy settings (SL-2-01).

    Inputs: one JSON object with the optional keys names, terms, kinds and max_chars.
    Outputs: {"names", "terms", "kinds", "max_chars", "defaults_used"}; names and terms sorted, kinds in PV_KINDS order.
    Errors: PV_BAD_SETTINGS for text that is not a JSON object, an unknown key, a wrong type, a bool where a number is wanted, a value out of range or a repeat.
    """
    try:
        data = json.loads(settings_json) if isinstance(settings_json, str) else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise _bad("PV_BAD_SETTINGS", "settings must be one JSON object")
    unknown = sorted(set(data) - set(_SETTINGS_KEYS))
    if unknown:
        raise _bad("PV_BAD_SETTINGS", f"unknown key {unknown[0]!r}")
    defaults = {"names": [], "terms": [], "kinds": list(PV_KINDS), "max_chars": _DEFAULT_MAX_CHARS}
    used = sorted(key for key in _SETTINGS_KEYS if key not in data)
    checked = _check_values(*[data.get(key, defaults[key]) for key in _SETTINGS_KEYS])
    checked["defaults_used"] = used
    return checked


def _luhn_ok(digits: str) -> bool:
    """Inputs: a string of digits. Outputs: True when it passes the Luhn check. Errors: none."""
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _digits(text: str) -> str:
    """Inputs: text. Outputs: only its digits. Errors: none."""
    return "".join(char for char in text if char.isdigit())


def _whole_words(phrase: str) -> re.Pattern:
    """Inputs: a name or listed word. Outputs: a pattern for it as whole words, ignoring case. Errors: none."""
    parts = [re.escape(part) for part in _SPACE_RUN.split(phrase)]
    return re.compile(r"\b" + " +".join(parts) + r"\b", re.IGNORECASE)


def _spans_of(kind: str, text: str, norm: dict) -> list:
    """Inputs: a kind, the text and the checked settings. Outputs: (start, end) spans for that kind. Errors: none."""
    if kind == "NAME":
        return [m.span() for name in norm["names"] for m in _whole_words(name).finditer(text)]
    if kind == "TERM":
        return [m.span() for term in norm["terms"] for m in _whole_words(term).finditer(text)]
    if kind == "EMAIL":
        return [m.span() for m in _EMAIL.finditer(text)]
    if kind == "PHONE":
        return [m.span() for m in _PHONE.finditer(text)]
    if kind == "POSTAL_CODE":
        return [m.span() for m in _POSTAL.finditer(text)]
    if kind == "SIN":
        return [m.span() for m in _SIN.finditer(text) if _luhn_ok(_digits(m.group()))]
    if kind == "CARD":
        return [m.span() for m in _CARD.finditer(text) if _luhn_ok(_digits(m.group()))]
    if kind == "STREET_ADDRESS":
        return [m.span() for m in _STREET.finditer(text)]
    spans = set()
    for trigger in _BIRTH_TRIGGER.finditer(text):
        found = _BIRTH_DATE_TEXT.search(text, trigger.end())
        if found and found.start() - trigger.end() <= _BIRTH_WINDOW:
            spans.add(found.span())
    return sorted(spans)


def _preview(piece: str) -> str:
    """Inputs: found text. Outputs: its first 2 characters, an ellipsis and its length (rule 29). Errors: none."""
    return f"{piece[:2]}… ({len(piece)} chars)"


def _find(text: str, norm: dict, limit: bool) -> dict:
    """Inputs: text, checked settings and whether to enforce max_chars. Outputs: the SL-2-02 result. Errors: PV_BAD_TEXT."""
    if not isinstance(text, str):
        raise _bad("PV_BAD_TEXT", "the text must be text")
    if limit and len(text) > norm["max_chars"]:
        raise _bad("PV_BAD_TEXT", f"the text is longer than {norm['max_chars']} characters")
    kinds = []
    if norm["names"]:
        kinds.append("NAME")
    if norm["terms"]:
        kinds.append("TERM")
    kinds.extend(norm["kinds"])
    candidates = []
    for kind in kinds:
        for start, end in _spans_of(kind, text, norm):
            candidates.append((-(end - start), _KIND_ORDER.index(kind), start, end, kind))
    kept: list = []
    for _, _, start, end, kind in sorted(candidates):
        if all(end <= other[0] or other[1] <= start for other in kept):
            kept.append((start, end, kind))
    findings = [
        {"kind": kind, "start": start, "end": end, "preview": _preview(text[start:end])}
        for start, end, kind in sorted(kept)
    ]
    counts = {kind: 0 for kind in kinds}
    for item in findings:
        counts[item["kind"]] += 1
    return {"findings": findings, "counts": counts, "clean": not findings, "chars": len(text)}


def find_personal_information(text: str, settings: dict) -> dict:
    """Find the personal words in a text by plain rules (SL-2-02).

    Inputs: a text and the result of load_privacy_settings.
    Outputs: {"findings": [{"kind", "start", "end", "preview"}], "counts", "clean", "chars"}; a preview shows only the first 2 characters and the length.
    Errors: PV_BAD_TEXT (not text, or longer than max_chars); PV_BAD_SETTINGS.
    """
    return _find(text, _check_settings(settings), True)


def _check_keep_kinds(keep_kinds: object) -> list:
    """Inputs: the kinds to leave in. Outputs: the list. Errors: PV_BAD_KINDS when not a list of known kinds, each once."""
    if not isinstance(keep_kinds, list) or any(not isinstance(item, str) or item not in _KIND_ORDER for item in keep_kinds):
        raise _bad("PV_BAD_KINDS", "keep_kinds must be a list of known kinds")
    if len(set(keep_kinds)) != len(keep_kinds):
        raise _bad("PV_BAD_KINDS", "a kind is repeated")
    return list(keep_kinds)


def build_redacted_copy(text: str, settings: dict, keep_kinds: list) -> dict:
    """Build a copy with the personal parts taken out and prove none is left (SL-2-03).

    Inputs: a text, the result of load_privacy_settings, and the kinds the person chose to leave in.
    Outputs: {"text", "text_sha256", "source_sha256", "replaced": {kind: n}, "kept": {kind: n}}.
    Errors: PV_BAD_TEXT; PV_BAD_SETTINGS; PV_BAD_KINDS; PV_REDACTION_INCOMPLETE when a kind not kept is still found.
    """
    norm = _check_settings(settings)
    keep = _check_keep_kinds(keep_kinds)
    first = _find(text, norm, True)
    pieces = text
    replaced: dict = {}
    kept: dict = {}
    for item in reversed(first["findings"]):
        if item["kind"] in keep:
            kept[item["kind"]] = kept.get(item["kind"], 0) + 1
            continue
        pieces = pieces[: item["start"]] + review.REDACTED + pieces[item["end"]:]
        replaced[item["kind"]] = replaced.get(item["kind"], 0) + 1
    again = _find(pieces, norm, False)
    if any(item["kind"] not in keep for item in again["findings"]):
        raise _bad("PV_REDACTION_INCOMPLETE", "a personal part is still in the copy")
    return {
        "text": pieces,
        "text_sha256": _sha(pieces),
        "source_sha256": _sha(text),
        "replaced": dict(sorted(replaced.items())),
        "kept": dict(sorted(kept.items())),
    }


def _open(db_path: str) -> sqlite3.Connection:
    """Inputs: a database path. Outputs: a connection from core with both PV tables ready. Errors: core's ValueErrors unchanged."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.execute(_REQUEST_SCHEMA)
        conn.execute(_DECISION_SCHEMA)
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def _line(counts: dict) -> str:
    """Inputs: counts by kind. Outputs: the plain-English line for the person. Errors: none."""
    items = []
    total = 0
    for kind in _KIND_ORDER:
        number = counts.get(kind, 0)
        if number > 0:
            total += number
            items.append(f"{number} {_WORDS[kind][0 if number == 1 else 1]}")
    if not items:
        return "Before this leaves: nothing personal was found by the rules. A person must still look at it first."
    joined = items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
    verb = "was" if total == 1 else "were"
    return f"Before this leaves: {joined} {verb} found. A person must look at it first."


def record_release_request(db_path: str, case_id: str, outbound: dict, settings: dict, at: str) -> dict:
    """List one text that would leave the phone, with what the rules found (SL-2-04).

    Inputs: a database path, a registered matter id, outbound {"what", "destination", "text"}, the result of load_privacy_settings and a time.
    Outputs: {"request_id", "status": "NEEDS_REVIEW", "text_sha256", "counts", "clean", "line"}; only the text's SHA-256 is kept.
    Errors: PV_BAD_RELEASE; PV_UNKNOWN_MATTER; PV_BAD_TIME; PV_BAD_TEXT; PV_BAD_SETTINGS; core's errors unchanged.
    """
    if not isinstance(outbound, dict) or set(outbound) != {"what", "destination", "text"}:
        raise _bad("PV_BAD_RELEASE", "outbound must be exactly what, destination and text")
    what = _check_label(outbound["what"], "what", _LABEL_MAX, "PV_BAD_RELEASE")
    destination = _check_label(outbound["destination"], "destination", _LABEL_MAX, "PV_BAD_RELEASE")
    if not isinstance(case_id, str) or not case_id.strip():
        raise _bad("PV_UNKNOWN_MATTER", "the matter is not registered")
    _check_time(at)
    norm = _check_settings(settings)
    found = _find(outbound["text"], norm, True)
    text_sha = _sha(outbound["text"])
    row = {
        "case_id": case_id, "what": what, "destination": destination, "text_sha256": text_sha,
        "chars": found["chars"], "counts_json": _canonical(found["counts"]), "clean": 1 if found["clean"] else 0, "at": at,
    }
    row["row_sha256"] = _sha(_canonical(row))
    conn = _open(db_path)
    try:
        matter = conn.execute("SELECT matter_id FROM matters WHERE matter_id = ?", (case_id,)).fetchone()
        if matter is None:
            raise _bad("PV_UNKNOWN_MATTER", "the matter is not registered")
        cursor = conn.execute(
            "INSERT INTO pv_release_requests(case_id, what, destination, text_sha256, chars, counts_json, clean, at, row_sha256) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (case_id, what, destination, text_sha, row["chars"], row["counts_json"], row["clean"], at, row["row_sha256"]),
        )
        conn.commit()
        request_id = cursor.lastrowid
    finally:
        conn.close()
    return {
        "request_id": request_id, "status": _STATUS_NEEDS_REVIEW, "text_sha256": text_sha,
        "counts": found["counts"], "clean": found["clean"], "line": _line(found["counts"]),
    }


def _check_review(review_data: object, requested_at: datetime) -> dict:
    """Inputs: a review and the request's time. Outputs: the review. Errors: PV_BAD_REVIEW for a wrong shape or a time before the request."""
    if not isinstance(review_data, dict) or set(review_data) != {"decision", "reviewed_by", "accept_findings", "at"}:
        raise _bad("PV_BAD_REVIEW", "review must be exactly decision, reviewed_by, accept_findings and at")
    if review_data["decision"] not in _DECISIONS or not isinstance(review_data["accept_findings"], bool):
        raise _bad("PV_BAD_REVIEW", "decision is RELEASE or HOLD and accept_findings is true or false")
    _check_label(review_data["reviewed_by"], "reviewed_by", _PERSON_MAX, "PV_BAD_REVIEW")
    try:
        moment = _check_time(review_data["at"])
        if moment < requested_at:
            raise _bad("PV_BAD_REVIEW", "the review is dated before the request")
    except ValueError as error:
        if str(error).startswith("PV_BAD_TIME"):
            raise _bad("PV_BAD_REVIEW", "the review time must be ISO 8601 text with an offset") from error
        raise
    return review_data


def decide_release(db_path: str, request_id: int, review: dict, text: str) -> dict:
    """Mark a release allowed only when a named person looked at exactly that text (SL-2-05).

    Inputs: a database path, a request id, review {"decision", "reviewed_by", "accept_findings", "at"} and the text about to leave.
    Outputs: {"request_id", "allowed", "reason", "decision", "reviewed_by", "text_sha256"}; reason is None when allowed. Nothing is sent.
    Errors: PV_UNKNOWN_REQUEST; PV_ALREADY_DECIDED; PV_BAD_REVIEW; PV_BAD_TEXT; core's errors unchanged.
    """
    conn = _open(db_path)
    try:
        row = None
        if isinstance(request_id, int) and not isinstance(request_id, bool):
            row = conn.execute(
                "SELECT text_sha256, clean, at FROM pv_release_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        if row is None:
            raise _bad("PV_UNKNOWN_REQUEST", "there is no such release request")
        if conn.execute("SELECT 1 FROM pv_release_decisions WHERE request_id = ?", (request_id,)).fetchone():
            raise _bad("PV_ALREADY_DECIDED", "a request is decided once")
        checked = _check_review(review, _check_time(row[2]))
        if not isinstance(text, str):
            raise _bad("PV_BAD_TEXT", "the text must be text")
        who = checked["reviewed_by"]
        text_sha = _sha(text)
        reason = None
        if checked["decision"] != "RELEASE":
            reason = f"held by {who}"
        elif text_sha != row[0]:
            reason = _REASON_CHANGED
        elif not row[1] and not checked["accept_findings"]:
            reason = f"personal information was found and {who} did not accept it"
        allowed = reason is None
        try:
            conn.execute(
                "INSERT INTO pv_release_decisions(request_id, decision, reviewed_by, accept_findings, text_sha256, allowed, reason, at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (request_id, checked["decision"], who, 1 if checked["accept_findings"] else 0, text_sha,
                 1 if allowed else 0, reason or "", checked["at"]),
            )
        except sqlite3.IntegrityError as error:
            raise _bad("PV_ALREADY_DECIDED", "a request is decided once") from error
        conn.commit()
    finally:
        conn.close()
    return {
        "request_id": request_id, "allowed": allowed, "reason": reason, "decision": checked["decision"],
        "reviewed_by": who, "text_sha256": text_sha,
    }
