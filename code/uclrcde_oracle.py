"""Offline Oracle prompt packaging and fixed-rule answer checks for UCLRCDE."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

import uclrcde_core as core
import uclrcde_sources as sources
from uclrcde_sources import (
    _ADDRESS_RE,
    _EMAIL_RE,
    _PHONE_RE,
    _UNIX_PATH_RE,
    _WINDOWS_PATH_RE,
)


RULES_CARD = "\n".join(
    [
        "You are helping a person who represents themselves in a British Columbia court.",
        "Give procedural information only.",
        "Never give legal advice.",
        "Use ONLY the numbered passages below.",
        "Do not use anything you remember.",
        "Every statement must quote exact words from one passage, with its number and pinpoint (rule, section, paragraph or page).",
        'If the passages don\'t cover something, list it under "not_in_my_files".',
        "Never guess, never predict who will win, never describe how a judge rules.",
        "Never count deadline dates.",
        "Name the rule instead; the engine counts.",
        "Reply ONLY in the answer form below.",
        "No other text.",
    ]
)
ANSWER_FORM = json.dumps(
    {
        "claims": [{"says": "", "source": 1, "exact_words": "", "pinpoint": ""}],
        "not_in_my_files": [],
        "missing_from_document": [],
        "rules_version_used": "",
    },
    ensure_ascii=False,
    indent=2,
)
BC_LAW_CREDIT = "Contains public sector Data licensed under the King's Printer License – British Columbia. Unofficial copy, not endorsed by the Province of British Columbia."

KNOWN_COURT_CODES = frozenset(
    {
        "SCC", "FCA", "FC", "TCC", "CMAC", "BCCA", "BCSC", "BCPC", "BCCRT", "BCHRT",
        "ONCA", "ONSC", "ABCA", "ABKB", "ABQB", "SKCA", "SKKB", "MBCA", "MBKB",
        "NSCA", "NSSC", "NBCA", "NLCA", "PECA", "QCCA", "YKCA", "NWTCA", "NUCA", "CHRT",
    }
)
_CITATION_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<year>\d{4})(?P<gap1>\s+)(?P<court>[A-Za-z]{1,10})"
    r"(?P<gap2>\s+)(?P<number>\d{1,20})(?!\d)",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PREDICTION_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bwill\s+i\s+win\b",
        r"\bchances?\s+of\s+winning\b",
        r"\blikely\s+to\s+win\b",
        r"\bodds\b",
        r"\bhow\s+will\s+the\s+judge\b",
        r"\bthis\s+judge\s+usually\b",
        r"\bwhat\s+will\s+the\s+judge\s+decide\b",
    )
)
_VERIFIED_NOTES_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS verified_notes ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "case_id TEXT NOT NULL REFERENCES matters(matter_id), "
    "claim_text TEXT NOT NULL, exact_words TEXT NOT NULL, doc_id TEXT NOT NULL REFERENCES source_documents(doc_id), "
    "char_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL, pinpoint TEXT NOT NULL, confirmed_by TEXT NOT NULL, "
    "confirmation_date TEXT NOT NULL, package_sha256 TEXT NOT NULL)"
)


def find_canadian_citations(text: str) -> list[dict]:
    """Find neutral-citation-shaped strings and mark invalid codes/ranges."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if len(text) > 64000:
        raise ValueError("text exceeds the 64,000 character limit")
    found = []
    for match in _CITATION_RE.finditer(text):
        year_text = match.group("year")
        court = match.group("court").upper()
        number_text = match.group("number")
        year = int(year_text)
        number = int(number_text)
        well_formed = 1900 <= year <= 2100 and 1 <= number <= 99999 and court in KNOWN_COURT_CODES
        found.append(
            {
                "citation": match.group(0),
                "normalized": f"{year_text} {court} {number_text}",
                "start": match.start(),
                "end": match.end(),
                "year": year,
                "court": court,
                "number": number,
                "status": "FORMAT_OK" if well_formed else "MALFORMED",
            }
        )
    return found


def _table_exists(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def check_citations_in_library(db_path, text: str) -> list[dict]:
    """Set library status only when a verified locked document carries a cite."""
    citations = find_canadian_citations(text)
    conn = core.open_uclrcde_db(db_path)
    try:
        documents = conn.execute("SELECT doc_id, title FROM source_documents").fetchall()
        provenance = {}
        if _table_exists(conn, "source_provenance"):
            provenance = {
                row[0].casefold()
                for row in conn.execute("SELECT citation FROM source_provenance").fetchall()
                if isinstance(row[0], str)
            }
        verified = []
        for doc_id, title in documents:
            try:
                core._verified_document(conn, doc_id)
            except ValueError:
                continue
            verified.append((doc_id, title or ""))
    finally:
        conn.close()
    for item in citations:
        if item["status"] == "MALFORMED":
            continue
        target = item["normalized"].casefold()
        found = target in provenance
        if not found:
            for doc_id, title in verified:
                if doc_id.casefold() == ("A2AJ:" + item["normalized"]).casefold() or target in title.casefold():
                    found = True
                    break
        item["status"] = "FOUND_LOCKED" if found else "NOT_IN_LIBRARY"
    return citations


def load_guide_page(folder) -> dict:
    """Read a constrained Agent Skills page from a temporary or local folder."""
    directory = Path(folder)
    skill_path = directory / "SKILL.md"
    if not skill_path.is_file():
        raise ValueError("guide folder must contain SKILL.md")
    raw = skill_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("SKILL.md must start with YAML frontmatter")
    try:
        close = lines.index("---", 1)
    except ValueError as exc:
        raise ValueError("SKILL.md frontmatter is not closed") from exc
    top = {}
    metadata = {}
    metadata_seen = False
    in_metadata = False
    for line_number, line in enumerate(lines[1:close], 2):
        if not line.strip():
            continue
        if line.startswith("  "):
            if not in_metadata:
                raise ValueError(f"unsupported indented frontmatter on line {line_number}")
            match = re.fullmatch(r'  ([a-z][a-z0-9-]*): "([^"\n]*)"', line)
            if not match or match.group(1) in metadata:
                raise ValueError(f"invalid metadata line {line_number}")
            metadata[match.group(1)] = match.group(2)
            continue
        match = re.fullmatch(r"([a-z][a-z0-9-]*):(?:[ \t]+(.*))?", line)
        if not match or match.group(1) in top:
            raise ValueError(f"invalid frontmatter line {line_number}")
        key, value = match.groups()
        value = value or ""
        if key == "metadata":
            if metadata_seen:
                raise ValueError("SKILL.md may contain only one metadata block")
            if value.strip():
                raise ValueError("metadata must be a nested block")
            in_metadata = True
            metadata_seen = True
            continue
        in_metadata = False
        value = value.strip()
        if value.startswith('"') or value.endswith('"'):
            if len(value) < 2 or not (value.startswith('"') and value.endswith('"')):
                raise ValueError(f"invalid quoted frontmatter value on line {line_number}")
            value = value[1:-1]
        top[key] = value
    name = top.get("name")
    description = top.get("description")
    if not isinstance(name, str) or len(name) > 64 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("guide name must be lowercase letters/digits separated by single hyphens and at most 64 characters")
    if name != directory.name:
        raise ValueError("guide name must match its folder name")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise ValueError("guide description must be non-empty and at most 1,024 characters")
    rules_date = metadata.get("rules-current-to")
    if not isinstance(rules_date, str) or not _DATE_RE.fullmatch(rules_date):
        raise ValueError("metadata must include rules-current-to as an ISO date")
    try:
        if date.fromisoformat(rules_date).isoformat() != rules_date:
            raise ValueError
    except ValueError as exc:
        raise ValueError("metadata rules-current-to must be a real ISO date") from exc
    body = "\n".join(lines[close + 1:])
    if body.startswith("\n"):
        body = body[1:]
    if len(body.splitlines()) > 500:
        raise ValueError("guide body exceeds 500 lines")
    return {"name": name, "description": description, "metadata": metadata, "body": body}


def source_notice_for(db_path, doc_id: str) -> str:
    """Return the mandated BC credit, stored licence label, or own-document label."""
    doc_id = _required_text(doc_id, "doc_id")
    conn = core.open_uclrcde_db(db_path)
    try:
        core._verified_document(conn, doc_id)
        if not _table_exists(conn, "source_provenance"):
            return "Your own document"
        row = conn.execute(
            "SELECT dataset, label FROM source_provenance WHERE doc_id = ?", (doc_id,)
        ).fetchone()
        if row is None:
            return "Your own document"
        if row[0] in {"LEGISLATION-BC", "REGULATIONS-BC"}:
            return BC_LAW_CREDIT
        return row[1]
    finally:
        conn.close()


def _required_text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text")
    return value.strip()


def _question_issues(question: str, blocked_terms) -> list[str]:
    labels = []
    for pattern, label in (
        (_EMAIL_RE, "email address"),
        (_PHONE_RE, "phone number"),
        (_ADDRESS_RE, "street address"),
        (_WINDOWS_PATH_RE, "Windows file path"),
        (_UNIX_PATH_RE, "Unix file path"),
    ):
        if pattern.search(question):
            labels.append(label)
    if isinstance(blocked_terms, (str, bytes)) or not hasattr(blocked_terms, "__iter__"):
        labels.append("invalid blocked-terms list")
    else:
        for term in blocked_terms:
            if not isinstance(term, str) or not term.strip():
                labels.append("invalid blocked-term entry")
            elif term.casefold() in question.casefold():
                labels.append("blocked term")
    return list(dict.fromkeys(labels))


def _pinpoint(text: str, start: int, end: int) -> str:
    line = text.count("\n", 0, start) + 1
    line_start = text.rfind("\n", 0, start) + 1
    start_col = start - line_start + 1
    end_col = start_col + (end - start)
    return f"line {line}, characters {start_col}–{end_col}"


def build_prompt_package(
    db_path,
    case_id: str,
    guide_folder,
    phrases,
    question: str,
    blocked_terms=(),
    max_chars: int = 24000,
) -> dict:
    """Create a source-only package for a stand-in or local Oracle prompt call."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be non-empty text")
    issues = _question_issues(question, blocked_terms)
    if issues:
        return {"status": "NEEDS_EDIT", "remove": issues, "notice": core.LEGAL_INFORMATION_NOTICE}
    if is_prediction_request(question):
        return {
            "status": "REFUSED_PREDICTION",
            "reason": "This tool cannot predict outcomes or describe a judge.",
            "notice": core.LEGAL_INFORMATION_NOTICE,
        }
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:
        raise ValueError("max_chars must be a positive integer")
    try:
        guide = load_guide_page(guide_folder)
    except (OSError, ValueError) as exc:
        return {"status": "REFUSED_GUIDE", "reason": str(exc), "notice": core.LEGAL_INFORMATION_NOTICE}
    evidence_result = sources.build_evidence_first_answer(db_path, case_id, phrases, writer=None)
    if evidence_result["status"] == "REFUSED_NO_EVIDENCE":
        return {
            "status": "REFUSED_NO_EVIDENCE",
            "reason": evidence_result["reason"],
            "notice": core.LEGAL_INFORMATION_NOTICE,
        }
    passages = []
    passage_text = []
    for evidence in evidence_result["evidence"]:
        doc_id = evidence["doc_id"]
        text = sources._locked_text(db_path, doc_id)
        start, end = evidence["char_offset"], evidence["end_offset"]
        pinpoint = _pinpoint(text, start, end)
        item = {
            "n": evidence["n"],
            "doc_id": doc_id,
            "pinpoint": pinpoint,
            "snippet": evidence["snippet"],
            "char_offset": start,
            "end_offset": end,
        }
        passages.append(item)
        passage_text.extend(
            [
                f"[{item['n']}] {evidence['title']}, {pinpoint}",
                item["snippet"],
                source_notice_for(db_path, doc_id),
            ]
        )
    sections = [
        ("RULES CARD", RULES_CARD),
        ("GUIDE PAGE", guide["body"]),
        ("PASSAGES", "\n".join(passage_text)),
        ("QUESTION", question.strip()),
        ("ANSWER FORM", ANSWER_FORM),
    ]
    package_text = "\n\n".join(heading + "\n" + body for heading, body in sections)
    char_count = len(package_text)
    if char_count > max_chars:
        return {
            "status": "NARROW_EVIDENCE",
            "chars": char_count,
            "max_chars": max_chars,
            "reason": "The complete package exceeds the size limit; narrow the evidence and try again.",
            "notice": core.LEGAL_INFORMATION_NOTICE,
        }
    return {
        "status": "READY",
        "package_text": package_text,
        "package_sha256": hashlib.sha256(package_text.encode("utf-8")).hexdigest(),
        "chars": char_count,
        "passages": passages,
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def _package_passages(package: dict) -> dict[int, dict]:
    values = package.get("passages")
    if not isinstance(values, list):
        return {}
    result = {}
    for item in values:
        if isinstance(item, dict) and isinstance(item.get("n"), int) and not isinstance(item.get("n"), bool):
            result[item["n"]] = item
    return result


def _date_status_for_doc(db_path, doc_id: str, event_date: str | None) -> tuple[str, bool]:
    if event_date is None:
        return "NOT_REQUESTED", True
    if not isinstance(event_date, str) or not _DATE_RE.fullmatch(event_date):
        raise ValueError("event_date must use ISO YYYY-MM-DD format")
    try:
        event = date.fromisoformat(event_date)
    except ValueError as exc:
        raise ValueError("event_date must be a real ISO date") from exc
    conn = core.open_uclrcde_db(db_path)
    try:
        core._verified_document(conn, doc_id)
        if not _table_exists(conn, "law_section_dates"):
            return "DATE_NOT_CHECKED", True
        rows = conn.execute(
            "SELECT in_force_from, in_force_to FROM law_section_dates WHERE doc_id = ?", (doc_id,)
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return "DATE_NOT_CHECKED", True
    for start, end in rows:
        from_date = date.fromisoformat(start)
        to_date = date.fromisoformat(end) if end else None
        if from_date <= event and (to_date is None or event <= to_date):
            return "IN_FORCE", True
    return "OUTSIDE_IN_FORCE_DATES", False


def check_answer(db_path, package: dict, reply_text: str, event_date: str | None = None) -> dict:
    """Check a strict JSON reply with quote, passage, pinpoint, date and cite rules."""
    notice = core.LEGAL_INFORMATION_NOTICE
    if event_date is not None:
        if not isinstance(event_date, str) or not _DATE_RE.fullmatch(event_date):
            raise ValueError("event_date must use ISO YYYY-MM-DD format")
        try:
            if date.fromisoformat(event_date).isoformat() != event_date:
                raise ValueError
        except ValueError as exc:
            raise ValueError("event_date must be a real ISO date") from exc
    form_error = {"status": "WITHHELD", "reason": "FORM_ERROR", "notice": notice}
    if not isinstance(package, dict) or package.get("status") != "READY" or not isinstance(reply_text, str):
        return form_error
    package_text = package.get("package_text")
    package_hash = package.get("package_sha256")
    if not isinstance(package_text, str) or not isinstance(package_hash, str):
        return form_error
    if hashlib.sha256(package_text.encode("utf-8")).hexdigest() != package_hash:
        return form_error
    try:
        reply = json.loads(reply_text)
    except (json.JSONDecodeError, TypeError):
        return form_error
    expected = {"claims", "not_in_my_files", "missing_from_document", "rules_version_used"}
    if not isinstance(reply, dict) or set(reply) != expected:
        return form_error
    if (
        not isinstance(reply["claims"], list)
        or not isinstance(reply["not_in_my_files"], list)
        or not isinstance(reply["missing_from_document"], list)
        or not isinstance(reply["rules_version_used"], str)
    ):
        return form_error
    passage_map = _package_passages(package)
    checked_claims = []
    all_reasons = []
    for index, claim in enumerate(reply["claims"], 1):
        if not isinstance(claim, dict) or set(claim) != {"says", "source", "exact_words", "pinpoint"}:
            return form_error
        failed = []
        source = claim.get("source")
        passage = passage_map.get(source) if isinstance(source, int) and not isinstance(source, bool) else None
        if passage is None:
            failed.append("CHECK_1_SOURCE")
        exact_words = claim.get("exact_words")
        exact_match = {"verified": False}
        if passage is not None and isinstance(exact_words, str) and exact_words.strip():
            try:
                exact_match = sources.verify_quote_in_passage(exact_words, passage.get("snippet", ""))
            except ValueError:
                exact_match = {"verified": False}
        if not exact_match.get("verified"):
            failed.append("CHECK_2_EXACT_WORDS")
        if passage is None or claim.get("pinpoint") != passage.get("pinpoint"):
            failed.append("CHECK_3_PINPOINT")
        date_status = "NOT_REQUESTED"
        if passage is not None and event_date is not None:
            date_status, date_ok = _date_status_for_doc(db_path, passage.get("doc_id", ""), event_date)
            if not date_ok:
                failed.append("CHECK_4_IN_FORCE_DATE")
        says = claim.get("says")
        if not isinstance(says, str) or not says.strip():
            failed.append("CHECK_5_CITATIONS")
        else:
            for text_to_check in (says, exact_words if isinstance(exact_words, str) else ""):
                try:
                    citation_rows = check_citations_in_library(db_path, text_to_check)
                except ValueError:
                    failed.append("CHECK_5_CITATIONS")
                    break
                if any(citation["status"] != "FOUND_LOCKED" for citation in citation_rows):
                    failed.append("CHECK_5_CITATIONS")
                    break
        failed = list(dict.fromkeys(failed))
        passage_char_offset = passage.get("char_offset") if passage else None
        passage_end_offset = passage.get("end_offset") if passage else None
        if passage is not None and exact_match.get("verified"):
            doc_text = sources._locked_text(db_path, passage["doc_id"])
            evidence_span = doc_text[passage_char_offset:passage_end_offset]
            relative_evidence = passage["snippet"].find(evidence_span)
            if relative_evidence >= 0:
                snippet_start = passage_char_offset - relative_evidence
                passage_char_offset = snippet_start + exact_match["char_offset"]
                passage_end_offset = snippet_start + exact_match["end_offset"]
        claim_record = {
            "status": "CHECKED" if not failed else "NOT_VERIFIED",
            "reasons": failed,
            "says": says,
            "source": source,
            "exact_words": exact_words,
            "pinpoint": claim.get("pinpoint"),
            "doc_id": passage.get("doc_id") if passage else None,
            "char_offset": passage_char_offset,
            "end_offset": passage_end_offset,
            "package_sha256": package_hash,
            "event_date": event_date,
            "date_status": date_status,
        }
        checked_claims.append(claim_record)
        if failed:
            all_reasons.append({"claim_number": index, "reasons": failed})
    passed = sum(1 for item in checked_claims if item["status"] == "CHECKED")
    common = {
        "not_in_my_files": reply["not_in_my_files"],
        "missing_from_document": reply["missing_from_document"],
        "rules_version_used": reply["rules_version_used"],
        "notice": notice,
    }
    if not checked_claims or passed == 0:
        if not checked_claims:
            all_reasons.append({"claim_number": None, "reasons": ["NO_CLAIMS"]})
        return {"status": "WITHHELD", "reasons": all_reasons, **common}
    status = "CHECKED" if passed == len(checked_claims) else "PARTLY_CHECKED"
    return {"status": status, "claims": checked_claims, "reasons": all_reasons, **common}


def _ensure_verified_notes(db_path) -> None:
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(_VERIFIED_NOTES_SCHEMA)
    finally:
        conn.close()


def save_verified_note(db_path, case_id: str, checked_claim: dict, confirmed_by: str) -> dict:
    """Persist only a fixed-rule-checked claim confirmed by a person."""
    if not isinstance(checked_claim, dict) or checked_claim.get("status") != "CHECKED":
        raise ValueError("only a CHECKED claim can be saved as a verified note")
    if not isinstance(confirmed_by, str) or not confirmed_by.strip():
        raise ValueError("confirmed_by must contain non-empty initials")
    confirmed_by = confirmed_by.strip()
    if not re.fullmatch(r"[A-Za-z]{1,8}", confirmed_by):
        raise ValueError("confirmed_by must be 1 to 8 initials")
    case_id = _required_text(case_id, "case_id")
    required = ("says", "exact_words", "doc_id", "char_offset", "end_offset", "pinpoint", "package_sha256")
    if any(key not in checked_claim for key in required):
        raise ValueError("checked claim is missing required verified fields")
    if not all(isinstance(checked_claim[key], str) and checked_claim[key].strip() for key in ("says", "exact_words", "doc_id", "pinpoint")):
        raise ValueError("verified claim text and source fields must be non-empty")
    start, end = checked_claim["char_offset"], checked_claim["end_offset"]
    if isinstance(start, bool) or not isinstance(start, int) or isinstance(end, bool) or not isinstance(end, int) or start < 0 or end <= start:
        raise ValueError("verified source offsets are invalid")
    package_hash = checked_claim["package_sha256"]
    if not isinstance(package_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", package_hash):
        raise ValueError("package_sha256 must be a lowercase SHA-256 digest")
    conn = core.open_uclrcde_db(db_path)
    try:
        matter = core._require_matter(conn, case_id)
        document = core._verified_document(conn, checked_claim["doc_id"])
        if document["case_id"] != matter["matter_id"]:
            raise ValueError("verified note source is not in this matter")
        raw_text = document["raw_text"]
        quote_in_slice = sources.verify_quote_in_passage(checked_claim["exact_words"], raw_text[start:end])
        if not quote_in_slice.get("verified") or quote_in_slice.get("char_offset") != 0 or quote_in_slice.get("end_offset") != end - start:
            raise ValueError("verified note offsets do not match the checked source quote")
    finally:
        conn.close()
    event_date = checked_claim.get("event_date")
    if event_date is not None:
        date_status, date_ok = _date_status_for_doc(db_path, checked_claim["doc_id"], event_date)
        if not date_ok or date_status != checked_claim.get("date_status"):
            raise ValueError("verified note law date no longer passes the recorded check")
    for text_to_check in (checked_claim["says"], checked_claim["exact_words"]):
        if any(item["status"] != "FOUND_LOCKED" for item in check_citations_in_library(db_path, text_to_check)):
            raise ValueError("verified note contains a citation that is no longer found in the locked library")
    _ensure_verified_notes(db_path)
    confirmed_on = datetime.now(timezone.utc).date().isoformat()
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO verified_notes (case_id, claim_text, exact_words, doc_id, char_offset, end_offset, pinpoint, confirmed_by, confirmation_date, package_sha256) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    case_id, checked_claim["says"], checked_claim["exact_words"], checked_claim["doc_id"],
                    start, end, checked_claim["pinpoint"], confirmed_by, confirmed_on, package_hash,
                ),
            )
        note_id = cursor.lastrowid
    finally:
        conn.close()
    return {
        "id": note_id,
        "case_id": case_id,
        "claim_text": checked_claim["says"],
        "exact_words": checked_claim["exact_words"],
        "doc_id": checked_claim["doc_id"],
        "char_offset": start,
        "end_offset": end,
        "pinpoint": checked_claim["pinpoint"],
        "confirmed_by": confirmed_by,
        "confirmation_date": confirmed_on,
        "package_sha256": package_hash,
    }


def list_verified_notes(db_path, case_id: str) -> list[dict]:
    """List a matter's person-confirmed notes in insertion order."""
    case_id = _required_text(case_id, "case_id")
    _ensure_verified_notes(db_path)
    conn = core.open_uclrcde_db(db_path)
    try:
        matter = core._require_matter(conn, case_id)
        rows = conn.execute(
            "SELECT id, case_id, claim_text, exact_words, doc_id, char_offset, end_offset, pinpoint, confirmed_by, confirmation_date, package_sha256 "
            "FROM verified_notes WHERE case_id = ? ORDER BY id",
            (matter["matter_id"],),
        ).fetchall()
    finally:
        conn.close()
    keys = (
        "id", "case_id", "claim_text", "exact_words", "doc_id", "char_offset", "end_offset", "pinpoint",
        "confirmed_by", "confirmation_date", "package_sha256",
    )
    return [dict(zip(keys, row)) for row in rows]


def ask_twice_order_swapped(parts, ask: Callable) -> dict:
    """Call a stand-in twice with reversed evidence and compare only its labels."""
    if not isinstance(parts, list) or any(not isinstance(item, str) for item in parts):
        raise ValueError("parts must be a list of text pieces")
    if not callable(ask):
        raise ValueError("ask must be callable")
    original_parts = list(parts)
    first = ask(parts)
    second = ask(list(reversed(original_parts)))
    if first == second:
        return {"status": "STABLE", "label": first}
    return {
        "status": "UNSTABLE",
        "label": None,
        "message": "The AI gave different answers when the material was reordered. You decide.",
    }


def is_prediction_request(text: str) -> bool:
    """Detect the minimum outcome/judge prediction phrases from LS-B05."""
    if not isinstance(text, str):
        return False
    return any(pattern.search(text) for pattern in _PREDICTION_PATTERNS)


__all__ = [
    "RULES_CARD", "ANSWER_FORM", "BC_LAW_CREDIT", "KNOWN_COURT_CODES",
    "find_canadian_citations", "check_citations_in_library", "load_guide_page",
    "source_notice_for", "build_prompt_package", "check_answer", "save_verified_note",
    "list_verified_notes", "ask_twice_order_swapped", "is_prediction_request",
]


# ---------------------------------------------------------------------------
# Batch LS-C02 notice rule, appended. Canary: RECEIPT = SOURCES -> ledger
# Python uses this later definition; LS-B03's version is kept unchanged above
# and is still used for every document without an official federal copy.
# ---------------------------------------------------------------------------

_source_notice_for_lsb = source_notice_for


def source_notice_for(db_path, doc_id: str) -> str:
    """Return the Justice Canada notice for an official federal section, else LS-B03's notice."""
    doc_id = _required_text(doc_id, "doc_id")
    conn = core.open_uclrcde_db(db_path)
    try:
        core._verified_document(conn, doc_id)
        row = None
        if _table_exists(conn, "official_law_provenance"):
            row = conn.execute(
                "SELECT consolidated_to FROM official_law_provenance WHERE doc_id = ?", (doc_id,)
            ).fetchone()
    finally:
        conn.close()
    if row is not None:
        return (
            "Consolidated federal law published by Justice Canada, current to "
            + row[0]
            + ". Contains information licensed under the Open Government Licence – Canada."
        )
    return _source_notice_for_lsb(db_path, doc_id)


# ---------------------------------------------------------------------------
# Batch LS-D, appended. Canary: CREDIT = VERBATIM -> anchor
# BC licence statement, "current to" dates, pending changes, release check.
# BC_LAW_CREDIT above stays as it is, but nothing new uses it.
# ---------------------------------------------------------------------------

BC_KPL_VERSION = "1.1"
BC_KPL_LICENCE_URL = "https://free.bcpublications.ca/standards/Licence.html"
BC_KPL_CHECKED_ON = "2026-11-04"
BC_KPL_STATEMENT = (
    "These materials contain information that has been derived from information originally made "
    "available by the Province of British Columbia at: http://www.bclaws.gov.bc.ca and this "
    "information is being used in accordance with the King's Printer Licence – British Columbia "
    "available at: https://www.bclaws.gov.bc.ca/standards/Licence.html. They have not, however, been "
    "produced in affiliation with, or with the endorsement of, the Province of British Columbia and "
    "THESE MATERIALS ARE NOT AN OFFICIAL VERSION."
)
BC_KPL_STATEMENT_SHA256 = "7a463e1b4a83751245f0e64f1f9b0d206901e321f42c85c10278bf0e5c2b3645"

_BC_DATASETS = ("LEGISLATION-BC", "REGULATIONS-BC")
_BC_URL_PREFIXES = ("https://www.bclaws.gov.bc.ca/", "https://free.bcpublications.ca/")
_BC_CHANGE_KINDS = ("repealed", "re-enacted", "amended", "added")
_TLC_CITATION_RE = re.compile(r"^\d{4}-\d{1,3}-\d{1,4}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_BC_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS bc_law_currency ("
    "doc_id TEXT NOT NULL REFERENCES source_documents(doc_id), current_to TEXT NOT NULL, "
    "source_url TEXT NOT NULL, checked_by TEXT NOT NULL, recorded_at TEXT NOT NULL, "
    "PRIMARY KEY (doc_id, current_to))",
    "CREATE TABLE IF NOT EXISTS bc_pending_changes ("
    "doc_id TEXT NOT NULL REFERENCES source_documents(doc_id), section_ref TEXT NOT NULL, "
    "change TEXT NOT NULL, amending_citation TEXT NOT NULL, in_force_rule TEXT NOT NULL, "
    "tlc_url TEXT NOT NULL, recorded_at TEXT NOT NULL, "
    "PRIMARY KEY (doc_id, section_ref, amending_citation))",
)


def _bc_iso_date(value, field: str) -> date:
    if not isinstance(value, str) or not _ISO_DATE_RE.match(value):
        raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be a real ISO date (YYYY-MM-DD)") from None


def _bc_url(value, field: str) -> str:
    if not isinstance(value, str) or not value.startswith(_BC_URL_PREFIXES):
        raise ValueError(f"{field} must start with https://www.bclaws.gov.bc.ca/ or https://free.bcpublications.ca/")
    return value


def _bc_is_bc_law(conn, doc_id: str) -> bool:
    if not _table_exists(conn, "source_provenance"):
        return False
    row = conn.execute("SELECT dataset FROM source_provenance WHERE doc_id = ?", (doc_id,)).fetchone()
    return row is not None and row[0] in _BC_DATASETS


def _bc_open_for_law(db_path, doc_id):
    """Open the database and return (conn, doc_id) for a locked BC law, else raise ValueError."""
    doc_id = _required_text(doc_id, "doc_id")
    conn = core.open_uclrcde_db(db_path)
    try:
        core._verified_document(conn, doc_id)
        if not _bc_is_bc_law(conn, doc_id):
            raise ValueError("doc_id is not a locked BC law (LEGISLATION-BC or REGULATIONS-BC)")
        with conn:
            for statement in _BC_SCHEMA:
                conn.execute(statement)
    except Exception:
        conn.close()
        raise
    return conn, doc_id


def record_bc_law_currency(db_path, doc_id, current_to, source_url, checked_by, today):
    """Record the date a BC law is 'current to', add-only. Returns True if a row was added."""
    current = _bc_iso_date(current_to, "current_to")
    today_date = _bc_iso_date(today, "today")
    if current > today_date:
        raise ValueError("current_to cannot be after today")
    _bc_url(source_url, "source_url")
    checked_by = _required_text(checked_by, "checked_by")
    conn, doc_id = _bc_open_for_law(db_path, doc_id)
    try:
        with conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO bc_law_currency (doc_id, current_to, source_url, checked_by, recorded_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (doc_id, current_to, source_url, checked_by, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            return cur.rowcount == 1
    finally:
        conn.close()


def latest_bc_law_currency(db_path, doc_id):
    """Return {'current_to', 'source_url'} for the latest recorded date, or None."""
    doc_id = _required_text(doc_id, "doc_id")
    conn = core.open_uclrcde_db(db_path)
    try:
        if not _table_exists(conn, "bc_law_currency"):
            return None
        row = conn.execute(
            "SELECT current_to, source_url FROM bc_law_currency WHERE doc_id = ? ORDER BY current_to DESC LIMIT 1",
            (doc_id,),
        ).fetchone()
    finally:
        conn.close()
    return None if row is None else {"current_to": row[0], "source_url": row[1]}


def record_bc_pending_change(db_path, doc_id, section_ref, change, amending_citation, in_force_rule, tlc_url):
    """Record a BC change passed but not yet in force, add-only. Returns True if a row was added."""
    section_ref = _required_text(section_ref, "section_ref")
    if change not in _BC_CHANGE_KINDS:
        raise ValueError("change must be one of: " + ", ".join(_BC_CHANGE_KINDS))
    if not isinstance(amending_citation, str) or not _TLC_CITATION_RE.match(amending_citation):
        raise ValueError("amending_citation must look like 2099-99-31")
    if in_force_rule != "by regulation":
        _bc_iso_date(in_force_rule, "in_force_rule")
    _bc_url(tlc_url, "tlc_url")
    conn, doc_id = _bc_open_for_law(db_path, doc_id)
    try:
        with conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO bc_pending_changes (doc_id, section_ref, change, amending_citation, "
                "in_force_rule, tlc_url, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (doc_id, section_ref, change, amending_citation, in_force_rule, tlc_url,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            return cur.rowcount == 1
    finally:
        conn.close()


def list_bc_pending_changes(db_path, doc_id, section_ref=None):
    """List pending changes ordered by section_ref then amending_citation."""
    doc_id = _required_text(doc_id, "doc_id")
    conn = core.open_uclrcde_db(db_path)
    try:
        if not _table_exists(conn, "bc_pending_changes"):
            return []
        sql = ("SELECT section_ref, change, amending_citation, in_force_rule, tlc_url "
               "FROM bc_pending_changes WHERE doc_id = ?")
        params = [doc_id]
        if section_ref is not None:
            sql += " AND section_ref = ?"
            params.append(section_ref)
        sql += " ORDER BY section_ref, amending_citation"
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    keys = ("section_ref", "change", "amending_citation", "in_force_rule", "tlc_url")
    return [dict(zip(keys, row)) for row in rows]


_source_notice_for_lsc = source_notice_for


def source_notice_for(db_path, doc_id, today=None, stale_after_days=200):
    """Return the exact BC licence notice for a BC law, else LS-C02's notice."""
    doc_id = _required_text(doc_id, "doc_id")
    conn = core.open_uclrcde_db(db_path)
    try:
        core._verified_document(conn, doc_id)
        is_bc = _bc_is_bc_law(conn, doc_id)
    finally:
        conn.close()
    if not is_bc:
        return _source_notice_for_lsc(db_path, doc_id)
    today_date = _bc_iso_date(today, "today") if today is not None else None
    lines = [BC_KPL_STATEMENT]
    latest = latest_bc_law_currency(db_path, doc_id)
    if latest is None:
        lines.append("Currency date not recorded. Check BC Laws before relying on this text.")
    else:
        lines.append("Current to " + latest["current_to"] + " (from BC Laws).")
        if today_date is not None:
            age = (today_date - date.fromisoformat(latest["current_to"])).days
            if age > stale_after_days:
                lines.append("This copy may be out of date. Check BC Laws for a newer version.")
    if list_bc_pending_changes(db_path, doc_id):
        lines.append(
            "Changes to this law have been passed but are not yet in force. See the Table of Legislative Changes."
        )
    return "\n".join(lines)


def check_bc_licence_release(record, today, max_age_days=30):
    """Check a hand-filled licence record before a public release. Never goes online."""
    reasons = []
    rec = record if isinstance(record, dict) else {}
    if rec.get("licence_version") != BC_KPL_VERSION:
        reasons.append(
            "The licence version does not match " + BC_KPL_VERSION + ", so the licence may have changed. "
            "Re-check the statement by hand against the live licence page (licence s.9.1)."
        )
    if rec.get("statement_sha256") != BC_KPL_STATEMENT_SHA256:
        reasons.append("The statement fingerprint does not match the required BC licence statement.")
    checked_on = rec.get("checked_on")
    try:
        checked_date = _bc_iso_date(checked_on, "checked_on")
        today_date = _bc_iso_date(today, "today")
    except ValueError:
        reasons.append("The check date is missing or is not a real date (YYYY-MM-DD).")
    else:
        if checked_date > today_date:
            reasons.append("The check date is in the future.")
        elif (today_date - checked_date).days > max_age_days:
            reasons.append(f"The licence was last checked more than {max_age_days} days ago. Check it again.")
    checked_by = rec.get("checked_by")
    if not isinstance(checked_by, str) or not checked_by.strip():
        reasons.append("Say who checked the licence (checked_by is empty).")
    return {"status": "FAIL" if reasons else "PASS", "reasons": reasons}
