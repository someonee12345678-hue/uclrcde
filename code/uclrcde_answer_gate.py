"""Search manager and answer gate: the main brain's legal search (Batch BR-1).

Searches a matter's locked originals first, then signed meanings, and reaches
the web only when it is switched on and nothing local answered. Every answer
gets exactly one label. The tool gives legal information only, never advice
or a predicted outcome. No AI model is called and no network is opened here.

Inputs: a database path, a matter id and plain dicts, as each function says.
Outputs: plain dicts. Errors: bad input shapes raise ValueError whose message
starts with a BR_ code; search and answer outcomes are returned, not raised.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from typing import Callable

import uclrcde_clerk as clerk
import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_p0_search as p0_search
import uclrcde_sources as sources

ANSWER_LABELS = ("VERIFIED", "NEEDS VALIDATION", "CAN'T ANSWER")

_ENTRY_KEYS = {
    "term", "meaning", "synonyms", "source_doc_id", "source_quote",
    "written_by", "written_on", "signed_off_by", "signed_off_on",
}
_SETTINGS_KEYS = {"web_step", "route_record", "blocked_terms", "limit"}
_ROUTE_KEYS = {"vendor", "route", "date", "terms", "checked_by"}
_SEARCH_KEYS = {
    "status", "case_id", "question", "steps", "hits", "terms",
    "web_items", "decision_steps", "notice", "ai_used",
}
_INITIALS = re.compile(r"[A-Za-z]{1,8}")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_CATALOG_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS br_catalog_terms ("
    "row_id INTEGER PRIMARY KEY, term_key TEXT NOT NULL, version INTEGER NOT NULL, "
    "entry_json TEXT NOT NULL, entry_sha256 TEXT NOT NULL, review TEXT NOT NULL, "
    "recorded_at TEXT NOT NULL, UNIQUE(term_key, version))"
)
_PREDICTION_REASON = (
    "This asks for a predicted outcome. This tool gives legal information only, "
    "never predictions or advice."
)


def _canonical(value) -> str:
    """Canonical JSON text. Inputs: any JSON value. Outputs: text. Errors: TypeError."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(text: str) -> str:
    """SHA-256 of text. Inputs: text. Outputs: lowercase hex. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_text(value, longest: int) -> bool:
    """True for non-blank text of at most `longest` characters."""
    return isinstance(value, str) and bool(value.strip()) and len(value) <= longest


def _is_real_date(value) -> bool:
    """True for a real calendar date written YYYY-MM-DD."""
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_whole(value, low: int, high: int) -> bool:
    """True for an int (never a bool) from low to high."""
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _check_question(question, code: str) -> str:
    """Return a good question or raise ValueError starting with `code`."""
    if not _is_text(question, 1000):
        raise ValueError(f"{code}: question must be text of 1 to 1000 characters")
    return question


def _check_settings(settings) -> dict:
    """Return settings if they are well formed, else raise BR_BAD_SETTINGS."""
    if not isinstance(settings, dict):
        raise ValueError("BR_BAD_SETTINGS: settings must be a dict")
    unknown = sorted(set(settings) - _SETTINGS_KEYS)
    if unknown:
        raise ValueError(f"BR_BAD_SETTINGS: unknown setting {unknown[0]!r}")
    if settings.get("web_step", "OFF") not in ("OFF", "ON"):
        raise ValueError("BR_BAD_SETTINGS: web_step must be OFF or ON")
    if "limit" in settings and not _is_whole(settings["limit"], 1, 100):
        raise ValueError("BR_BAD_SETTINGS: limit must be a whole number from 1 to 100")
    return settings


# BR-1-01
def record_catalog_term(db_path: str, entry: dict) -> dict:
    """Record one catalog term as the next version of that term.

    Inputs: database path and an entry with exactly term, meaning, synonyms,
    source_doc_id, source_quote, written_by, written_on, signed_off_by and
    signed_off_on. Outputs: {"status": "RECORDED" or "ALREADY_RECORDED",
    "term_key", "version", "review"}. Errors: BR_BAD_TERM for a bad entry or
    a writer signing their own term; BR_QUOTE_NOT_FOUND when the quote is not
    in the locked document; the reused check's ValueError for a bad document.
    """
    if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
        raise ValueError("BR_BAD_TERM: entry must have exactly the nine catalog keys")
    synonyms = entry["synonyms"]
    if not _is_text(entry["term"], 80) or not _is_text(entry["meaning"], 500):
        raise ValueError("BR_BAD_TERM: term (1-80) and meaning (1-500) must be text")
    if not isinstance(synonyms, list) or len(synonyms) > 10 or len(set(synonyms)) != len(synonyms):
        raise ValueError("BR_BAD_TERM: synonyms must be a list of 0 to 10 distinct phrases")
    if not all(_is_text(item, 80) for item in synonyms):
        raise ValueError("BR_BAD_TERM: each synonym must be text of 1 to 80 characters")
    if not _is_text(entry["source_doc_id"], 200) or not isinstance(entry["source_quote"], str) or not entry["source_quote"].strip():
        raise ValueError("BR_BAD_TERM: source_doc_id and source_quote must be text")
    writer, signer = entry["written_by"], entry["signed_off_by"]
    if not isinstance(writer, str) or not _INITIALS.fullmatch(writer) or not _is_real_date(entry["written_on"]):
        raise ValueError("BR_BAD_TERM: written_by must be 1-8 letters and written_on a real date")
    if (signer is None) != (entry["signed_off_on"] is None):
        raise ValueError("BR_BAD_TERM: the sign-off is half given")
    if signer is not None:
        if not isinstance(signer, str) or not _INITIALS.fullmatch(signer) or not _is_real_date(entry["signed_off_on"]):
            raise ValueError("BR_BAD_TERM: signed_off_by must be 1-8 letters and signed_off_on a real date")
        if signer.casefold() == writer.casefold():
            raise ValueError("BR_BAD_TERM: a writer cannot sign off their own term")
        if entry["signed_off_on"] < entry["written_on"]:
            raise ValueError("BR_BAD_TERM: the sign-off date is before the written date")
    checked = sources.verify_quote_in_locked_document(db_path, entry["source_doc_id"], entry["source_quote"])
    if not checked["verified"]:
        raise ValueError("BR_QUOTE_NOT_FOUND: the quote is not in the locked document")
    term_key = " ".join(entry["term"].split()).casefold()
    digest = _sha256(_canonical(entry))
    review = "SIGNED" if signer is not None else "NOT CHECKED"
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(_CATALOG_SCHEMA)
            latest = conn.execute(
                "SELECT version, entry_sha256 FROM br_catalog_terms WHERE term_key = ? ORDER BY version DESC LIMIT 1",
                (term_key,),
            ).fetchone()
            if latest is not None and latest[1] == digest:
                return {"status": "ALREADY_RECORDED", "term_key": term_key, "version": latest[0], "review": review}
            version = 1 if latest is None else latest[0] + 1
            conn.execute(
                "INSERT INTO br_catalog_terms (term_key, version, entry_json, entry_sha256, review, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (term_key, version, _canonical(entry), digest, review, datetime.now(timezone.utc).replace(microsecond=0).isoformat()),
            )
    finally:
        conn.close()
    return {"status": "RECORDED", "term_key": term_key, "version": version, "review": review}


# BR-1-02
def look_up_catalog_terms(db_path: str, question: str) -> dict:
    """Find the latest catalog terms whose words appear in a question.

    Inputs: database path and a question (1-1000 characters). Outputs:
    {"step": "catalog", "status": "OK", "matches", "decision_steps"}; matches
    are sorted by term_key and each carries its review. Reads only. Errors:
    BR_BAD_QUESTION for a question that is blank, not text or too long.
    """
    _check_question(question, "BR_BAD_QUESTION")
    conn = core.open_uclrcde_db(db_path)
    try:
        has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'br_catalog_terms'").fetchone()
        rows = []
        if has_table:
            rows = conn.execute(
                "SELECT t.term_key, t.version, t.review, t.entry_json FROM br_catalog_terms t "
                "WHERE t.version = (SELECT MAX(version) FROM br_catalog_terms WHERE term_key = t.term_key) "
                "ORDER BY t.term_key"
            ).fetchall()
    finally:
        conn.close()
    matches = []
    for term_key, version, review, entry_json in rows:
        entry = json.loads(entry_json)
        phrases = [entry["term"]] + list(entry["synonyms"])
        for phrase in phrases:
            found = re.search(r"(?<![^\W_])" + re.escape(phrase) + r"(?![^\W_])", question, re.IGNORECASE)
            if found:
                matches.append({
                    "term_key": term_key, "version": version, "review": review,
                    "matched_text": found.group(0), "search_phrases": phrases,
                    "source_doc_id": entry["source_doc_id"],
                })
                break
    return {
        "step": "catalog", "status": "OK", "matches": matches,
        "decision_steps": [{"step": "catalog_lookup", "made_by": "CODE"}],
    }


# BR-1-03
def _valid_route(route) -> bool:
    """True for a route record with the five non-blank fields and a real date."""
    if not isinstance(route, dict) or set(route) != _ROUTE_KEYS:
        return False
    if not all(isinstance(route[key], str) and route[key].strip() for key in _ROUTE_KEYS):
        return False
    return _is_real_date(route["date"])


def _web_blocked(reason: str) -> dict:
    """A BLOCKED web-step result with its reason."""
    return {
        "step": "web", "status": "BLOCKED", "reason": reason, "items": [],
        "decision_steps": [{"step": "web_step", "made_by": "CODE"}],
    }


def _valid_web_items(items) -> bool:
    """True for 0 to 10 dicts holding exactly title, an https url and snippet."""
    if not isinstance(items, list) or len(items) > 10:
        return False
    for item in items:
        if not isinstance(item, dict) or set(item) != {"title", "url", "snippet"}:
            return False
        if not all(isinstance(item[key], str) for key in item) or not item["url"].startswith("https://"):
            return False
    return True


def run_web_step(query: str, settings: dict, web_fn: Callable | None = None) -> dict:
    """Run the web step, which is OFF unless the settings switch it on.

    Inputs: a public query, settings and an optional adapter `web_fn(query)`.
    Outputs: {"step": "web", "status": "OK" or "BLOCKED", "items", ...}; every
    item is labelled NEEDS VALIDATION because web text is not a locked
    original. No network is opened here. Errors: BR_BAD_SETTINGS for bad
    settings; BR_BAD_QUESTION for a blank query.
    """
    _check_settings(settings)
    if not isinstance(query, str) or not query.strip():
        raise ValueError("BR_BAD_QUESTION: query must be non-blank text")
    if settings.get("web_step", "OFF") == "OFF":
        return _web_blocked("the web step is OFF")
    if "route_record" not in settings:
        return _web_blocked("no route record was given")
    if not _valid_route(settings["route_record"]):
        return _web_blocked("the route record is bad")
    allowed = sources.check_public_law_query(query, settings.get("blocked_terms", []), "PUBLIC_LAW")
    if not allowed["allowed"]:
        return _web_blocked(allowed["reason"])
    if web_fn is None:
        return _web_blocked("no web adapter was given")
    try:
        items = web_fn(query)
    except Exception:
        return _web_blocked("the web adapter failed")
    if not _valid_web_items(items):
        return _web_blocked("the web adapter returned a bad shape")
    return {
        "step": "web", "status": "OK",
        "items": [{**item, "label": "NEEDS VALIDATION"} for item in items],
        "decision_steps": [{"step": "web_step", "made_by": "CODE"}],
    }


# BR-1-04
def _check_request(request) -> tuple[str, list]:
    """Return (question, phrases) of a good request, else raise BR_BAD_REQUEST."""
    if not isinstance(request, dict) or set(request) != {"question", "phrases"}:
        raise ValueError("BR_BAD_REQUEST: request must have exactly question and phrases")
    _check_question(request["question"], "BR_BAD_REQUEST")
    phrases = request["phrases"]
    if not isinstance(phrases, list) or not 1 <= len(phrases) <= 5:
        raise ValueError("BR_BAD_REQUEST: phrases must be a list of 1 to 5")
    if not all(_is_text(item, 100) for item in phrases):
        raise ValueError("BR_BAD_REQUEST: each phrase must be text of 1 to 100 characters")
    if len({item.strip().casefold() for item in phrases}) != len(phrases):
        raise ValueError("BR_BAD_REQUEST: phrases must be distinct")
    return request["question"], phrases


def _search_phrases(db_path, case_id, phrases, limit, hits, found_by, term_key=None) -> str | None:
    """Add new keyword hits to `hits`; return a BLOCKED reason or None."""
    seen = {hit["doc_id"] for hit in hits}
    for phrase in phrases:
        result = p0_search.build_p0_local_search(db_path, case_id, phrase, limit)
        if result["status"] == "BLOCKED":
            return result["reason"]
        for hit in result["hits"]:
            if hit["doc_id"] in seen:
                continue
            seen.add(hit["doc_id"])
            found = {"doc_id": hit["doc_id"], "sha256": hit["sha256"], "excerpt": hit["excerpt"],
                     "phrase": phrase, "found_by": found_by}
            if term_key is not None:
                found["term_key"] = term_key
            hits.append(found)
    return None


def run_search_request(db_path: str, case_id: str, request: dict, settings: dict, web_fn: Callable | None = None) -> dict:
    """Search locked originals first, then signed meanings, then (if on) the web.

    Inputs: database path, matter id, a request with exactly question and
    phrases, settings and an optional web adapter. Outputs: {"status": "OK" or
    "BLOCKED", "case_id", "question", "steps", "hits", "terms", "web_items",
    "decision_steps", "notice", "ai_used": False}. Errors: BR_BAD_REQUEST for a
    bad request; BR_BAD_SETTINGS for bad settings or limit.
    """
    question, phrases = _check_request(request)
    _check_settings(settings)
    limit = settings.get("limit", 20)
    hits: list = []
    steps: list = []
    decisions = [{"step": "keyword_search", "made_by": "CODE"}]

    def stopped(reason: str, terms: list) -> dict:
        return {"status": "BLOCKED", "case_id": case_id, "question": question, "steps": steps,
                "hits": hits, "terms": terms, "web_items": [], "decision_steps": decisions,
                "reason": reason, "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False}

    reason = _search_phrases(db_path, case_id, phrases, limit, hits, "keyword")
    if reason is not None:
        steps.append({"step": "keyword", "status": "BLOCKED", "hit_count": len(hits), "reason": reason})
        return stopped(reason, [])
    steps.append({"step": "keyword", "status": "OK", "hit_count": len(hits)})
    keyword_found = bool(hits)
    catalog = look_up_catalog_terms(db_path, question)
    decisions.append({"step": "catalog_lookup", "made_by": "CODE"})
    terms = catalog["matches"]
    catalog_step = {**catalog, "hit_count": 0}
    steps.append(catalog_step)
    if not keyword_found:
        for review in ("SIGNED", "NOT CHECKED"):
            for match in (m for m in terms if m["review"] == review):
                reason = _search_phrases(db_path, case_id, match["search_phrases"], limit, hits,
                                         f"catalog:{review}", match["term_key"])
                catalog_step["hit_count"] = len(hits)
                if reason is not None:
                    catalog_step.update({"status": "BLOCKED", "reason": reason})
                    return stopped(reason, terms)
    if hits:
        web = {"step": "web", "status": "SKIPPED", "reason": "local locked sources answered first"}
    else:
        web = run_web_step(question, settings, web_fn)
    steps.append(web)
    decisions.append({"step": "web_step", "made_by": "CODE"})
    return {"status": "OK", "case_id": case_id, "question": question, "steps": steps, "hits": hits,
            "terms": terms, "web_items": web.get("items", []) if web["status"] == "OK" else [],
            "decision_steps": decisions, "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False}


# BR-1-05
def _check_search_result(case_id, search_result) -> None:
    """Raise BR_BAD_SEARCH unless the search result has BR-1-04's keys and this matter."""
    if not isinstance(search_result, dict) or not _SEARCH_KEYS <= set(search_result):
        raise ValueError("BR_BAD_SEARCH: search_result is missing keys from the search request")
    if search_result["case_id"] != case_id:
        raise ValueError("BR_BAD_SEARCH: search_result belongs to another matter")
    if not isinstance(search_result["hits"], list) or not isinstance(search_result["terms"], list):
        raise ValueError("BR_BAD_SEARCH: hits and terms must be lists")


def _check_answer(answer) -> None:
    """Raise BR_BAD_ANSWER unless a supplied answer has text, quotes and made_by."""
    if not isinstance(answer, dict) or set(answer) != {"text", "quotes", "made_by"}:
        raise ValueError("BR_BAD_ANSWER: answer must have exactly text, quotes and made_by")
    if not _is_text(answer["text"], 2000) or answer["made_by"] not in ("PERSON", "AI"):
        raise ValueError("BR_BAD_ANSWER: text must be 1-2000 characters and made_by PERSON or AI")
    quotes = answer["quotes"]
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 5:
        raise ValueError("BR_BAD_ANSWER: quotes must be a list of 1 to 5")
    for quote in quotes:
        if (not isinstance(quote, dict) or set(quote) != {"doc_id", "quote"}
                or not all(isinstance(quote[key], str) and quote[key].strip() for key in quote)):
            raise ValueError("BR_BAD_ANSWER: each quote must be {doc_id, quote} text")


def _result(label: str, reasons: list, text, quotes: list, search_result: dict, made_by: str) -> dict:
    """Build the label_answer result with its three extra decision steps."""
    ids: list = []
    for quote in quotes:
        if quote["doc_id"] not in ids:
            ids.append(quote["doc_id"])
    return {
        "label": label, "reasons": reasons, "answer_text": text, "quotes": quotes, "source_doc_ids": ids,
        "decision_steps": list(search_result["decision_steps"]) + [
            {"step": "answer_text", "made_by": made_by},
            {"step": "quote_check", "made_by": "CODE"},
            {"step": "label", "made_by": "CODE"},
        ],
        "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False,
    }


def _check_quotes(db_path, case_id, quotes: list) -> list:
    """Check each quote against its locked document in this matter."""
    conn = core.open_uclrcde_db(db_path)
    try:
        owners = {q["doc_id"]: conn.execute("SELECT case_id FROM source_documents WHERE doc_id = ?", (q["doc_id"],)).fetchone()
                  for q in quotes}
    finally:
        conn.close()
    checked = []
    for number, quote in enumerate(quotes, start=1):
        doc_id, owner = quote["doc_id"], owners[quote["doc_id"]]
        if owner is None or owner[0] != case_id:
            verified, reason = False, f"quote {number}: document {doc_id} is not locked in this matter"
        else:
            try:
                verified = sources.verify_quote_in_locked_document(db_path, doc_id, quote["quote"])["verified"]
                reason = (f"quote {number} matched locked document {doc_id}" if verified
                          else f"quote {number} is not in locked document {doc_id}")
            except ValueError as error:
                verified, reason = False, f"quote {number}: {error}"
        checked.append({"doc_id": doc_id, "quote": quote["quote"], "verified": verified, "reason": reason})
    return checked


def label_answer(db_path: str, case_id: str, search_result: dict, answer: dict | None = None) -> dict:
    """Give an answer exactly one label: VERIFIED, NEEDS VALIDATION or CAN'T ANSWER.

    Inputs: database path, matter id, a run_search_request result and an
    optional answer {"text", "quotes", "made_by"}. Outputs: {"label",
    "reasons", "answer_text", "quotes", "source_doc_ids", "decision_steps",
    "notice", "ai_used": False}. VERIFIED only when code matched every quote
    to a locked original that this search found. Errors: BR_BAD_SEARCH for a
    bad search result or another matter; BR_BAD_ANSWER for a bad answer.
    """
    _check_search_result(case_id, search_result)
    if answer is not None:
        _check_answer(answer)
    made_by = "CODE" if answer is None else answer["made_by"]
    if oracle.is_prediction_request(search_result["question"]):
        return _result("CAN'T ANSWER", [_PREDICTION_REASON], None, [], search_result, "CODE")
    if search_result["status"] == "BLOCKED":
        reason = search_result.get("reason") or "the search was blocked"
        return _result("CAN'T ANSWER", [reason], None, [], search_result, "CODE")
    if answer is None:
        hits = search_result["hits"][:3]
        if not hits:
            if search_result["web_items"]:
                return _result("NEEDS VALIDATION", ["Only web results were found; web text is not a locked original."],
                               None, [], search_result, "CODE")
            return _result("CAN'T ANSWER", ["No locked source in this matter matches. Nothing is guessed."],
                           None, [], search_result, "CODE")
        text = "\n".join(hit["excerpt"] for hit in hits)
        quotes = [{"doc_id": hit["doc_id"], "quote": hit["excerpt"]} for hit in hits]
    else:
        text, quotes = answer["text"], answer["quotes"]
        refusal = clerk.check_clerk_text(text)
        if refusal["status"] != "CLERK_SAFE":
            return _result("CAN'T ANSWER", [f"{refusal['status']}: this tool gives legal information only, never advice or predictions."],
                           None, [], search_result, made_by)
    checked = _check_quotes(db_path, case_id, quotes)
    found_by = {hit["doc_id"]: hit["found_by"] for hit in search_result["hits"]}
    reasons = [item["reason"] for item in checked if not item["verified"]]
    for item in checked:
        if item["verified"] and found_by.get(item["doc_id"]) not in ("keyword", "catalog:SIGNED"):
            how = found_by.get(item["doc_id"])
            reasons.append(f"document {item['doc_id']} was not found by a keyword or signed-term search in this request"
                           if how is None else f"document {item['doc_id']} was found only through {how}")
    for term in search_result["terms"]:
        if term["review"] == "NOT CHECKED":
            reasons.append(f"term \"{term['term_key']}\" is NOT CHECKED (no human sign-off)")
    if reasons:
        return _result("NEEDS VALIDATION", reasons, text, checked, search_result, made_by)
    return _result("VERIFIED", [item["reason"] for item in checked], text, checked, search_result, made_by)
