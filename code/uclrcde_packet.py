"""Build local Oracle packets from locked messages and the case spine."""

from __future__ import annotations

import json
import locale
import re
import sqlite3
import threading
from contextlib import closing
from datetime import date
from uuid import uuid4

import uclrcde_case_spine as spine
import uclrcde_core as core
import uclrcde_mcp as mcp
import uclrcde_oracle_engine as oracle
import uclrcde_privacy as privacy
import uclrcde_sources as sources


_MESSAGE_TYPE = "OP1_PERSON_MESSAGE"
_MESSAGE_CLASSES = ("NEW_FACT", "CORRECTION", "QUESTION", "MORE_COMING")
_FACT_CLASSES = ("NEW_FACT", "CORRECTION")
_MESSAGE_LOCK = threading.RLock()
_CORRECTION = re.compile(r"\b(?:actually|correction|i meant|that's wrong)\b|\bnot\s+.+?\s+but\s+\S", re.I)
_QUESTION = re.compile(r"^(?:who|whom|what|when|where|why|how|which|whose|am|is|are|was|were|can|could|should|"
                       r"would|will|shall|do|does|did|has|have|had|may|must)\b", re.I)
_MORE_COMING = re.compile(r"\b(?:more coming|wait|i'll send|part 1 of)\b", re.I)
_ISO_DATE = re.compile(r"(?<![\w-])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![\w-])")
_WRITTEN_DATE = re.compile(oracle._WRITTEN_DATE.pattern, re.I)
_DATE_TEXT = re.compile(rf"{_ISO_DATE.pattern}|{_WRITTEN_DATE.pattern}", re.I)
_MONTH_NUMBER = {month.casefold(): i for i, month in enumerate(oracle._MONTHS.split("|"), 1)}
_ROLES = frozenset({"applicant", "respondent", "petitioner", "claimant", "plaintiff", "defendant",
                    "appellant", "witness", "parent", "guardian", "child", "counsel", "intervener"})

_SORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS op1_message_sorts (
    doc_id TEXT PRIMARY KEY REFERENCES source_documents(doc_id),
    classification TEXT NOT NULL,
    replaces_fact_id INTEGER REFERENCES intake_facts(fact_id)
)
"""
_FACT_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS op1_message_fact_once ON intake_facts(source_ref)
WHERE source_ref GLOB 'OP1-MESSAGE-* message'
"""
_MEMORY_VIEW = """
CREATE VIEW IF NOT EXISTS op1_memory_evidence AS
SELECT d.case_id, d.doc_id, d.source_type, d.raw_text, d.sha256, f.fact_id, f.text AS quote,
       f.event_date, f.added_at, s.replaces_fact_id
FROM op1_message_sorts AS s
JOIN source_documents AS d ON d.doc_id = s.doc_id
JOIN intake_facts AS f ON f.source_ref = d.doc_id || ' message'
JOIN intake_sessions AS i ON i.intake_id = f.intake_id AND i.case_id = d.case_id
WHERE s.classification IN ('NEW_FACT', 'CORRECTION')
"""


def _result(status, **fields):
    return {"status": status, **fields, "notice": core.LEGAL_INFORMATION_NOTICE}


def _refused(reason):
    return _result("REFUSED", reason=reason)


def _ensure_message_tables(conn):
    oracle._ensure_intake_tables(conn)
    for statement in (_SORT_SCHEMA, _FACT_INDEX, _MEMORY_VIEW):
        conn.execute(statement)


def _message_input(message):
    if isinstance(message, str):
        return message, None, None
    if isinstance(message, dict) and set(message) <= {"text", "message_id", "replaces_fact_id"}:
        message_id, target = message.get("message_id"), message.get("replaces_fact_id")
        if ((message_id is None or isinstance(message_id, str) and message_id)
                and (target is None or type(target) is int and target > 0)):
            return message.get("text"), message_id, target
    raise ValueError("Give the person's message text and, if needed, its message ID or the earlier fact ID.")


def _choices(text):
    words = " ".join(text.replace("’", "'").replace("‘", "'").split())
    matches = []
    if _CORRECTION.search(words):
        matches.append("CORRECTION")
    if words.endswith("?") or _QUESTION.match(words):
        matches.append("QUESTION")
    if _MORE_COMING.search(words):
        matches.append("MORE_COMING")
    return matches or ["NEW_FACT"]


def _message_rows(conn, case_id):
    columns = "d.doc_id, d.raw_text, d.sha256, d.locked_at"
    if not mcp._table_exists(conn, "op1_message_sorts"):
        sql = f"SELECT {columns}, NULL, NULL, NULL FROM source_documents d"
    else:
        sql = (f"SELECT {columns}, s.classification, f.fact_id, s.replaces_fact_id FROM source_documents d "
               "LEFT JOIN op1_message_sorts s ON s.doc_id = d.doc_id "
               "LEFT JOIN intake_facts f ON f.source_ref = d.doc_id || ' message'")
    rows = conn.execute(sql + " WHERE d.case_id = ? AND d.source_type = ? ORDER BY d.rowid", (case_id, _MESSAGE_TYPE))
    names = ("message_id", "text", "sha256", "received_at", "classification", "fact_id", "replaces_fact_id")
    return [dict(zip(names, row)) for row in rows]


def _pending_message(rows, text, message_id, resolving):
    if message_id is not None:
        match = next((row for row in rows if row["message_id"] == message_id), None)
        if match is None or match["text"] != text or match["sha256"] != core._sha256_text(text):
            raise ValueError("The message ID must refer to the same locked message in this case.")
        return match
    return next((row for row in reversed(rows) if row["text"] == text and row["sha256"] == core._sha256_text(text)
                 and (resolving and row["classification"] is None or
                      row["classification"] in _FACT_CLASSES and row["fact_id"] is None)), None)


def _earlier_facts(rows, message_id):
    earlier = []
    superseded = {row["replaces_fact_id"] for row in rows}
    for row in rows:
        if row["message_id"] == message_id:
            break
        if row["classification"] in _FACT_CLASSES and row["fact_id"] is not None and row["fact_id"] not in superseded:
            earlier.append(row["fact_id"])
    return earlier


def _decide_message(conn, case_id, locked, choices, person_choice, target):
    stored = locked["classification"]
    if stored is not None:
        if ((person_choice is not None and person_choice != stored)
                or (target is not None and target != locked["replaces_fact_id"])):
            return _refused("This message already has a different classification or correction target.")
        return None
    kind = person_choice or (choices[0] if len(choices) == 1 else None)
    if kind is None:
        return _result("UNSURE", choices=choices, reason="Choose how this message should be sorted.")
    if target is not None and kind != "CORRECTION":
        return _refused("Only a correction may name a fact to replace.")
    if kind == "CORRECTION":
        available = _earlier_facts(_message_rows(conn, case_id), locked["message_id"])
        if target is None and len(available) == 1:
            target = available[0]
        if target not in available:
            if target is not None:
                return _refused("Name an earlier, current fact from this case.")
            return _result("UNSURE", choices=["CORRECTION"], earlier_fact_ids=available,
                           reason="Name the earlier fact this correction replaces.")
    conn.execute("INSERT INTO op1_message_sorts (doc_id, classification, replaces_fact_id) VALUES (?, ?, ?)",
                 (locked["message_id"], kind, target))
    locked.update(classification=kind, replaces_fact_id=target)
    return None


def _iso_day(text):
    if _ISO_DATE.fullmatch(text):
        return text if oracle._real_iso_date(text) else None
    if _WRITTEN_DATE.fullmatch(text):
        month = re.search(r"[A-Za-z]{3,}", text)[0].casefold()
        day, year = map(int, re.findall(r"\d+", text))
        try:
            return date(year, _MONTH_NUMBER[month], day).isoformat()
        except ValueError:
            pass
    return None


def _one_date(text):
    dates = {_iso_day(match[0]) for match in _DATE_TEXT.finditer(text)} - {None}
    return next(iter(dates)) if len(dates) == 1 else ""


def _intake_message_fact(db_path, conn, case_id, message):
    reference = message["message_id"] + " message"
    existing = conn.execute("SELECT fact_id FROM intake_facts WHERE source_ref = ?", (reference,)).fetchone()
    if existing:
        return existing[0]
    row = conn.execute(
        "SELECT s.intake_id FROM intake_sessions s WHERE s.case_id = ? AND NOT EXISTS "
        "(SELECT 1 FROM intake_closures c WHERE c.intake_id = s.intake_id) ORDER BY s.intake_id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    intake_id = row[0] if row else oracle.start_fact_intake(db_path, case_id, ["What happened in this case?"])["intake_id"]
    text = message["text"]
    when = _one_date(text)
    roles = sorted(set(re.findall(r"\b[a-z]+\b", text.casefold())) & _ROLES)
    fact = {"text": text, "event_date": when, "date_certainty": "exact" if when else "unknown",
            "source_ref": reference, "parties": roles}
    try:
        return oracle.add_intake_fact(db_path, intake_id, fact)["fact_id"]
    except sqlite3.IntegrityError:
        # Another call may have put the same locked message into intake first.
        existing = conn.execute("SELECT fact_id FROM intake_facts WHERE source_ref = ?", (reference,)).fetchone()
        if existing is None:
            raise
        return existing[0]


def sort_incoming_message(db_path, case_id, message, person_choice=None):
    """Lock and sort person text. A dict can also name message_id and replaces_fact_id."""
    try:
        text, message_id, target = _message_input(message)
        if not isinstance(text, str) or not text.strip():
            return _refused("Give a non-empty message.")
        if person_choice is not None and person_choice not in _MESSAGE_CLASSES:
            return _refused("Choose NEW_FACT, CORRECTION, QUESTION or MORE_COMING.")
        choices = _choices(text)
        if len(choices) > 1 and person_choice is not None and person_choice not in choices:
            return _refused("Choose one of the matching classes for this message.")
        with _MESSAGE_LOCK, closing(core.open_uclrcde_db(db_path)) as conn:
            case_id = core._require_matter(conn, case_id)["matter_id"]
            _ensure_message_tables(conn)
            rows = _message_rows(conn, case_id)
            existing = _pending_message(rows, text, message_id, person_choice is not None or target is not None)
            if existing is None:
                message_id = "OP1-MESSAGE-" + uuid4().hex
                core.ingest_and_lock_legal_source_document(db_path, case_id, message_id, "Incoming message", text, _MESSAGE_TYPE)
            else:
                message_id = existing["message_id"]
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                locked = next(row for row in _message_rows(conn, case_id) if row["message_id"] == message_id)
                refusal = _decide_message(conn, case_id, locked, choices, person_choice, target)
            metadata = {name: locked[name] for name in ("message_id", "sha256", "received_at")}
            metadata["doc_id"] = message_id
            if refusal is not None:
                return {**refusal, **metadata}
            if locked["classification"] in _FACT_CLASSES:
                locked["fact_id"] = _intake_message_fact(db_path, conn, case_id, locked)
            return _result(locked["classification"], **metadata, fact_id=locked["fact_id"],
                           replaces_fact_id=locked["replaces_fact_id"])
    except ValueError as error:
        return _refused(str(error))


def ready_to_answer(db_path, case_id):
    """Refuse readiness while a locked message is unresolved or more is coming."""
    try:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            case_id = core._require_matter(conn, case_id)["matter_id"]
            rows = _message_rows(conn, case_id)
    except ValueError as error:
        return _result("REFUSED", ready=False, reason=str(error))
    pending = [row["message_id"] for row in rows if row["classification"] is None or
               row["classification"] in _FACT_CLASSES and row["fact_id"] is None]
    waiting = bool(rows and rows[-1]["classification"] == "MORE_COMING")
    reason = "Sort the pending messages before answering." if pending else "Wait for the next message." if waiting else None
    return _result("BLOCKED" if reason else "READY", ready=reason is None, reason=reason,
                   unsorted_message_ids=pending, more_coming=waiting)


def consolidate_case_memory(db_path, case_id):
    """Check sorted, source-backed facts and retain unsupported and superseded items for history."""
    try:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            case_id = core._require_matter(conn, case_id)["matter_id"]
            items = mcp._op1_memory_snapshot(conn, case_id)
    except ValueError as error:
        return _refused(str(error))
    return _result("OK", items=items, history=[item for item in items if item["status"] != "SUPPORTED"])


def case_memory_for_turn(db_path, case_id):
    """Recheck the case's memory and return only supported items for the turn."""
    result = consolidate_case_memory(db_path, case_id)
    if result["status"] != "OK":
        return result
    return {**result, "items": [item for item in result["items"] if item["status"] == "SUPPORTED"]}


_FILE_NUMBER = re.compile(r"\b(?:court\s+)?file\s+(?:number|no\.?|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9./-]*\d[A-Z0-9/-]*)", re.I)
_SECTION_NUMBER = re.compile(r"\b(?:section|subsection|s\.)\s+([0-9]+(?:\.[0-9]+)*(?:\([a-z0-9]+\))*)", re.I)
_AMOUNT = re.compile(r"(?:\b(?:CAD|USD)\s+|\$\s*)[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?|"
                     r"\b[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?\s+(?:dollars?|cents?)\b", re.I)
_DEADLINE = re.compile(rf"\b(?:deadline|due(?:\s+on)?|(?:file|serve)\s+by)\b(?:\s+is)?\s*:?\s*({_DATE_TEXT.pattern})", re.I)
_FILED_SPINE_TYPES = {"pleading", "order", "affidavit", "exhibit"}


def _field(status, doc_id=None, value=None, quote=None):
    return {"status": status, "value": value if status == "VERIFIED" else status, "doc_id": doc_id, "quote": quote}


def _checked_field(db_path, documents, doc_id, quote):
    if not quote or not doc_id:
        return _field("NOT RECORDED")
    if doc_id in documents:
        try:
            checked = sources.verify_quote_in_locked_document(db_path, doc_id, quote)
            if checked["verified"]:
                exact = checked["original_text"]
                return _field("VERIFIED", doc_id, exact, exact)
        except ValueError:
            pass
    return _field("NOT VERIFIED", doc_id)


def _checked_date(db_path, documents, doc_id, day):
    if not day or not doc_id:
        return _field("NOT RECORDED")
    text = documents.get(doc_id, {}).get("raw_text", "")
    for match in _DATE_TEXT.finditer(text):
        if _iso_day(match[0]) == day:
            return _checked_field(db_path, documents, doc_id, match[0])
    return _field("NOT VERIFIED", doc_id)


def _date_order(field):
    day = _iso_day(field["value"]) if field["status"] == "VERIFIED" else None
    return day is None, day or ""


def _exact_fields(field):
    if field["status"] != "VERIFIED":
        return {}
    text, doc_id = field["quote"], field["doc_id"]
    result = {}
    for name, pattern in (("dates", _DATE_TEXT), ("file_numbers", _FILE_NUMBER),
                          ("section_numbers", _SECTION_NUMBER), ("amounts", _AMOUNT)):
        found = []
        for match in pattern.finditer(text):
            value = match[1] if match.lastindex else match[0]
            if name != "dates" or _iso_day(value) is not None:
                found.append(_field("VERIFIED", doc_id, value, match[0]))
        if found:
            result[name] = found
    return result


def _fact_item(field, when, **tags):
    return {**tags, "fact": field, "date": when, "exact_fields": _exact_fields(field)}


def _facts_for_summary(db_path, documents, timeline, memory):
    facts = []
    for row in timeline:
        doc_id = row["source_ref"].partition(" ")[0] if row["source_ref"] != "NONE" else None
        fact = _checked_field(db_path, documents, doc_id, row["verbatim_quote"])
        when = _checked_date(db_path, documents, doc_id, row["event_date"])
        facts.append(_fact_item(fact, when, row_id=row["row_id"], doc_type=row["doc_type"], threads=row["threads"]))
    for item in memory:
        if item["status"] == "SUPERSEDED":
            continue
        doc_id = item["doc_id"]
        if item["status"] == "SUPPORTED":
            fact = _field("VERIFIED", doc_id, item["quote"], item["quote"])
            when = _checked_date(db_path, documents, doc_id, _one_date(item["quote"]))
        else:
            fact = _field("NOT VERIFIED", doc_id)
            when = _field("NOT RECORDED")
        facts.append(_fact_item(fact, when, fact_id=item["fact_id"]))
    return sorted(facts, key=lambda item: _date_order(item["date"]))


def _filed_index(db_path, documents, timeline, docket):
    filings = {}
    for entry in docket:
        doc_id = entry["quote_ref"].partition(" ")[0]
        if doc_id in documents:
            filings.setdefault(doc_id, entry["event_date"])
    for row in timeline:
        doc_id = row["source_ref"].partition(" ")[0]
        if row["doc_type"] in _FILED_SPINE_TYPES and doc_id in documents:
            filings.setdefault(doc_id, row["doc_date"])
    result = []
    for doc_id, date_text in filings.items():
        document = documents[doc_id]
        if document["source_type"] == _MESSAGE_TYPE:
            continue
        when = _checked_date(db_path, documents, doc_id, date_text)
        result.append({"date": when["value"], "title": document["title"], "doc_id": doc_id,
                       "sha256": document["sha256"], "date_source": when})
    return sorted(result, key=lambda row: (_date_order(row["date_source"]), row["doc_id"]))


def _recorded_deadlines(facts):
    deadlines = {}
    for item in facts:
        field = item["fact"]
        for match in _DEADLINE.finditer(field["quote"] or ""):
            day = _iso_day(match[1])
            if day is not None:
                doc_id = field["doc_id"]
                deadlines[doc_id, day] = _field("VERIFIED", doc_id, match[1], match[0])
    return sorted(deadlines.values(), key=_date_order)


def _court_and_file(matter, fields):
    court, file_number = _field("NOT RECORDED"), _field("NOT RECORDED")
    pattern = re.compile(r"\b" + re.escape(matter["court_level"]) + r"\b", re.I)
    for item in fields:
        field = item["fact"]
        if field["status"] != "VERIFIED":
            continue
        if court["status"] != "VERIFIED":
            match = pattern.search(field["quote"])
            if match:
                court = _field("VERIFIED", field["doc_id"], match[0], match[0])
        if file_number["status"] != "VERIFIED" and item["exact_fields"].get("file_numbers"):
            file_number = item["exact_fields"]["file_numbers"][0]
    return {"court": court, "file_number": file_number}


def case_summary(db_path, case_id):
    """Return the eight ordered case sections. Exact values carry locked-source evidence."""
    try:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            matter = core._require_matter(conn, case_id)
            case_id = matter["matter_id"]
            spine._ensure_spine_tables(conn)
            try:
                spine_packet = spine.build_summary_packet(db_path, case_id)
            except ValueError as error:
                if not str(error).startswith("O7_NO_THREADS:"):
                    raise
                spine_packet = {"thread_ids": [], "gap_ids": []}
            timeline = spine._rows_of_case(conn, case_id)
            gaps = [gap for gap in spine._stored_gaps(conn, case_id) if gap["gap_id"] in spine_packet["gap_ids"]]
            docket = core._docket_timeline(conn, case_id)
            messages = _message_rows(conn, case_id)
            memory = mcp._op1_memory_snapshot(conn, case_id)
            documents = {doc_id: {"title": title, "sha256": digest, "source_type": kind, "raw_text": raw_text}
                         for doc_id, title, digest, kind, raw_text in conn.execute(
                             "SELECT doc_id, title, sha256, source_type, raw_text FROM source_documents WHERE case_id = ?", (case_id,))}
        facts = _facts_for_summary(db_path, documents, timeline, memory)
        authority = _court_and_file(matter, facts)
        parties = {matter["filing_role"].casefold()}
        for row in timeline:
            parties.update(role.casefold() for role in row["parties"] if isinstance(role, str))
        for item in facts:
            if item["fact"]["status"] == "VERIFIED":
                parties.update(re.findall(r"\b[a-z]+\b", item["fact"]["quote"].casefold()))
        questions = [_checked_field(db_path, documents, row["message_id"], row["text"])
                     for row in messages if row["classification"] == "QUESTION"]
        missing = [{"gap_id": gap["gap_id"], "missing": gap["missing"], "source": _field("NOT RECORDED")}
                   for gap in gaps]
        missing.extend({"missing": name, "source": field} for name, field in authority.items() if field["status"] != "VERIFIED")
        sections = {
            "Court and file": authority,
            "Parties": sorted(parties & _ROLES),
            "Orders made": [item for item in facts if item.get("doc_type") == "order"],
            "Next deadlines": _recorded_deadlines(facts),
            "Documents filed": _filed_index(db_path, documents, timeline, docket),
            "Facts in time order": facts,
            "Open questions": questions,
            "Missing information": missing,
        }
    except ValueError as error:
        return _refused(str(error))
    return _result("OK", case_id=case_id, sections=sections, thread_ids=spine_packet["thread_ids"])


def _private_rule_version(conn, rule_id):
    if not mcp._table_exists(conn, "rule_versions"):
        return False
    source_is_private = "d.source_type IN (?, 'CASE_FILE', 'OWN_CASE', 'AI_REPLY')"
    if mcp._table_exists(conn, "document_cards"):
        source_is_private += " OR EXISTS (SELECT 1 FROM document_cards c WHERE c.doc_id = d.doc_id AND c.private_flag != 0)"
    return conn.execute("SELECT 1 FROM rule_versions r JOIN source_documents d ON d.doc_id = r.doc_id "
                        f"WHERE r.rule_id = ? AND ({source_is_private}) LIMIT 1", (rule_id, _MESSAGE_TYPE)).fetchone() is not None


def _dated_rules(db_path, rule_ids, need_date):
    if not isinstance(rule_ids, (list, tuple)) or not all(
            isinstance(rule_id, str) and rule_id.strip() and len(rule_id.splitlines()) == 1
            and not oracle._has_marker(rule_id) for rule_id in rule_ids):
        raise ValueError("Give rule IDs as a list of one-line IDs.")
    if need_date is not None:
        sources._parse_date(need_date, "need_date")
    units, receipts, missing = [], [], []
    with closing(core.open_uclrcde_db(db_path)) as conn:
        for rule_id in dict.fromkeys(rule_id.strip() for rule_id in rule_ids):
            if _private_rule_version(conn, rule_id):
                missing.append({"rule_id": rule_id, "reason": "A version of this rule points to private case material."})
                continue
            try:
                result = oracle.law_units_for_date(db_path, [{"rule_id": rule_id, "tier": 1, "weight": 95}], need_date, None)
            except ValueError as error:
                if not str(error).startswith(("O2_UNKNOWN_RULE:", "O2_DATE_MISSING:")):
                    raise
                missing.append({"rule_id": rule_id, "reason": str(error)})
                continue
            units.extend(result["units"])
            receipts.extend(result["receipts"])
            missing.extend(result["not_in_packet"])
    return units, receipts, missing


def _packet_layout(built, question, summary, memory, facts, authority, missing):
    query_line = f'{oracle._QUERY_PREFIX}{question}"'
    prologue, blocks_text = built["packet_text"].split(query_line + "\n", 1)
    blocks_text = blocks_text.removesuffix("\n" + oracle._ANCHOR_REMINDER)
    blocks = re.split(r"\n(?=\[UNIT\]\n)", blocks_text)
    law_count = len(authority)
    restated = [receipt["rule_id"] + " — " + " ".join(unit["verbatim_text"].split())
                for receipt, unit in zip(authority, built["units"][:law_count])]
    source_ids = list(dict.fromkeys(
        [entry["doc_id"] for entry in authority] + [item["fact"]["doc_id"] for item in facts]
        + [item["doc_id"] for item in summary["sections"]["Documents filed"]]
        + [item["doc_id"] for item in summary["sections"]["Open questions"] if item["status"] == "VERIFIED"]
    ))
    rule_text = prologue + f"{oracle._ANCHOR_REMINDER}\n{core.LEGAL_INFORMATION_NOTICE}\n" + "\n".join(blocks[:law_count])
    summary_text = json.dumps({key: summary[key] for key in ("case_id", "sections", "thread_ids")}, ensure_ascii=False, indent=2)
    parts = (
        ("Rules", rule_text),
        ("Case summary", summary_text),
        ("Case memory", json.dumps(memory, ensure_ascii=False, indent=2)),
        ("Facts in time order", "\n".join(blocks[law_count:]) or "NOT RECORDED"),
        ("Sources", json.dumps({"doc_ids": source_ids, "law_versions": authority, "rules_missing": missing}, ensure_ascii=False, indent=2)),
        ("Rules restated", "\n".join(restated)),
        ("Question", query_line),
    )
    text, sections = "", []
    for heading, body in parts:
        if text:
            text += "\n\n"
        start = len(text)
        text += f"## {heading}\n{body}"
        sections.append({"heading": heading, "start": start, "end": len(text)})
    return text, sections


def build_case_packet(db_path, case_id, question, rule_ids, need_date=None):
    """Build a deterministic Oracle packet with checked case memory before the final question."""
    if not isinstance(question, str) or not question.strip():
        return _refused("Give a non-empty question.")
    try:
        checked = privacy.find_personal_information(question, privacy.load_privacy_settings("{}"))
        if not checked["clean"]:
            return _refused("Remove the personal information from the question before building the packet.")
        with _MESSAGE_LOCK:
            ready = ready_to_answer(db_path, case_id)
            if not ready["ready"]:
                return _refused(ready["reason"])
            law, receipts, missing = _dated_rules(db_path, rule_ids, need_date)
            if not law:
                return _result("CAN'T ANSWER", reason="No registered rule could be picked for the supplied date.",
                               rules_missing=missing)
            summary, memory = case_summary(db_path, case_id), case_memory_for_turn(db_path, case_id)
            for result in (summary, memory):
                if result["status"] != "OK":
                    return result
            facts = [item for item in summary["sections"]["Facts in time order"] if item["fact"]["status"] == "VERIFIED"]
            units = [oracle.make_unit("FACT", 3, 30, item["fact"]["doc_id"], item["fact"]["quote"]) for item in facts]
            built = oracle.build_unit_packet(law + units, question)
            text, sections = _packet_layout(built, question, summary, memory["items"], facts, receipts, missing)
            ready = ready_to_answer(db_path, case_id)
            if not ready["ready"]:
                return _refused(ready["reason"])
    except ValueError as error:
        return _refused(str(error))
    return {**built, "case_id": summary["case_id"], "packet_text": text, "sections": sections,
            "packet_sha256": core._sha256_text(text)}


def check_oracle_reply(db_path, packet, reply_text):
    """Check the answer to an OP-1 packet through the existing Oracle verifier."""
    if not isinstance(packet, dict) or packet.get("status") != "READY" or "case_id" not in packet:
        return _refused("Build a case packet before checking a reply.")
    try:
        section = packet["sections"][1]
        summary = packet["packet_text"][section["start"]:section["end"]]
        heading, _, encoded = summary.partition("\n")
        if heading != "## Case summary" or json.loads(encoded)["case_id"] != packet["case_id"]:
            return _refused("The case identity must match the case summary in the packet.")
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return _refused("The packet must contain its case summary and section offsets.")
    with _MESSAGE_LOCK:
        ready = ready_to_answer(db_path, packet["case_id"])
        if not ready["ready"]:
            return _refused(ready["reason"])
        try:
            return oracle.check_oracle_reply(db_path, packet, reply_text)
        except ValueError as error:
            return _refused(str(error))


_PROFILE_SCHEMA = """
CREATE TABLE IF NOT EXISTS op1_profile_values (
    version INTEGER PRIMARY KEY,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL
)
"""
_PROFILE_CHOICES = {
    "reading_level": {"plain", "plain language", "plain english", "simple", "easy", "basic", "intermediate", "advanced", "detailed"},
    "text_size": {"small", "medium", "normal", "large", "extra large"},
    "device": {"phone", "mobile", "android", "android phone", "iphone", "ipad", "tablet", "computer", "desktop", "laptop",
               "windows", "mac", "linux", "chromebook", "termux"},
    "answer_format": {"bullets", "bullet points", "paragraph", "paragraphs", "checklist", "table", "text",
                      "plain text", "markdown", "step by step", "short", "brief", "detailed"},
}
_PROFILE_KEYS = ("language", "reading_level", "text_size", "device", "answer_format")
_PROFILE_LABELS = {
    "reading_level": re.compile(r"grade (?:[1-9]|1[0-2])"),
    "text_size": re.compile(r"(?:[8-9]|[1-6][0-9]|7[0-2])\s*px"),
}


def _profile_preference(key, value):
    if key == "text_size" and type(value) is int:
        return 8 <= value <= 72
    if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1 or len(value) > 80:
        return False
    if not privacy.find_personal_information(value, privacy.load_privacy_settings("{}"))["clean"]:
        return False
    folded = value.strip().casefold()
    if key == "language":
        tag = folded.replace("-", "_")
        return (tag.isalpha() and tag in locale.locale_alias) or bool(
            re.fullmatch(r"[a-z]{2,3}(?:_[a-z]{2})?", tag) and tag.split("_")[0] in locale.locale_alias)
    folded = folded.replace("-", " ").replace("_", " ")
    return folded in _PROFILE_CHOICES[key] or bool(key in _PROFILE_LABELS and _PROFILE_LABELS[key].fullmatch(folded))


def set_profile_value(db_path, key, value):
    """Record a profile preference using the five non-case fields."""
    if key not in _PROFILE_KEYS or not _profile_preference(key, value):
        return _refused("Choose a supported profile preference without personal information or case facts.")
    encoded = json.dumps(value, ensure_ascii=False)
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        conn.execute(_PROFILE_SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT value_json FROM op1_profile_values WHERE key = ? ORDER BY version DESC LIMIT 1",
                               (key,)).fetchone()
        if current != (encoded,):
            conn.execute("INSERT INTO op1_profile_values (key, value_json) VALUES (?, ?)", (key, encoded))
    return profile(db_path)


def profile(db_path):
    """Read the latest saved value of each profile preference."""
    with closing(core.open_uclrcde_db(db_path)) as conn:
        if not mcp._table_exists(conn, "op1_profile_values"):
            return _result("OK", values={})
        rows = conn.execute("SELECT p.key, p.value_json FROM op1_profile_values p WHERE p.version = "
                            "(SELECT MAX(version) FROM op1_profile_values WHERE key = p.key) ORDER BY p.key")
        values = {key: json.loads(value) for key, value in rows if key in _PROFILE_KEYS}
    return _result("OK", values=values)


# ---------------------------------------------------------------- B25 job 1: a typed message proves only that it was typed
# Existing bytes above are unchanged; this later definition replaces the earlier one when the module loads.
# A typed claim such as "the other side never fixed the fence" came out as VERIFIED, on the Prepare screen and in
# the packet for the chatbot, because its words matched the message they came from.

from contextvars import ContextVar  # noqa: E402

STATED_BY_PERSON = "STATED BY YOU"
_B25_PREV_CASE_SUMMARY = case_summary
_B25_PREV_BUILD_CASE_PACKET = build_case_packet
_BUILDING_UNITS = ContextVar("uclrcde_b25_building_units", default=False)


def _label_typed_words(value, typed_ids):
    """Give every field whose only source is a typed message the STATED BY YOU label. Nothing else changes."""
    if isinstance(value, list):
        return [_label_typed_words(item, typed_ids) for item in value]
    if not isinstance(value, dict):
        return value
    changed = {key: _label_typed_words(item, typed_ids) for key, item in value.items()}
    if changed.get("status") == "VERIFIED" and changed.get("doc_id") in typed_ids:
        changed["status"] = STATED_BY_PERSON
    return changed


def case_summary(db_path, case_id):
    """The eight ordered case sections. VERIFIED now means a locked document shows it; typed words say STATED BY YOU."""
    result = _B25_PREV_CASE_SUMMARY(db_path, case_id)
    if result.get("status") != "OK" or _BUILDING_UNITS.get():
        return result
    with closing(core.open_uclrcde_db(db_path)) as conn:
        typed_ids = {row[0] for row in conn.execute(
            "SELECT doc_id FROM source_documents WHERE source_type = ?", (_MESSAGE_TYPE,))}
    return {**result, "sections": _label_typed_words(result["sections"], typed_ids)}


def build_case_packet(db_path, case_id, question, rule_ids, need_date=None):
    """The unit packet as before: it picks its fact units by the earlier label, and each unit names its own source."""
    token = _BUILDING_UNITS.set(True)
    try:
        return _B25_PREV_BUILD_CASE_PACKET(db_path, case_id, question, rule_ids, need_date)
    finally:
        _BUILDING_UNITS.reset(token)
