"""Pre-filing helpers for UCLRCDE: closest wording, pre-filing check and care receipts.

Batch LS-C (instructions LS-C03 to LS-C05), Canary: RECEIPT = SOURCES -> ledger
- LS-C03 closest_wording and explain_unverified_claims (T27)
- LS-C04 pre_filing_check (T28)
- LS-C05 build_receipt and verify_receipt (T29)

Python 3.11+ standard library only. No AI and no network. Everything here is
procedural legal information, not legal advice: nothing in this module marks
a claim as verified, and a receipt records which checks ran, not that a
document is correct.
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
from datetime import datetime, timezone

import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_sources as sources


RECEIPT_STATEMENT = "This receipt records the checks that were run. It is not legal advice and not a guarantee."
DEFAULT_FILING_LIMITS = {
    "max_authorities_per_point": 3,
    "max_words": {},
    "max_sentence_words": 40,
    "jargon": {},
    "aggressive_phrases": [],
}
_SENTENCE_END_RE = re.compile(r"[.?!](?=\s|$)")
_CARE_RECEIPTS_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS care_receipts ("
    "receipt_sha256 TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES matters(matter_id), "
    "document_sha256 TEXT NOT NULL, receipt_json TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TRIGGER IF NOT EXISTS care_receipts_never_updated BEFORE UPDATE ON care_receipts "
    "BEGIN SELECT RAISE(ABORT, 'care receipts are never updated'); END",
    "CREATE TRIGGER IF NOT EXISTS care_receipts_never_deleted BEFORE DELETE ON care_receipts "
    "BEGIN SELECT RAISE(ABORT, 'care receipts are never deleted'); END",
)


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text")
    return value.strip()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _table_exists(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


# LS-C03: CLOSEST_REAL_WORDING (T27)
def closest_wording(quote, passage, min_ratio=0.6) -> dict:
    """Find the passage's closest real wording to a quote; never a verified status.

    An exact whole-word match (the LS-B01 check) returns EXACT. Otherwise every
    run of words in the normalized passage within two words of the quote's
    length is compared with difflib; the best ratio wins, earliest run first.
    """
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote must be non-empty text")
    if not isinstance(passage, str) or not passage.strip():
        raise ValueError("passage must be non-empty text")
    if isinstance(min_ratio, bool) or not isinstance(min_ratio, (int, float)) or not 0 < min_ratio <= 1:
        raise ValueError("min_ratio must be above 0 and at most 1")
    exact = sources.verify_quote_in_passage(quote, passage)
    if exact.get("verified"):
        return {"status": "EXACT", "char_offset": exact["char_offset"], "end_offset": exact["end_offset"]}
    normalized_quote, _ = sources.normalize_for_quote_match(quote)
    normalized_passage, index_map = sources.normalize_for_quote_match(passage)
    words = [match.span() for match in re.finditer(r"\S+", normalized_passage)]
    quote_words = len(normalized_quote.split())
    if not words or not quote_words:
        return {"status": "NO_CLOSE_MATCH"}
    lengths = range(max(1, quote_words - 2), quote_words + 3)
    best = None
    for first in range(len(words)):
        for length in lengths:
            last = first + length - 1
            if last >= len(words):
                break
            run_start, run_end = words[first][0], words[last][1]
            ratio = difflib.SequenceMatcher(None, normalized_quote, normalized_passage[run_start:run_end]).ratio()
            if best is None or ratio > best[0]:
                best = (ratio, run_start, run_end)
    ratio, run_start, run_end = best
    if ratio < min_ratio:
        return {"status": "NO_CLOSE_MATCH"}
    run_text = normalized_passage[run_start:run_end]
    original_start = index_map[run_start]
    original_end = index_map[run_end - 1] + 1
    for candidate_end in range(original_end, len(passage) + 1):
        if sources.normalize_for_quote_match(passage[original_start:candidate_end])[0] == run_text:
            original_end = candidate_end
            break
    return {
        "status": "NOT_EXACT",
        "closest_text": passage[original_start:original_end],
        "char_offset": original_start,
        "end_offset": original_end,
        "similarity": round(ratio, 3),
    }


def explain_unverified_claims(check_result, package) -> dict:
    """Add a closest-wording hint to unchecked claims; a claim's status is never changed.

    Works on an LS-B04 `check_answer` result. A WITHHELD result is returned
    unchanged. The hint's offsets are inside that passage's snippet.
    """
    if not isinstance(check_result, dict) or not isinstance(package, dict):
        raise ValueError("check_result and package must be the dicts check_answer and build_prompt_package return")
    if check_result.get("status") == "WITHHELD":
        return check_result
    passages = oracle._package_passages(package)
    result = copy.deepcopy(check_result)
    for claim in result.get("claims", []) if isinstance(result.get("claims"), list) else []:
        if not isinstance(claim, dict) or claim.get("status") == "CHECKED":
            continue
        source = claim.get("source")
        passage = passages.get(source) if isinstance(source, int) and not isinstance(source, bool) else None
        exact_words = claim.get("exact_words")
        snippet = passage.get("snippet") if passage else None
        if passage is None or not isinstance(exact_words, str) or not exact_words.strip() or not isinstance(snippet, str):
            continue
        try:
            if sources.verify_quote_in_passage(exact_words, snippet).get("verified"):
                continue
            found = closest_wording(exact_words, snippet)
        except ValueError:
            continue
        if found["status"] != "NOT_EXACT":
            continue
        claim["hint"] = {
            "message": "Not an exact quote. The closest wording in the source is: " + found["closest_text"],
            "passage": source,
            "char_offset": found["char_offset"],
            "end_offset": found["end_offset"],
            "similarity": found["similarity"],
        }
    return result


# LS-C04: PRE_FILING_CHECK (T28)
def _whole_number(value, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a whole number of 0 or more")
    return value


def _filing_limits(limits) -> dict:
    if limits is None:
        limits = {}
    if not isinstance(limits, dict):
        raise ValueError("limits must be a dict written by a person")
    merged = {**copy.deepcopy(DEFAULT_FILING_LIMITS), **limits}
    merged["max_authorities_per_point"] = _whole_number(merged["max_authorities_per_point"], "max_authorities_per_point")
    merged["max_sentence_words"] = _whole_number(merged["max_sentence_words"], "max_sentence_words")
    if not isinstance(merged["max_words"], dict):
        raise ValueError("max_words must map document types to word limits")
    for doc_type, limit in merged["max_words"].items():
        _text(doc_type, "max_words document type")
        _whole_number(limit, f"max_words[{doc_type!r}]")
    if not isinstance(merged["jargon"], dict) or not all(
        isinstance(term, str) and term.strip() and isinstance(meaning, str) and meaning.strip()
        for term, meaning in merged["jargon"].items()
    ):
        raise ValueError("jargon must map each term to its plain-English explanation")
    phrases = merged["aggressive_phrases"]
    if isinstance(phrases, (str, bytes)) or not isinstance(phrases, (list, tuple)) or not all(
        isinstance(phrase, str) and phrase.strip() for phrase in phrases
    ):
        raise ValueError("aggressive_phrases must be a list of phrases")
    return merged


def _draft_points(draft: dict) -> list[dict]:
    points = draft.get("points")
    if not isinstance(points, list):
        raise ValueError("points must be a list")
    for index, point in enumerate(points, 1):
        if not isinstance(point, dict) or not isinstance(point.get("point"), str) or not isinstance(point.get("authorities"), list):
            raise ValueError(f"point {index} needs a point text and an authorities list")
        for authority in point["authorities"]:
            if not isinstance(authority, dict):
                raise ValueError(f"point {index} has an authority that is not an object")
            named = [key for key in ("citation", "doc_id") if key in authority]
            if len(named) != 1 or not isinstance(authority[named[0]], str) or not authority[named[0]].strip():
                raise ValueError(f"point {index} has an authority without exactly one citation or doc_id")
            for key in ("exact_words", "pinpoint"):
                if key in authority and not isinstance(authority[key], str):
                    raise ValueError(f"point {index} has an authority whose {key} is not text")
    return points


def _verified_library(conn) -> tuple[list[tuple[str, str]], dict[str, str]]:
    documents = []
    for doc_id, title in conn.execute("SELECT doc_id, title FROM source_documents ORDER BY doc_id").fetchall():
        try:
            core._verified_document(conn, doc_id)
        except ValueError:
            continue
        documents.append((doc_id, title or ""))
    provenance = {}
    if _table_exists(conn, "source_provenance"):
        provenance = {
            row[0]: row[1] for row in conn.execute("SELECT doc_id, citation FROM source_provenance").fetchall()
            if isinstance(row[1], str)
        }
    return documents, provenance


def _documents_for_citation(normalized: str, documents, provenance) -> list[str]:
    """LS-B02's three rules: provenance citation, A2AJ doc_id, or the citation in the title."""
    target = normalized.casefold()
    matches = []
    for doc_id, title in documents:
        if (
            provenance.get(doc_id, "").casefold() == target
            or doc_id.casefold() == ("A2AJ:" + normalized).casefold()
            or target in title.casefold()
        ):
            matches.append(doc_id)
    return matches


def _normalized_citation(citation: str) -> str | None:
    found = [item for item in oracle.find_canadian_citations(citation) if item["status"] == "FORMAT_OK"]
    return found[0]["normalized"] if len(found) == 1 else None


def _sentence_spans(text: str):
    start = 0
    for match in _SENTENCE_END_RE.finditer(text):
        yield start, match.end()
        start = match.end()
    if text[start:].strip():
        yield start, len(text)


def pre_filing_check(db_path, draft, limits=None) -> dict:
    """Check a draft against person-written limits before export. No AI is used.

    Warnings carry a code, a detail and, where they apply, offsets in `text`.
    The engine supplies no word lists of its own: jargon terms and aggressive
    phrases come only from `limits`.
    """
    if not isinstance(draft, dict):
        raise ValueError("draft must be a dict")
    text = draft.get("text")
    if not isinstance(text, str):
        raise ValueError("draft text must be a string")
    doc_type = draft.get("doc_type")
    if not isinstance(doc_type, str):
        raise ValueError("draft doc_type must be a string")
    points = _draft_points(draft)
    rules = _filing_limits(limits)
    warnings = []
    conn = core.open_uclrcde_db(db_path)
    try:
        documents, provenance = _verified_library(conn)
    finally:
        conn.close()
    verified_ids = {doc_id for doc_id, _ in documents}

    tied_citations = set()
    tied_doc_ids = set()
    for point in points:
        for authority in point["authorities"]:
            if "citation" in authority:
                normalized = _normalized_citation(authority["citation"])
                tied_citations.add((normalized or authority["citation"].strip()).casefold())
            else:
                tied_doc_ids.add(authority["doc_id"].strip())
    for item in oracle.find_canadian_citations(text):
        if item["status"] != "FORMAT_OK":
            continue
        if item["normalized"].casefold() in tied_citations:
            continue
        if tied_doc_ids & set(_documents_for_citation(item["normalized"], documents, provenance)):
            continue
        warnings.append(
            {
                "code": "UNTIED_AUTHORITY",
                "detail": "remove or explain",
                "citation": item["citation"],
                "start": item["start"],
                "end": item["end"],
            }
        )

    for point_number, point in enumerate(points, 1):
        for authority_number, authority in enumerate(point["authorities"], 1):
            reasons = []
            if not authority.get("pinpoint", "").strip():
                reasons.append("no pinpoint")
            if "doc_id" in authority:
                doc_id = authority["doc_id"].strip()
                if doc_id not in verified_ids:
                    reasons.append("not a locked document that passes its seal check")
                    doc_id = None
            else:
                normalized = _normalized_citation(authority["citation"])
                matches = _documents_for_citation(normalized, documents, provenance) if normalized else []
                doc_id = matches[0] if matches else None
                if doc_id is None:
                    reasons.append("the citation matches no locked document")
            exact_words = authority.get("exact_words", "")
            if doc_id is not None:
                if not exact_words.strip():
                    reasons.append("no exact words")
                elif not sources.verify_quote_in_locked_document(db_path, doc_id, exact_words)["verified"]:
                    reasons.append("the exact words are not in the locked document")
            if reasons:
                warnings.append(
                    {
                        "code": "AUTHORITY_NOT_VERIFIED",
                        "detail": "; ".join(reasons),
                        "point": point_number,
                        "authority": authority_number,
                        "doc_id": doc_id,
                    }
                )
        if len(point["authorities"]) > rules["max_authorities_per_point"]:
            warnings.append(
                {
                    "code": "TOO_MANY_AUTHORITIES",
                    "detail": f"{len(point['authorities'])} authorities; the limit is {rules['max_authorities_per_point']}",
                    "point": point_number,
                }
            )

    word_count = len(text.split())
    if doc_type in rules["max_words"]:
        if word_count > rules["max_words"][doc_type]:
            warnings.append(
                {"code": "TOO_LONG", "detail": f"{word_count} words; the limit for {doc_type} is {rules['max_words'][doc_type]}"}
            )
    else:
        warnings.append(
            {"code": "NO_LENGTH_LIMIT_SET", "detail": f"A person must set a word limit for {doc_type!r} before export."}
        )

    for start, end in _sentence_spans(text):
        count = len(text[start:end].split())
        if count > rules["max_sentence_words"]:
            lead = len(text[start:end]) - len(text[start:end].lstrip())
            warnings.append(
                {
                    "code": "LONG_SENTENCE",
                    "detail": f"{count} words; the limit is {rules['max_sentence_words']}",
                    "start": start + lead,
                    "end": end,
                }
            )

    for term, meaning in rules["jargon"].items():
        found = re.search(re.escape(term), text, re.IGNORECASE)
        if found and not re.search(re.escape(meaning), text, re.IGNORECASE):
            warnings.append(
                {
                    "code": "JARGON_UNEXPLAINED",
                    "detail": f"Explain {term!r} as: {meaning}",
                    "start": found.start(),
                    "end": found.end(),
                }
            )

    for phrase in rules["aggressive_phrases"]:
        found = re.search(re.escape(phrase), text, re.IGNORECASE)
        if found:
            warnings.append(
                {"code": "TONE", "detail": f"Consider rewording {phrase!r}", "start": found.start(), "end": found.end()}
            )

    if draft.get("signed_off") is not True:
        status = "BLOCKED_NO_SIGN_OFF"
    elif warnings:
        status = "NEEDS_ATTENTION"
    else:
        status = "READY_TO_EXPORT"
    return {"status": status, "warnings": warnings, "word_count": word_count, "notice": core.LEGAL_INFORMATION_NOTICE}


# LS-C05: REASONABLE_CARE_RECEIPT (T29)
def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _receipt_hash(receipt: dict) -> str:
    return _sha256(_canonical_json({key: value for key, value in receipt.items() if key != "receipt_sha256"}))


def _ensure_care_receipts(conn) -> None:
    with conn:
        for statement in _CARE_RECEIPTS_SCHEMA:
            conn.execute(statement)


def build_receipt(db_path, case_id, document_text, source_doc_ids, check_results, signed_by, signed_on) -> dict:
    """Seal a record of which sources and checks stood behind a document. Stored once, never changed."""
    case_id = _text(case_id, "case_id")
    if not isinstance(document_text, str) or not document_text:
        raise ValueError("document_text must be the document's text")
    if isinstance(source_doc_ids, (str, bytes)) or not isinstance(source_doc_ids, (list, tuple)):
        raise ValueError("source_doc_ids must be a list of locked doc_ids")
    doc_ids = [_text(doc_id, "doc_id") for doc_id in source_doc_ids]
    if len(set(doc_ids)) != len(doc_ids):
        raise ValueError("source_doc_ids lists the same document twice")
    if not isinstance(check_results, list):
        raise ValueError("check_results must be a list")
    for check in check_results:
        if not isinstance(check, dict) or not isinstance(check.get("name"), str) or not isinstance(check.get("status"), str):
            raise ValueError("each check needs a string name and status")
    try:
        checks = json.loads(_canonical_json(check_results))
    except (TypeError, ValueError) as exc:
        raise ValueError("check_results must hold plain JSON values") from exc
    signed_by = _text(signed_by, "signed_by")
    signed_on = sources._parse_date(signed_on, "signed_on").isoformat()
    conn = core.open_uclrcde_db(db_path)
    try:
        case_id = core._require_matter(conn, case_id)["matter_id"]
        source_rows = []
        for doc_id in doc_ids:
            sealed = core._verified_document(conn, doc_id)
            link = None
            for table in ("official_law_provenance", "source_provenance"):
                if link is None and _table_exists(conn, table):
                    row = conn.execute(f"SELECT source_url FROM {table} WHERE doc_id = ?", (doc_id,)).fetchone()
                    link = row[0] if row else None
            source_rows.append({"doc_id": doc_id, "sha256": sealed["sha256"], "link": link or "own document"})
    finally:
        conn.close()
    for row in source_rows:
        row["notice"] = oracle.source_notice_for(db_path, row["doc_id"])
    receipt = {
        "case_id": case_id,
        "document_sha256": _sha256(document_text),
        "sources": source_rows,
        "checks": checks,
        "signed_by": signed_by,
        "signed_on": signed_on,
        "statement": RECEIPT_STATEMENT,
    }
    receipt["receipt_sha256"] = _receipt_hash(receipt)
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_care_receipts(conn)
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO care_receipts (receipt_sha256, case_id, document_sha256, receipt_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    receipt["receipt_sha256"], case_id, receipt["document_sha256"], _canonical_json(receipt),
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
    finally:
        conn.close()
    return receipt


def verify_receipt(db_path, receipt_json, document_text) -> dict:
    """Return RECEIPT_ALTERED, UNKNOWN_RECEIPT, DOCUMENT_CHANGED or MATCH."""
    if not isinstance(receipt_json, str):
        raise ValueError("receipt_json must be the receipt's JSON text")
    if not isinstance(document_text, str):
        raise ValueError("document_text must be the document's text")
    try:
        receipt = json.loads(receipt_json)
    except json.JSONDecodeError:
        receipt = None
    claimed = receipt.get("receipt_sha256") if isinstance(receipt, dict) else None
    if not isinstance(claimed, str) or _receipt_hash(receipt) != claimed:
        return {"status": "RECEIPT_ALTERED", "receipt_sha256": claimed if isinstance(claimed, str) else None}
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_care_receipts(conn)
        row = conn.execute("SELECT document_sha256 FROM care_receipts WHERE receipt_sha256 = ?", (claimed,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return {"status": "UNKNOWN_RECEIPT", "receipt_sha256": claimed}
    if _sha256(document_text) != receipt.get("document_sha256") or row[0] != receipt.get("document_sha256"):
        return {"status": "DOCUMENT_CHANGED", "receipt_sha256": claimed}
    return {"status": "MATCH", "receipt_sha256": claimed}


__all__ = [
    "RECEIPT_STATEMENT",
    "DEFAULT_FILING_LIMITS",
    "closest_wording",
    "explain_unverified_claims",
    "pre_filing_check",
    "build_receipt",
    "verify_receipt",
]
