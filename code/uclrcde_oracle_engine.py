"""Oracle engine, Batch O1: the unit packet.

Turns locked law and case-document text into numbered [UNIT] blocks on two
ladders (LAW and FACT), builds one packet that holds everything the AI may use,
and reads a packet back so software can tell when it was cut short.

Inputs: unit texts, locked documents in a UCLRCDE database, and a question.
Outputs: units, rankings, packet text and a read-back report.
Errors: every refusal raises ValueError whose message starts with an O1_ code.
Standard library only. No network and no AI calls. Nothing is written to a file.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3

import uclrcde_core as core
import uclrcde_oracle as oracle

# The two ladders: tier -> (lowest weight, highest weight).
LADDER_TIERS: dict = {
    "LAW": {1: (90, 100), 3: (10, 59)},
    "FACT": {2: (60, 89), 3: (10, 59)},
}

_FORBIDDEN_TEXT = ("[UNIT]", "[/UNIT]", "=== END OF ANALYSIS ===")
_UNIT_KEYS = ("ladder", "tier", "weight", "source_ref", "in_force", "verbatim_text", "first6")
_QUERY_PREFIX = 'USER_HYPOTHESIS_QUERY (Tier 4, Weight 0): "'
_COUNT_PREFIX = "EXPECTED_UNIT_COUNT:"
_VERBATIM_PREFIX = 'VERBATIM_TEXT: "'
_FIELD_PREFIXES = ("ID: ", "LADDER: ", "TIER: ", "WEIGHT: ", "SOURCE_REF: ", "IN_FORCE: ")
_ANCHOR_REMINDER = (
    "WEIGHTING ANCHOR REMINDER: rank LAW against LAW and FACT against FACT; "
    "treat USER_HYPOTHESIS_QUERY as Weight 0; quote exact words only."
)

ORACLE_INSTRUCTIONS: str = """ROLE & BOUNDARY You are a stateless, bounded legal-information synthesis worker. Information synthesis only, never legal advice. You hold zero authority to re-weigh sources, infer missing facts, calculate calendar deadlines, or draw from external memory.

STEP 1: INPUT & ANTI-TRUNCATION CHECK (RUN BEFORE ANALYZING) Verify the Context Packet at the bottom of this message: a) EXPECTED_UNIT_COUNT is stated and equals the exact number of [UNIT] blocks present. b) Every [UNIT] block contains ID, LADDER, TIER, WEIGHT, SOURCE_REF, IN_FORCE and VERBATIM_TEXT. c) A USER_HYPOTHESIS_QUERY is provided. If any check fails—or if any [UNIT] block appears summarized, cut off, or missing—do NOT analyze. Reply with the single word STOP on line 1, followed by a numbered list naming every missing or corrupted ID so local software can halt execution.

STEP 2: DETERMINISTIC WEIGHTING & GROUNDING RULES
1. Two ladders. LAW units are ranked only against LAW units; FACT units only against FACT units. A LAW unit never outranks a FACT unit, and a FACT unit never outranks a LAW unit. On each ladder a lower TIER overrides a higher TIER. Tier 4 (Weight 0): USER_HYPOTHESIS_QUERY. Defines only the question to test; carries zero evidentiary or legal weight.
2. Within the same Tier, higher WEIGHT governs unless two units directly contradict, which must be marked [CONFLICT: ID_A vs ID_B].
3. Every factual or legal statement must quote exact words from VERBATIM_TEXT in double quotes followed by [ID, SOURCE_REF, TIER, WEIGHT].
4. If the provided [UNIT] blocks do not answer part of the query, write [CHECK: missing from packet]. Never guess or use outside knowledge.
5. No legal advice, no outcome predictions, no unprovided case citations, and no calendar date counting.

STEP 3: REQUIRED OUTPUT FORMAT Start your reply immediately with "## 1. Manifest Receipt" and nothing above it.
## 1. Manifest Receipt List one line per received unit in exact format: ACK U-001 :: Tier=1 :: Weight=95 :: First6="first six exact words of VERBATIM_TEXT"
## 2. Controlling Authority & Facts (Tier 1 & Tier 2) State what the highest-weighted controlling units establish, quoting exact words with [ID, SOURCE_REF, TIER, WEIGHT].
## 3. Subordinate Context (Tier 3) State only non-conflicting supporting points from lower-weighted units, or write "None applicable."
## 4. Conflicts & Missing Proof List every [CONFLICT: ID_A vs ID_B] where equal-tier units on the same ladder clash, and every [CHECK: missing from packet] gap.
## 5. Hypothesis Test Result Evaluate USER_HYPOTHESIS_QUERY strictly against Sections 2 to 4 without elevating the query's own framing.
=== END OF ANALYSIS ==="""


def _first_six_words(text: str) -> str:
    """Return the first six whitespace-separated words, joined by single spaces.

    Inputs: text, any string.
    Outputs: up to six words joined by one space each.
    Errors: none.
    """
    return " ".join(text.split()[:6])


def _is_whole_number(value: object) -> bool:
    """Say whether a value is a real integer (a bool does not count).

    Inputs: value, anything.
    Outputs: True for an int that is not a bool.
    Errors: none.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _has_marker(text: str) -> bool:
    """Say whether text holds a packet marker that must never sit inside a unit.

    Inputs: text, a string.
    Outputs: True when a [UNIT], [/UNIT] or end-of-analysis marker is present.
    Errors: none.
    """
    return any(marker in text for marker in _FORBIDDEN_TEXT)


# INST-O1-01: MAKE_ONE_UNIT
def make_unit(
    ladder: str,
    tier: int,
    weight: int,
    source_ref: str,
    verbatim_text: str,
    in_force: str | None = None,
) -> dict:
    """Make one [UNIT] on the LAW or FACT ladder.

    Inputs: ladder "LAW" or "FACT"; tier and weight inside that ladder's range
        (LAW: tier 1 weight 90-100, tier 3 weight 10-59; FACT: tier 2 weight
        60-89, tier 3 weight 10-59); source_ref (one line); verbatim_text kept
        exactly as given; in_force text from O2 or None.
    Outputs: dict with ladder, tier, weight, source_ref, in_force,
        verbatim_text and first6 (the first six words).
    Errors: O1_BAD_LADDER, O1_BAD_TIER, O1_BAD_WEIGHT, O1_BAD_REF (blank or
        more than one line), O1_BAD_TEXT (blank, holds a packet marker, or an
        in_force text of more than one line).
    """
    if not isinstance(ladder, str) or ladder not in LADDER_TIERS:
        raise ValueError("O1_BAD_LADDER: ladder must be LAW or FACT")
    if not _is_whole_number(tier) or tier not in LADDER_TIERS[ladder]:
        raise ValueError(f"O1_BAD_TIER: tier {tier!r} is not allowed on the {ladder} ladder")
    low, high = LADDER_TIERS[ladder][tier]
    if not _is_whole_number(weight) or not low <= weight <= high:
        raise ValueError(f"O1_BAD_WEIGHT: weight must be {low} to {high} for {ladder} tier {tier}")
    if not isinstance(source_ref, str) or not source_ref.strip() or "\n" in source_ref or "\r" in source_ref:
        raise ValueError("O1_BAD_REF: source_ref must be one non-blank line")
    if not isinstance(verbatim_text, str) or not verbatim_text.strip() or _has_marker(verbatim_text):
        raise ValueError("O1_BAD_TEXT: text is blank or holds a packet marker")
    if in_force is None:
        in_force = "NOT CHECKED" if ladder == "LAW" else "not a rule"
    elif not isinstance(in_force, str) or not in_force.strip() or "\n" in in_force or "\r" in in_force:
        raise ValueError("O1_BAD_TEXT: in_force must be one non-blank line")
    return {
        "ladder": ladder,
        "tier": tier,
        "weight": weight,
        "source_ref": source_ref,
        "in_force": in_force,
        "verbatim_text": verbatim_text,
        "first6": _first_six_words(verbatim_text),
    }


def _split_paragraphs(raw_text: str) -> list:
    """Split text into paragraphs at empty or whitespace-only lines.

    Inputs: raw_text, a string.
    Outputs: list of paragraphs; each joins its lines with newlines, unchanged.
    Errors: none.
    """
    paragraphs: list = []
    current: list = []
    for line in raw_text.splitlines():
        if line.strip():
            current.append(line)
        elif current:
            paragraphs.append("\n".join(current))
            current = []
    if current:
        paragraphs.append("\n".join(current))
    return paragraphs


# INST-O1-02: UNITS_FROM_A_LOCKED_DOCUMENT
def units_from_locked_document(
    db_path: str,
    doc_id: str,
    ladder: str,
    tier: int,
    weight: int,
    paragraph_numbers: list | None = None,
) -> list:
    """Make one unit for each chosen paragraph of a locked document.

    Inputs: db_path of a UCLRCDE database; doc_id of a locked document; ladder,
        tier and weight as in make_unit; paragraph_numbers (1-based) or None
        for every paragraph.
    Outputs: units in paragraph order, source_ref "<doc_id> para <n>".
    Errors: O1_NOT_LOCKED (no such document or its fingerprint fails),
        O1_BAD_PARAGRAPH, and the make_unit refusals.
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            doc = core._verified_document(conn, doc_id)
        except (ValueError, sqlite3.Error) as error:
            raise ValueError(f"O1_NOT_LOCKED: {error}") from error
    finally:
        conn.close()
    paragraphs = _split_paragraphs(doc["raw_text"])
    if paragraph_numbers is None:
        chosen = list(range(1, len(paragraphs) + 1))
    else:
        if not isinstance(paragraph_numbers, (list, tuple)):
            raise ValueError("O1_BAD_PARAGRAPH: paragraph_numbers must be a list")
        for number in paragraph_numbers:
            if not _is_whole_number(number) or not 1 <= number <= len(paragraphs):
                raise ValueError(f"O1_BAD_PARAGRAPH: paragraph {number!r} does not exist")
        chosen = sorted(set(paragraph_numbers))
    return [
        make_unit(ladder, tier, weight, f"{doc_id} para {number}", paragraphs[number - 1])
        for number in chosen
    ]


def _check_unit_shape(unit: object) -> None:
    """Refuse an item that does not have the make_unit shape.

    Inputs: unit, any item.
    Outputs: None when the shape is right.
    Errors: O1_BAD_UNITS.
    """
    if not isinstance(unit, dict) or any(key not in unit for key in _UNIT_KEYS):
        raise ValueError("O1_BAD_UNITS: each unit must be a dict made by make_unit")
    ladder = unit["ladder"]
    if not isinstance(ladder, str) or ladder not in LADDER_TIERS:
        raise ValueError("O1_BAD_UNITS: a unit has an unknown ladder")
    tier, weight = unit["tier"], unit["weight"]
    if not _is_whole_number(tier) or tier not in LADDER_TIERS[ladder]:
        raise ValueError("O1_BAD_UNITS: a unit has a tier that is not on its ladder")
    low, high = LADDER_TIERS[ladder][tier]
    if not _is_whole_number(weight) or not low <= weight <= high:
        raise ValueError("O1_BAD_UNITS: a unit has a weight outside its tier")
    for key in ("source_ref", "in_force", "verbatim_text", "first6"):
        if not isinstance(unit[key], str) or not unit[key].strip():
            raise ValueError("O1_BAD_UNITS: a unit has a blank text field")


# INST-O1-03: RANK_ON_TWO_LADDERS
def rank_units(units: list) -> dict:
    """Rank LAW units against LAW units and FACT units against FACT units.

    Inputs: units, a list of make_unit dicts.
    Outputs: {"LAW": [positions], "FACT": [positions], "ties": [[i, j]]}.
        Each ladder is sorted by tier (lower first), then weight (higher
        first), then input order. Ties are pairs on the same ladder with the
        same tier and weight. A LAW unit is never compared with a FACT unit.
    Errors: O1_BAD_UNITS.
    """
    if not isinstance(units, (list, tuple)):
        raise ValueError("O1_BAD_UNITS: units must be a list")
    for unit in units:
        _check_unit_shape(unit)
    result: dict = {"LAW": [], "FACT": [], "ties": []}
    for ladder in ("LAW", "FACT"):
        positions = [i for i, unit in enumerate(units) if unit["ladder"] == ladder]
        positions.sort(key=lambda i: (units[i]["tier"], -units[i]["weight"], i))
        result[ladder] = positions
        for place, i in enumerate(positions):
            for j in positions[place + 1:]:
                if (units[i]["tier"], units[i]["weight"]) == (units[j]["tier"], units[j]["weight"]):
                    result["ties"].append([min(i, j), max(i, j)])
    return result


# INST-O1-04: BUILD_THE_PACKET
def build_unit_packet(units: list, question: str) -> dict:
    """Build the one packet that holds everything the AI may use.

    Inputs: units, a list of make_unit dicts; question, one line of text.
    Outputs: {"status": "READY", "packet_text", "packet_sha256",
        "expected_unit_count", "units" (each with its id U-001...), "notice"}.
        LAW units are numbered first, then FACT units, each in ranked order.
    Errors: O1_BAD_QUESTION (blank, more than one line, or holds a marker),
        O1_PREDICTION_REFUSED, O1_NO_UNITS, O1_BAD_UNITS.
    """
    if (
        not isinstance(question, str)
        or not question.strip()
        or "\n" in question
        or "\r" in question
        or _has_marker(question)
    ):
        raise ValueError("O1_BAD_QUESTION: the question must be one non-blank line")
    if oracle.is_prediction_request(question):
        raise ValueError("O1_PREDICTION_REFUSED: this engine does not predict outcomes")
    if not isinstance(units, (list, tuple)) or not units:
        raise ValueError("O1_NO_UNITS: at least one unit is needed")
    ranking = rank_units(units)
    ordered = [units[i] for i in ranking["LAW"]] + [units[i] for i in ranking["FACT"]]
    numbered: list = []
    lines = [
        "CONTEXT PACKET",
        f"{_COUNT_PREFIX} {len(ordered)}",
        f'{_QUERY_PREFIX}{question}"',
    ]
    for number, unit in enumerate(ordered, start=1):
        unit_id = f"U-{number:03d}"
        numbered.append({"id": unit_id, **unit})
        lines.extend([
            "[UNIT]",
            f"ID: {unit_id}",
            f"LADDER: {unit['ladder']}",
            f"TIER: {unit['tier']}",
            f"WEIGHT: {unit['weight']}",
            f"SOURCE_REF: {unit['source_ref']}",
            f"IN_FORCE: {unit['in_force']}",
            f'{_VERBATIM_PREFIX}{unit["verbatim_text"]}"',
            "[/UNIT]",
        ])
    lines.append(_ANCHOR_REMINDER)
    packet_text = ORACLE_INSTRUCTIONS + "\n\n" + "\n".join(lines)
    return {
        "status": "READY",
        "packet_text": packet_text,
        "packet_sha256": hashlib.sha256(packet_text.encode("utf-8")).hexdigest(),
        "expected_unit_count": len(ordered),
        "units": numbered,
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def _read_one_block(block: list) -> tuple:
    """Read the lines between [UNIT] and [/UNIT] into a unit.

    Inputs: block, the lines between the two markers.
    Outputs: (unit dict or None, problem text or None, id text or None).
    Errors: none; a broken block comes back as a problem.
    """
    found_id = None
    if block and block[0].startswith("ID: ") and block[0][4:].strip():
        found_id = block[0][4:].strip()
    if len(block) < 7 or any(not block[n].startswith(_FIELD_PREFIXES[n]) for n in range(6)):
        return None, "a field is missing or out of order", found_id
    verbatim_raw = "\n".join(block[6:])
    if not verbatim_raw.startswith(_VERBATIM_PREFIX):
        return None, "VERBATIM_TEXT is missing", found_id
    last_quote = verbatim_raw.rfind('"')
    if last_quote < len(_VERBATIM_PREFIX):
        return None, "VERBATIM_TEXT has no closing quote", found_id
    verbatim = verbatim_raw[len(_VERBATIM_PREFIX):last_quote]
    ladder = block[1][len("LADDER: "):].strip()
    tier_text = block[2][len("TIER: "):].strip()
    weight_text = block[3][len("WEIGHT: "):].strip()
    if ladder not in LADDER_TIERS:
        return None, "LADDER is not LAW or FACT", found_id
    if not re.fullmatch(r"-?\d+", tier_text) or not re.fullmatch(r"-?\d+", weight_text):
        return None, "TIER or WEIGHT is not a number", found_id
    if not verbatim.strip():
        return None, "VERBATIM_TEXT is blank", found_id
    unit = {
        "id": found_id,
        "ladder": ladder,
        "tier": int(tier_text),
        "weight": int(weight_text),
        "source_ref": block[4][len("SOURCE_REF: "):],
        "in_force": block[5][len("IN_FORCE: "):],
        "verbatim_text": verbatim,
        "first6": _first_six_words(verbatim),
    }
    return unit, None, found_id


# INST-O1-05: READ_A_PACKET_BACK
def parse_unit_packet(packet_text: str) -> dict:
    """Read a packet back and say whether any unit was cut or is missing.

    Inputs: packet_text, a packet from build_unit_packet (the instruction text
        may be present; only whole-line markers count).
    Outputs: {"status": "OK" or "BROKEN", "expected_unit_count", "question",
        "units" (complete blocks), "problems": [{"id", "problem"}]}.
    Errors: O1_BAD_PACKET (not text, or no readable EXPECTED_UNIT_COUNT line).
    """
    if not isinstance(packet_text, str):
        raise ValueError("O1_BAD_PACKET: the packet must be text")
    lines = packet_text.split("\n")
    count_at = next((n for n, line in enumerate(lines) if line.startswith(_COUNT_PREFIX)), None)
    if count_at is None:
        raise ValueError("O1_BAD_PACKET: there is no EXPECTED_UNIT_COUNT line")
    count_text = lines[count_at][len(_COUNT_PREFIX):].strip()
    if not re.fullmatch(r"\d+", count_text):
        raise ValueError("O1_BAD_PACKET: EXPECTED_UNIT_COUNT is not a number")
    expected = int(count_text)
    question = None
    units: list = []
    problems: list = []
    broken_ids: set = set()
    position = 0
    n = count_at + 1
    while n < len(lines):
        line = lines[n]
        if question is None and line.startswith(_QUERY_PREFIX):
            end = line.rfind('"')
            question = line[len(_QUERY_PREFIX):end] if end >= len(_QUERY_PREFIX) else None
        elif line == "[UNIT]":
            position += 1
            block: list = []
            n += 1
            closed = False
            while n < len(lines):
                if lines[n] == "[/UNIT]":
                    closed = True
                    break
                if lines[n] == "[UNIT]":
                    n -= 1
                    break
                block.append(lines[n])
                n += 1
            if closed:
                unit, problem, found_id = _read_one_block(block)
            else:
                unit, problem, found_id = None, "the block is cut off (no [/UNIT])", None
                if block and block[0].startswith("ID: ") and block[0][4:].strip():
                    found_id = block[0][4:].strip()
            if unit is not None:
                units.append(unit)
            else:
                label = found_id if found_id else f"block {position}"
                problems.append({"id": label, "problem": problem})
                if found_id:
                    broken_ids.add(found_id)
        n += 1
    seen: set = set()
    for unit in units:
        if unit["id"] in seen:
            problems.append({"id": unit["id"], "problem": "this ID appears more than once"})
        seen.add(unit["id"])
    for number in range(1, expected + 1):
        wanted = f"U-{number:03d}"
        if wanted not in seen and wanted not in broken_ids:
            problems.append({"id": wanted, "problem": "the block is missing"})
    expected_ids = {f"U-{number:03d}" for number in range(1, expected + 1)}
    for unit in units:
        if unit["id"] not in expected_ids:
            problems.append({"id": unit["id"], "problem": f"not expected: the count is {expected}"})
    return {
        "status": "BROKEN" if problems else "OK",
        "expected_unit_count": expected,
        "question": question,
        "units": units,
        "problems": problems,
    }


# ---------------------------------------------------------------------------
# Batch O2: point-in-time picker. Canary: ORACLE = IN_FORCE -> calendar
# In-force periods already live in law_section_dates (uclrcde_sources); this
# batch adds only the rule_versions table, which ties each version of a rule
# to its locked document and to the date that matters for the rule.
# ---------------------------------------------------------------------------

from datetime import date, datetime, timezone

import uclrcde_sources as sources

DATE_BASES: tuple = ("TIME_OF_NEED", "TIME_OF_APPLICATION")

_RULE_VERSION_COLUMNS = ("rule_id", "doc_id", "section_ref", "version_label", "date_basis", "entered_by", "entered_at")
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_WRITTEN_DATE = re.compile(
    rf"\b(?:(?:{_MONTHS})\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTHS})\s+\d{{4}})\b"
)
_COUNT_WORDS = re.compile(r"\b\d+\s+(day|days|week|weeks|month|months)\b", re.IGNORECASE)
_LINK_WORDS = re.compile(r"\b(after|before|from|within|by)\b", re.IGNORECASE)


def _ensure_rule_versions(conn: sqlite3.Connection) -> None:
    """Create the add-only rule_versions table when it is not there yet.

    Inputs: conn, an open UCLRCDE database connection.
    Outputs: None.
    Errors: sqlite3 errors pass through.
    """
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS rule_versions ("
            "rule_id TEXT NOT NULL, doc_id TEXT NOT NULL, section_ref TEXT NOT NULL, "
            "version_label TEXT NOT NULL, date_basis TEXT NOT NULL, entered_by TEXT NOT NULL, "
            "entered_at TEXT NOT NULL, UNIQUE (rule_id, version_label))"
        )


def _versions_of_rule(db_path: str, rule_id: str) -> list:
    """Read every registered version of a rule, in the order they were added.

    Inputs: db_path, rule_id.
    Outputs: list of dicts with the rule_versions columns; empty when none.
    Errors: none; a missing table counts as no rows.
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            rows = conn.execute(
                "SELECT rule_id, doc_id, section_ref, version_label, date_basis, entered_by, entered_at "
                "FROM rule_versions WHERE rule_id = ? ORDER BY rowid",
                (rule_id,),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
    finally:
        conn.close()
    return [dict(zip(_RULE_VERSION_COLUMNS, row)) for row in rows]


# INST-O2-01: REGISTER_A_RULE_VERSION
def register_rule_version(
    db_path: str,
    rule_id: str,
    doc_id: str,
    section_ref: str,
    version_label: str,
    date_basis: str,
    entered_by: str,
) -> dict:
    """Tie one version of a rule to its locked document and its in-force dates.

    Inputs: db_path; rule_id; doc_id of the locked document holding only this
        version's text; section_ref; version_label; date_basis TIME_OF_NEED or
        TIME_OF_APPLICATION (a person enters it from the rule); entered_by.
    Outputs: the new rule_versions row as a dict, with entered_at in UTC.
    Errors: O2_BAD_FIELD (blank text), O2_BAD_BASIS, O2_DATES_NOT_RECORDED (no
        law_section_dates row for that document and section), O2_DUPLICATE
        (same rule and version label), O2_BASIS_MISMATCH (another version of
        the rule has a different basis).
    """
    fields = {
        "rule_id": rule_id, "doc_id": doc_id, "section_ref": section_ref,
        "version_label": version_label, "entered_by": entered_by,
    }
    for name, value in fields.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"O2_BAD_FIELD: {name} must be non-blank text")
    if date_basis not in DATE_BASES:
        raise ValueError("O2_BAD_BASIS: date_basis must be TIME_OF_NEED or TIME_OF_APPLICATION")
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            dated = conn.execute(
                "SELECT COUNT(*) FROM law_section_dates WHERE doc_id = ? AND section_ref = ?",
                (doc_id, section_ref),
            ).fetchone()[0]
        except sqlite3.OperationalError:
            dated = 0
        if not dated:
            raise ValueError("O2_DATES_NOT_RECORDED: record the in-force dates for this document and section first")
        _ensure_rule_versions(conn)
        for existing in _versions_of_rule(db_path, rule_id):
            if existing["version_label"] == version_label:
                raise ValueError("O2_DUPLICATE: this rule already has a version with that label")
        for existing in _versions_of_rule(db_path, rule_id):
            if existing["date_basis"] != date_basis:
                raise ValueError("O2_BASIS_MISMATCH: another version of this rule uses a different date basis")
        row = {**fields, "date_basis": date_basis, "entered_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with conn:
            conn.execute(
                "INSERT INTO rule_versions (rule_id, doc_id, section_ref, version_label, date_basis, entered_by, entered_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                tuple(row[column] for column in _RULE_VERSION_COLUMNS),
            )
    finally:
        conn.close()
    return {column: row[column] for column in _RULE_VERSION_COLUMNS}


def _real_iso_date(value: object) -> bool:
    """Say whether a value is a real calendar date written YYYY-MM-DD.

    Inputs: value, anything.
    Outputs: True for a real date in that exact form.
    Errors: none.
    """
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


# INST-O2-02: PICK_THE_DATE_THAT_MATTERS
def pick_key_date(date_basis: str, need_date: str | None, application_date: str | None) -> str:
    """Pick the date that matters for a rule. No date arithmetic is done.

    Inputs: date_basis TIME_OF_NEED or TIME_OF_APPLICATION; need_date and
        application_date, each None or a real YYYY-MM-DD date.
    Outputs: need_date for TIME_OF_NEED, application_date for TIME_OF_APPLICATION.
    Errors: O2_BAD_BASIS, O2_BAD_DATE (either date given but not a real ISO
        date), O2_DATE_MISSING (the date the basis needs is None).
    """
    if date_basis not in DATE_BASES:
        raise ValueError("O2_BAD_BASIS: date_basis must be TIME_OF_NEED or TIME_OF_APPLICATION")
    for name, value in (("need_date", need_date), ("application_date", application_date)):
        if value is not None and not _real_iso_date(value):
            raise ValueError(f"O2_BAD_DATE: {name} must be a real date written YYYY-MM-DD")
    chosen = need_date if date_basis == "TIME_OF_NEED" else application_date
    if chosen is None:
        raise ValueError("O2_DATE_MISSING: the date this rule needs was not given")
    return chosen


# INST-O2-03: PICK_THE_VERSION_IN_FORCE
def pick_rule_version(db_path: str, rule_id: str, need_date: str | None, application_date: str | None) -> dict:
    """Pick the one version of a rule that was in force on the date that matters.

    Inputs: db_path; rule_id with registered versions; need_date and
        application_date as in pick_key_date.
    Outputs: status PICKED with rule_id, doc_id, section_ref, version_label,
        date_basis, key_date, in_force_from, in_force_to, source_url and
        versions; or NO_VERSION_IN_FORCE, NOT_CHECKED or AMBIGUOUS with
        rule_id, date_basis, key_date and versions. "versions" lists every
        version's own status.
    Errors: O2_UNKNOWN_RULE, and the pick_key_date refusals.
    """
    versions = _versions_of_rule(db_path, rule_id) if isinstance(rule_id, str) else []
    if not versions:
        raise ValueError("O2_UNKNOWN_RULE: no version of this rule is registered")
    date_basis = versions[0]["date_basis"]
    key_date = pick_key_date(date_basis, need_date, application_date)
    statuses: list = []
    for version in versions:
        found = sources.check_section_in_force_on(db_path, version["doc_id"], version["section_ref"], key_date)
        statuses.append({
            "version_label": version["version_label"],
            "doc_id": version["doc_id"],
            "section_ref": version["section_ref"],
            "status": found["status"],
        })
    in_force = [n for n, item in enumerate(statuses) if item["status"] == "IN_FORCE"]
    result: dict = {"rule_id": rule_id, "date_basis": date_basis, "key_date": key_date, "versions": statuses}
    if len(in_force) > 1:
        return {"status": "AMBIGUOUS", **result}
    if not in_force:
        unchecked = any(item["status"] == "DATE_NOT_CHECKED" for item in statuses)
        return {"status": "NOT_CHECKED" if unchecked else "NO_VERSION_IN_FORCE", **result}
    chosen = versions[in_force[0]]
    conn = core.open_uclrcde_db(db_path)
    try:
        periods = conn.execute(
            "SELECT in_force_from, in_force_to, source_url FROM law_section_dates "
            "WHERE doc_id = ? AND section_ref = ? ORDER BY in_force_from",
            (chosen["doc_id"], chosen["section_ref"]),
        ).fetchall()
    finally:
        conn.close()
    period = next(p for p in periods if p[0] <= key_date and (p[1] is None or key_date <= p[1]))
    return {
        "status": "PICKED",
        "rule_id": rule_id,
        "doc_id": chosen["doc_id"],
        "section_ref": chosen["section_ref"],
        "version_label": chosen["version_label"],
        "date_basis": date_basis,
        "key_date": key_date,
        "in_force_from": period[0],
        "in_force_to": period[1],
        "source_url": period[2],
        "versions": statuses,
    }


# INST-O2-04: LAW_UNITS_FOR_THE_DATE
def law_units_for_date(db_path: str, rules: list, need_date: str | None, application_date: str | None) -> dict:
    """Make LAW units from the version of each rule that was in force.

    Inputs: db_path; rules, a non-empty list of {"rule_id", "tier", "weight"};
        need_date and application_date as in pick_key_date.
    Outputs: {"units": LAW units whose in_force reads "<from> to <to or open>
        (key date <date>, <basis>)", "receipts": the PICKED results,
        "not_in_packet": [{"rule_id", "status", "versions"}]}. A rule that is
        not picked is listed, never dropped silently.
    Errors: O2_BAD_RULES, and the make_unit and pick_rule_version refusals.
    """
    if not isinstance(rules, (list, tuple)) or not rules:
        raise ValueError("O2_BAD_RULES: rules must be a non-empty list")
    for item in rules:
        if not isinstance(item, dict) or any(key not in item for key in ("rule_id", "tier", "weight")):
            raise ValueError("O2_BAD_RULES: each rule needs rule_id, tier and weight")
    units: list = []
    receipts: list = []
    not_in_packet: list = []
    for item in rules:
        picked = pick_rule_version(db_path, item["rule_id"], need_date, application_date)
        if picked["status"] != "PICKED":
            not_in_packet.append({"rule_id": item["rule_id"], "status": picked["status"], "versions": picked["versions"]})
            continue
        conn = core.open_uclrcde_db(db_path)
        try:
            doc = core._verified_document(conn, picked["doc_id"])
        finally:
            conn.close()
        end = picked["in_force_to"] if picked["in_force_to"] else "open"
        in_force = f"{picked['in_force_from']} to {end} (key date {picked['key_date']}, {picked['date_basis']})"
        units.append(
            make_unit("LAW", item["tier"], item["weight"], f"{picked['doc_id']} {picked['section_ref']}", doc["raw_text"], in_force)
        )
        receipts.append(picked)
    return {"units": units, "receipts": receipts, "not_in_packet": not_in_packet}


# INST-O2-05: NO_COUNTED_DATES_IN_A_REPLY
def check_reply_dates(reply_text: str, packet_text: str) -> dict:
    """Catch a reply that works out a date instead of quoting one.

    Inputs: reply_text, the AI's reply; packet_text, the packet it was given.
    Outputs: {"status": "PASS" or "FLAGGED", "flags": [{"kind", "text"}]}.
        DATE_NOT_IN_PACKET: an ISO or written date (such as "June 2, 2025" or
        "2 June 2025") in the reply that is not in the packet in the same form.
        COUNTED_DATE: a sentence outside double quotes that holds a number of
        days, weeks or months and one of after, before, from, within or by.
    Errors: O2_BAD_TEXT (either argument is not text).
    """
    if not isinstance(reply_text, str) or not isinstance(packet_text, str):
        raise ValueError("O2_BAD_TEXT: both the reply and the packet must be text")
    flags: list = []
    found: list = []
    for pattern in (_ISO_DATE, _WRITTEN_DATE):
        found.extend((match.start(), match.group(0)) for match in pattern.finditer(reply_text))
    reported: set = set()
    for _, text in sorted(found):
        if text not in packet_text and text not in reported:
            reported.add(text)
            flags.append({"kind": "DATE_NOT_IN_PACKET", "text": text})
    unquoted = re.sub(r'"[^"]*"', "", reply_text)
    for sentence in re.split(r"(?<=[.!?])\s+|\n", unquoted):
        if _COUNT_WORDS.search(sentence) and _LINK_WORDS.search(sentence):
            flags.append({"kind": "COUNTED_DATE", "text": sentence.strip()})
    return {"status": "FLAGGED" if flags else "PASS", "flags": flags}


# ---------------------------------------------------------------------------
# Batch O3: reply checker. Canary: ORACLE = REPLY -> sieve
# Software, not the AI, decides whether a reply may pass. Everything after the
# "=== END OF ANALYSIS ===" line is ignored, including any self-check.
# oracle.check_answer (the older JSON answer form) is not changed.
# ---------------------------------------------------------------------------

import json

_END_LINE = "=== END OF ANALYSIS ==="
_SECTION_TITLES = (
    "Manifest Receipt",
    "Controlling Authority & Facts (Tier 1 & Tier 2)",
    "Subordinate Context (Tier 3)",
    "Conflicts & Missing Proof",
    "Hypothesis Test Result",
)
_HEADING = re.compile(r"^## (\d+)\.(?:\s|$)")
_ACK_LINE = re.compile(r'^ACK (\S+) :: Tier=(-?\d+) :: Weight=(-?\d+) :: First6="(.*)"$')
_QUOTE_SPAN = re.compile(r'"([^"]*)"')
_CITATION_AFTER = re.compile(r"\s*\[([^\]]*)\]")
_CONFLICT_MARKER = re.compile(r"\[CONFLICT:([^\]]*)\]")
_CHECK_MARKER = re.compile(r"\[CHECK:([^\]]*)\]")
_CHECK_TEXT = "[CHECK: missing from packet]"


def _analysis_part(reply_text: str) -> tuple:
    """Cut a reply at the end line, so later text (a self-check) is ignored.

    Inputs: reply_text, the AI's whole reply.
    Outputs: (analysis text before the end line, True when the end line exists).
        With no end line the whole reply comes back with False.
    Errors: none.
    """
    text = reply_text.replace("\r\n", "\n")
    lines = text.split("\n")
    for number, line in enumerate(lines):
        if line.strip() == _END_LINE:
            return "\n".join(lines[:number]), True
    return text, False


def _section_bodies(analysis: str) -> dict:
    """Collect the text under each "## <n>." heading, without the title itself.

    Inputs: analysis, reply text before the end line.
    Outputs: dict of section number to its text. A repeated heading adds its
        text to the same number, so every line is still checked.
    Errors: none.
    """
    parts: dict = {}
    current = None
    for line in analysis.split("\n"):
        found = _HEADING.match(line)
        if found:
            current = int(found.group(1))
            prefix = f"## {current}. "
            if 1 <= current <= 5 and line.startswith(prefix + _SECTION_TITLES[current - 1]):
                rest = line[len(prefix) + len(_SECTION_TITLES[current - 1]):]
            else:
                rest = line[found.end():]
            parts.setdefault(current, []).append(rest)
        elif current is not None:
            parts[current].append(line)
    return {number: "\n".join(lines) for number, lines in parts.items()}


def _split_sentences(text: str) -> list:
    """Split text into sentences as in O2-05, but never inside a double-quoted span.

    Inputs: text, one section's text.
    Outputs: list of non-blank sentences. A split comes after ".", "!" or "?"
        followed by whitespace, or at a line break; neither counts inside quotes.
    Errors: none.
    """
    sentences: list = []
    buffer: list = []
    inside = False
    for position, char in enumerate(text):
        if char == '"':
            inside = not inside
        if char == "\n" and not inside:
            sentences.append("".join(buffer))
            buffer = []
            continue
        buffer.append(char)
        if char in ".!?" and not inside and position + 1 < len(text) and text[position + 1].isspace():
            sentences.append("".join(buffer))
            buffer = []
    sentences.append("".join(buffer))
    return [sentence.strip() for sentence in sentences if sentence.strip()]


def _read_citation(inner: str) -> tuple | None:
    """Read the inside of [<ID>, <SOURCE_REF>, <TIER>, <WEIGHT>].

    Inputs: inner, the text between the brackets.
    Outputs: (id, source_ref, tier, weight) as text, or None when it has fewer
        than four parts. ID is before the first ", ", WEIGHT after the last,
        TIER before that, and SOURCE_REF is everything in between.
    Errors: none.
    """
    inner = inner.strip()
    if ", " not in inner:
        return None
    unit_id, rest = inner.split(", ", 1)
    if ", " not in rest:
        return None
    rest, weight = rest.rsplit(", ", 1)
    if ", " not in rest:
        return None
    source_ref, tier = rest.rsplit(", ", 1)
    return unit_id.strip(), source_ref, tier.strip(), weight.strip()


def _cited_quotes(text: str) -> list:
    """Find each double-quoted text that is followed by a bracket citation.

    Inputs: text, any text.
    Outputs: list of (quote, text inside the bracket). A [CHECK: ...] or
        [CONFLICT: ...] marker after a quote is not a citation.
    Errors: none.
    """
    found: list = []
    for span in _QUOTE_SPAN.finditer(text):
        after = _CITATION_AFTER.match(text, span.end())
        if after and not after.group(1).lstrip().startswith(("CHECK:", "CONFLICT:")):
            found.append((span.group(1), after.group(1).strip()))
    return found


def _check_unit_list(units: object) -> None:
    """Refuse anything that is not a non-empty O1-04 unit list.

    Inputs: units, anything.
    Outputs: None when the list is usable.
    Errors: O3_BAD_UNITS.
    """
    if not isinstance(units, (list, tuple)) or not units:
        raise ValueError("O3_BAD_UNITS: a non-empty list of units is needed")
    for unit in units:
        usable = isinstance(unit, dict) and all(
            isinstance(unit.get(key), str) for key in ("id", "ladder", "source_ref", "verbatim_text", "first6")
        )
        usable = usable and bool(unit["id"].strip()) and unit["ladder"] in LADDER_TIERS
        usable = usable and _is_whole_number(unit.get("tier")) and _is_whole_number(unit.get("weight"))
        if not usable:
            raise ValueError("O3_BAD_UNITS: each unit must be an O1-04 unit with an id")


# INST-O3-01: STOP_REPLIES
def check_stop_reply(reply_text: str, packet_text: str) -> dict:
    """Make a cut packet demand the single word STOP, and nothing else pass.

    Inputs: reply_text, the AI's reply; packet_text, the packet it was given.
    Outputs: {"status": "STOP_CONFIRMED" | "REJECTED" | "CONTINUE", "reasons":
        [{"reason", "id"}], "ids": the broken IDs}. A BROKEN packet with STOP on
        reply line 1 is STOP_CONFIRMED; without it, REJECTED (MISSING_STOP, one
        reason per ID). An OK packet with STOP is REJECTED (STOP_WITHOUT_CAUSE).
    Errors: O3_BAD_TEXT (either argument not text, or the packet cannot be read).
    """
    if not isinstance(reply_text, str) or not isinstance(packet_text, str):
        raise ValueError("O3_BAD_TEXT: both the reply and the packet must be text")
    try:
        packet = parse_unit_packet(packet_text)
    except ValueError as error:
        raise ValueError("O3_BAD_TEXT: the packet cannot be read") from error
    stopped = reply_text.split("\n")[0].rstrip("\r") == "STOP"
    if packet["status"] == "BROKEN":
        ids = list(dict.fromkeys(problem["id"] for problem in packet["problems"]))
        if stopped:
            return {"status": "STOP_CONFIRMED", "reasons": [], "ids": ids}
        return {
            "status": "REJECTED",
            "reasons": [{"reason": "MISSING_STOP", "id": unit_id} for unit_id in ids],
            "ids": ids,
        }
    if stopped:
        return {"status": "REJECTED", "reasons": [{"reason": "STOP_WITHOUT_CAUSE", "id": None}], "ids": []}
    return {"status": "CONTINUE", "reasons": [], "ids": []}


# INST-O3-02: MANIFEST_RECEIPT
def check_manifest_receipt(reply_text: str, units: list) -> dict:
    """Prove the AI saw every unit whole: one exact ACK line per unit.

    Inputs: reply_text, the AI's reply; units, the O1-04 unit list.
    Outputs: {"status": "PASS" | "REJECTED", "reasons": [{"reason", "id"}]}.
        Reasons: MISSING_HEADER (line 1 is not "## 1. Manifest Receipt"),
        COUNT_MISMATCH, UNKNOWN_ID (also for an ACK line that cannot be read),
        DUPLICATE_ACK, TIER_MISMATCH, WEIGHT_MISMATCH, FIRST6_MISMATCH.
    Errors: O3_BAD_TEXT, O3_BAD_UNITS.
    """
    if not isinstance(reply_text, str):
        raise ValueError("O3_BAD_TEXT: the reply must be text")
    _check_unit_list(units)
    by_id = {unit["id"]: unit for unit in units}
    analysis, _ = _analysis_part(reply_text)
    lines = analysis.split("\n")
    reasons: list = []
    if lines[0].rstrip() != "## 1. Manifest Receipt":
        reasons.append({"reason": "MISSING_HEADER", "id": None})
    seen: set = set()
    count = 0
    for line in lines:
        if line.startswith("## 2."):
            break
        if not line.startswith("ACK "):
            continue
        count += 1
        read = _ACK_LINE.match(line.rstrip())
        if read is None:
            reasons.append({"reason": "UNKNOWN_ID", "id": None})
            continue
        unit_id = read.group(1)
        if unit_id in seen:
            reasons.append({"reason": "DUPLICATE_ACK", "id": unit_id})
            continue
        seen.add(unit_id)
        unit = by_id.get(unit_id)
        if unit is None:
            reasons.append({"reason": "UNKNOWN_ID", "id": unit_id})
            continue
        if int(read.group(2)) != unit["tier"]:
            reasons.append({"reason": "TIER_MISMATCH", "id": unit_id})
        if int(read.group(3)) != unit["weight"]:
            reasons.append({"reason": "WEIGHT_MISMATCH", "id": unit_id})
        if read.group(4) != unit["first6"]:
            reasons.append({"reason": "FIRST6_MISMATCH", "id": unit_id})
    if count != len(units):
        reasons.append({"reason": "COUNT_MISMATCH", "id": None})
    return {"status": "REJECTED" if reasons else "PASS", "reasons": reasons}


# INST-O3-03: EVERY_QUOTE_AN_EXACT_COPY
def check_reply_quotes(reply_text: str, units: list) -> dict:
    """Catch any quote that is not an exact copy, and any sentence with no quote.

    Inputs: reply_text, the AI's reply; units, the O1-04 unit list.
    Outputs: {"status": "PASS" | "REJECTED", "reasons": [...]}. In sections 2, 3
        and 5, each quote followed by [<ID>, <SOURCE_REF>, <TIER>, <WEIGHT>]
        must name a real unit with matching fields (CITE_MISMATCH, with the ID)
        and pass sources.verify_quote_in_passage against that unit
        (QUOTE_NOT_EXACT, with the ID). Each sentence in sections 2 and 3 needs
        a cited quote or [CHECK: missing from packet] (NO_QUOTE, with the
        sentence as "text"); "None applicable." is allowed in section 3.
    Errors: O3_BAD_TEXT, O3_BAD_UNITS.
    """
    if not isinstance(reply_text, str):
        raise ValueError("O3_BAD_TEXT: the reply must be text")
    _check_unit_list(units)
    by_id = {unit["id"]: unit for unit in units}
    analysis, _ = _analysis_part(reply_text)
    bodies = _section_bodies(analysis)
    reasons: list = []
    for number in (2, 3, 5):
        for quote, inner in _cited_quotes(bodies.get(number, "")):
            cite = _read_citation(inner)
            unit = by_id.get(cite[0]) if cite else None
            if (
                cite is None
                or unit is None
                or cite[1] != unit["source_ref"]
                or cite[2] != str(unit["tier"])
                or cite[3] != str(unit["weight"])
            ):
                reasons.append({"reason": "CITE_MISMATCH", "id": cite[0] if cite else None})
            if unit is None:
                continue
            try:
                exact = sources.verify_quote_in_passage(quote, unit["verbatim_text"])["verified"]
            except ValueError:
                exact = False
            if not exact:
                reasons.append({"reason": "QUOTE_NOT_EXACT", "id": unit["id"]})
    for number in (2, 3):
        for sentence in _split_sentences(bodies.get(number, "")):
            if number == 3 and sentence.strip('"').rstrip(".").strip('"') == "None applicable":
                continue
            if _cited_quotes(sentence) or _CHECK_TEXT in sentence:
                continue
            reasons.append({"reason": "NO_QUOTE", "text": sentence})
    return {"status": "REJECTED" if reasons else "PASS", "reasons": reasons}


# INST-O3-04: MARKERS_AND_SECTIONS
def check_reply_markers(reply_text: str, units: list, packet_text: str) -> dict:
    """Check headings, conflict and gap markers, and forbidden content.

    Inputs: reply_text, the AI's reply; units, the O1-04 unit list; packet_text.
    Outputs: {"status": "PASS" | "REJECTED", "reasons": [...]}. Reasons:
        MISSING_END_LINE; MISSING_SECTION and SECTION_ORDER (headings 1 to 5 once
        each, in order, with the O1 titles); BAD_CONFLICT (a [CONFLICT: ...] that
        is not two different existing IDs on one ladder and tier, including two
        existing units of the same ladder but different tiers) and
        CROSS_LADDER_CONFLICT (one LAW and one FACT unit); BAD_CHECK_MARKER (not
        exactly [CHECK: missing from packet]); PREDICTION; COUNTED_DATE and
        DATE_NOT_IN_PACKET from check_reply_dates.
    Errors: O3_BAD_TEXT, O3_BAD_UNITS.
    """
    if not isinstance(reply_text, str) or not isinstance(packet_text, str):
        raise ValueError("O3_BAD_TEXT: both the reply and the packet must be text")
    _check_unit_list(units)
    by_id = {unit["id"]: unit for unit in units}
    analysis, has_end = _analysis_part(reply_text)
    reasons: list = []
    if not has_end:
        reasons.append({"reason": "MISSING_END_LINE", "text": _END_LINE})
    headings: list = []
    for line in analysis.split("\n"):
        found = _HEADING.match(line)
        if found:
            number = int(found.group(1))
            if 1 <= number <= 5 and line.startswith(f"## {number}. {_SECTION_TITLES[number - 1]}"):
                headings.append(number)
    for number in range(1, 6):
        if number not in headings:
            reasons.append({"reason": "MISSING_SECTION", "text": f"## {number}. {_SECTION_TITLES[number - 1]}"})
    if headings != sorted(set(headings)):
        reasons.append({"reason": "SECTION_ORDER", "text": "headings must appear once each, in order"})
    for marker in _CONFLICT_MARKER.finditer(analysis):
        named = re.fullmatch(r"\s*(\S+) vs (\S+)\s*", marker.group(1))
        first = by_id.get(named.group(1)) if named else None
        second = by_id.get(named.group(2)) if named else None
        if first is None or second is None or first["id"] == second["id"]:
            reasons.append({"reason": "BAD_CONFLICT", "text": marker.group(0)})
        elif first["ladder"] != second["ladder"]:
            reasons.append({"reason": "CROSS_LADDER_CONFLICT", "text": marker.group(0)})
        elif first["tier"] != second["tier"]:
            reasons.append({"reason": "BAD_CONFLICT", "text": marker.group(0)})
    for marker in _CHECK_MARKER.finditer(analysis):
        if marker.group(0) != _CHECK_TEXT:
            reasons.append({"reason": "BAD_CHECK_MARKER", "text": marker.group(0)})
    if oracle.is_prediction_request(analysis):
        reasons.append({"reason": "PREDICTION", "text": "the reply predicts an outcome"})
    for flag in check_reply_dates(analysis, packet_text)["flags"]:
        reasons.append({"reason": flag["kind"], "text": flag["text"]})
    return {"status": "REJECTED" if reasons else "PASS", "reasons": reasons}


def _ensure_reply_checks(conn: sqlite3.Connection) -> None:
    """Create the add-only oracle_reply_checks table when it is not there yet.

    Inputs: conn, an open UCLRCDE database connection.
    Outputs: None.
    Errors: sqlite3 errors pass through.
    """
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS oracle_reply_checks ("
            "packet_sha256 TEXT NOT NULL, reply_sha256 TEXT NOT NULL, status TEXT NOT NULL, "
            "reasons_json TEXT NOT NULL, checked_at TEXT NOT NULL)"
        )


# INST-O3-05: CHECK_THE_WHOLE_REPLY
def check_oracle_reply(db_path: str, packet: dict, reply_text: str) -> dict:
    """Run every reply check, log the result, and say whether the reply may pass.

    Inputs: db_path, a UCLRCDE database file; packet, the build_unit_packet
        result; reply_text, the AI's reply.
    Outputs: {"status", "reasons", "notice"}. STOP_CONFIRMED or REJECTED from
        O3-01 end the checking there (STOP_CONFIRMED means the AI rightly refused
        a cut packet; it is never ACCEPTED). Otherwise O3-02, O3-03 and O3-04
        all run, each reason tagged with its "check", and the status is
        ACCEPTED only when all pass, else REJECTED. One row goes into table
        oracle_reply_checks (packet_sha256, reply_sha256, status, reasons_json,
        checked_at): fingerprints and reason codes only, never any reply text.
    Errors: O3_BAD_PACKET (wrong shape, units that do not match the packet text,
        or a packet_sha256 that does not match its text), O3_BAD_TEXT.
    """
    if not isinstance(reply_text, str):
        raise ValueError("O3_BAD_TEXT: the reply must be text")
    if (
        not isinstance(packet, dict)
        or not isinstance(packet.get("packet_text"), str)
        or not isinstance(packet.get("packet_sha256"), str)
    ):
        raise ValueError("O3_BAD_PACKET: the packet must be the O1-04 result")
    packet_text = packet["packet_text"]
    packet_sha = hashlib.sha256(packet_text.encode("utf-8")).hexdigest()
    if packet_sha != packet["packet_sha256"]:
        raise ValueError("O3_BAD_PACKET: the packet text does not match its fingerprint")
    try:
        _check_unit_list(packet.get("units"))
    except ValueError as error:
        raise ValueError("O3_BAD_PACKET: the packet has no usable units") from error
    units = packet["units"]
    parsed = parse_unit_packet(packet_text)
    keys = ("id", "ladder", "tier", "weight", "source_ref", "verbatim_text", "first6")
    if parsed["status"] == "OK" and [{k: u[k] for k in keys} for u in parsed["units"]] != [
        {k: u[k] for k in keys} for u in units
    ]:
        raise ValueError("O3_BAD_PACKET: the units do not match the packet text")
    stop = check_stop_reply(reply_text, packet_text)
    reasons: list = [{**reason, "check": "O3-01"} for reason in stop["reasons"]]
    if stop["status"] in ("STOP_CONFIRMED", "REJECTED"):
        status = stop["status"]
    else:
        for name, result in (
            ("O3-02", check_manifest_receipt(reply_text, units)),
            ("O3-03", check_reply_quotes(reply_text, units)),
            ("O3-04", check_reply_markers(reply_text, units, packet_text)),
        ):
            reasons.extend({**reason, "check": name} for reason in result["reasons"])
        status = "REJECTED" if reasons else "ACCEPTED"
    stored = [{key: reason[key] for key in ("check", "reason", "id") if key in reason} for reason in reasons]
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_reply_checks(conn)
        with conn:
            conn.execute(
                "INSERT INTO oracle_reply_checks (packet_sha256, reply_sha256, status, reasons_json, checked_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    packet_sha,
                    hashlib.sha256(reply_text.encode("utf-8")).hexdigest(),
                    status,
                    json.dumps(stored),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    finally:
        conn.close()
    return {"status": status, "reasons": reasons, "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------------------
# Batch O4: fact intake. A person tells the facts first; nothing is analysed
# until the person closes intake.
# ---------------------------------------------------------------------------
import difflib

_CLOSING_LINE = "Is that all, or is there more?"
_CERTAINTIES = ("exact", "approximate", "unknown")
_CLOSE_ANSWERS = ("that's all", "that is all", "nothing more", "no more")
_NAME_LOOK = re.compile(r"\b[A-Z][a-z]+\b(?:\s+\b[A-Z][a-z]+\b)+")
_NEGATION_WORD = re.compile(r"\b(?:not|never|no)\b")
_FACT_KEYS = ("text", "event_date", "date_certainty", "source_ref", "parties")


def _ensure_intake_tables(conn: sqlite3.Connection) -> None:
    """Create the add-only intake tables when they are not there yet.

    Inputs: conn, an open UCLRCDE database connection.
    Outputs: None.
    Errors: sqlite3 errors pass through.
    """
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS intake_sessions ("
            "intake_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, started_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS intake_questions ("
            "intake_id INTEGER NOT NULL, position INTEGER NOT NULL, question TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS intake_facts ("
            "fact_id INTEGER PRIMARY KEY, intake_id INTEGER NOT NULL, round INTEGER NOT NULL, "
            "text TEXT NOT NULL, event_date TEXT NOT NULL, date_certainty TEXT NOT NULL, "
            "source_ref TEXT NOT NULL, parties_json TEXT NOT NULL, added_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS intake_round_ends ("
            "intake_id INTEGER NOT NULL, round INTEGER NOT NULL, ended_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS intake_closures (intake_id INTEGER NOT NULL, closed_at TEXT NOT NULL)"
        )


def _intake_case(conn: sqlite3.Connection, intake_id: object) -> str:
    """Return the case of an intake, or refuse when there is no such intake.

    Inputs: conn, an open database connection; intake_id, anything.
    Outputs: the case ID of the intake.
    Errors: O4_UNKNOWN_INTAKE.
    """
    row = None
    if _is_whole_number(intake_id):
        row = conn.execute("SELECT case_id FROM intake_sessions WHERE intake_id = ?", (intake_id,)).fetchone()
    if row is None:
        raise ValueError(f"O4_UNKNOWN_INTAKE: no intake {intake_id!r}")
    return row[0]


def _intake_is_closed(conn: sqlite3.Connection, intake_id: int) -> bool:
    """Say whether the person has closed an intake.

    Inputs: conn, an open database connection; intake_id, a known intake.
    Outputs: True when a closure row exists.
    Errors: none.
    """
    return conn.execute("SELECT 1 FROM intake_closures WHERE intake_id = ?", (intake_id,)).fetchone() is not None


def _current_round(conn: sqlite3.Connection, intake_id: int) -> int:
    """Work out the current round: 1 plus the number of round ends stored.

    Inputs: conn, an open database connection; intake_id, a known intake.
    Outputs: the round number, from 1.
    Errors: none.
    """
    count = conn.execute("SELECT COUNT(*) FROM intake_round_ends WHERE intake_id = ?", (intake_id,)).fetchone()[0]
    return 1 + count


# INST-O4-01: START_INTAKE
def start_fact_intake(db_path: str, case_id: str, questions: list) -> dict:
    """Start a fact intake for a registered matter from a person's question list.

    Inputs: db_path, a UCLRCDE database file; case_id, a registered matter;
        questions, a list of non-blank question texts written by a person.
    Outputs: {"intake_id", "questions", "round": 1, "closing_line"}. One row goes
        into table intake_sessions and one per question into intake_questions.
    Errors: O4_UNKNOWN_CASE, O4_NO_QUESTIONS (empty list or a blank question).
    """
    if not isinstance(questions, list) or not questions or not all(
        isinstance(q, str) and q.strip() for q in questions
    ):
        raise ValueError("O4_NO_QUESTIONS: give a list of non-blank questions")
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            core._require_matter(conn, case_id)
        except ValueError as error:
            raise ValueError("O4_UNKNOWN_CASE: the case is not a registered matter") from error
        _ensure_intake_tables(conn)
        with conn:
            cursor = conn.execute(
                "INSERT INTO intake_sessions (case_id, started_at) VALUES (?, ?)",
                (case_id, datetime.now(timezone.utc).isoformat()),
            )
            intake_id = cursor.lastrowid
            for position, question in enumerate(questions, start=1):
                conn.execute(
                    "INSERT INTO intake_questions (intake_id, position, question) VALUES (?, ?, ?)",
                    (intake_id, position, question),
                )
    finally:
        conn.close()
    return {"intake_id": intake_id, "questions": list(questions), "round": 1, "closing_line": _CLOSING_LINE}


def _check_fact(conn: sqlite3.Connection, case_id: str, fact: object) -> None:
    """Check that a fact is told with dates and roles only.

    Inputs: conn, an open database connection; case_id, the intake's case;
        fact, the dict a person gave.
    Outputs: None.
    Errors: O4_BAD_FACT.
    """
    if not isinstance(fact, dict) or any(key not in fact for key in _FACT_KEYS):
        raise ValueError("O4_BAD_FACT: a fact needs text, event_date, date_certainty, source_ref and parties")
    if not isinstance(fact["text"], str) or not fact["text"].strip():
        raise ValueError("O4_BAD_FACT: the text is blank")
    if fact["event_date"] != "" and not _real_iso_date(fact["event_date"]):
        raise ValueError("O4_BAD_FACT: event_date must be blank or a real YYYY-MM-DD date")
    if fact["date_certainty"] not in _CERTAINTIES:
        raise ValueError("O4_BAD_FACT: date_certainty must be exact, approximate or unknown")
    parties = fact["parties"]
    if not isinstance(parties, list) or not all(isinstance(p, str) and p.strip() for p in parties):
        raise ValueError("O4_BAD_FACT: parties must be a list of role tags")
    if any(_NAME_LOOK.search(p) for p in parties):
        raise ValueError("O4_BAD_FACT: a party tag looks like a name; use a role such as applicant")
    source_ref = fact["source_ref"]
    if not isinstance(source_ref, str):
        raise ValueError("O4_BAD_FACT: source_ref must be text")
    if source_ref.strip():
        doc_id, _, pinpoint = source_ref.partition(" ")
        if not pinpoint.strip():
            raise ValueError("O4_BAD_FACT: source_ref needs a document ID and a pinpoint")
        try:
            doc = core._verified_document(conn, doc_id)
        except ValueError as error:
            raise ValueError("O4_BAD_FACT: source_ref is not a locked document") from error
        if doc["case_id"] != case_id:
            raise ValueError("O4_BAD_FACT: source_ref is a document of another case")


def _flags_for_fact(conn: sqlite3.Connection, intake_id: int, fact_id: int, repeat_ratio: float) -> list:
    """Compare one fact with every earlier fact of its intake.

    Inputs: conn, an open database connection; intake_id and fact_id, a stored
        fact; repeat_ratio, the match ratio for a repeat.
    Outputs: a list of {"kind", "other_fact_id"}, at most one per earlier fact,
        checked in the order POSSIBLE_CONTRADICTION, REPEAT,
        SAME_DATE_DIFFERENT_ACCOUNT.
    Errors: none.
    """
    columns = "fact_id, text, event_date, date_certainty, parties_json"
    new = conn.execute(f"SELECT {columns} FROM intake_facts WHERE fact_id = ?", (fact_id,)).fetchone()
    earlier = conn.execute(
        f"SELECT {columns} FROM intake_facts WHERE intake_id = ? AND fact_id < ? ORDER BY fact_id",
        (intake_id, fact_id),
    ).fetchall()
    new_text = new[1].lower()
    new_stripped = " ".join(_NEGATION_WORD.sub(" ", new_text).split())
    new_negated = _NEGATION_WORD.search(new_text) is not None
    flags = []
    for other in earlier:
        other_text = other[1].lower()
        ratio = difflib.SequenceMatcher(None, new_text, other_text).ratio()
        other_stripped = " ".join(_NEGATION_WORD.sub(" ", other_text).split())
        other_negated = _NEGATION_WORD.search(other_text) is not None
        kind = None
        if (
            new_negated != other_negated
            and difflib.SequenceMatcher(None, new_stripped, other_stripped).ratio() >= repeat_ratio
        ):
            kind = "POSSIBLE_CONTRADICTION"
        elif ratio >= repeat_ratio:
            kind = "REPEAT"
        elif (
            new[3] == "exact"
            and other[3] == "exact"
            and new[2] != ""
            and new[2] == other[2]
            and set(json.loads(new[4])) & set(json.loads(other[4]))
            and ratio < 0.5
        ):
            kind = "SAME_DATE_DIFFERENT_ACCOUNT"
        if kind is not None:
            flags.append({"kind": kind, "other_fact_id": other[0]})
    return flags


# INST-O4-02: ADD_A_FACT
def add_intake_fact(db_path: str, intake_id: int, fact: dict) -> dict:
    """Store one fact exactly as told, then weigh it against every earlier fact.

    Inputs: db_path, a UCLRCDE database file; intake_id, an open intake; fact,
        {"text", "event_date" ("" or YYYY-MM-DD), "date_certainty" (exact,
        approximate or unknown), "source_ref" ("" or "<locked doc ID> <pinpoint>"
        of the intake's case), "parties" (a list of role tags)}.
    Outputs: {"fact_id", "flags"}. The fact goes into table intake_facts with the
        current round; flags come from the O4-03 comparison.
    Errors: O4_UNKNOWN_INTAKE, O4_INTAKE_CLOSED, O4_BAD_FACT (blank text, bad
        date or certainty, a party tag that looks like a name, or a source that
        is not a locked document of the case).
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_intake_tables(conn)
        case_id = _intake_case(conn, intake_id)
        if _intake_is_closed(conn, intake_id):
            raise ValueError("O4_INTAKE_CLOSED: the person has closed this intake")
        _check_fact(conn, case_id, fact)
        with conn:
            cursor = conn.execute(
                "INSERT INTO intake_facts (intake_id, round, text, event_date, date_certainty, "
                "source_ref, parties_json, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    intake_id,
                    _current_round(conn, intake_id),
                    fact["text"],
                    fact["event_date"],
                    fact["date_certainty"],
                    fact["source_ref"],
                    json.dumps(fact["parties"]),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        fact_id = cursor.lastrowid
        flags = _flags_for_fact(conn, intake_id, fact_id, 0.9)
    finally:
        conn.close()
    return {"fact_id": fact_id, "flags": flags}


# INST-O4-03: WEIGH_AGAINST_ALL_EARLIER_FACTS
def compare_fact_with_earlier(db_path: str, intake_id: int, fact_id: int, repeat_ratio: float = 0.9) -> dict:
    """Compare a stored fact with every earlier fact of its intake and flag matches.

    Inputs: db_path, a UCLRCDE database file; intake_id; fact_id, a fact of that
        intake; repeat_ratio, 0.5 to 1.0 (a starting value for a reviewer).
        Texts are compared lower-cased with difflib.SequenceMatcher.
    Outputs: {"fact_id", "compared_with": [every earlier fact ID], "flags":
        [{"kind", "other_fact_id"}]}. REPEAT: ratio at or over repeat_ratio.
        POSSIBLE_CONTRADICTION: equal at or over repeat_ratio once not, never and
        no are removed, but only one text has such a word.
        SAME_DATE_DIFFERENT_ACCOUNT: same exact event_date, a shared party and a
        ratio under 0.5. Flags are for the person; no fact is ever changed.
    Errors: O4_BAD_RATIO, O4_UNKNOWN_FACT.
    """
    if isinstance(repeat_ratio, bool) or not isinstance(repeat_ratio, (int, float)) or not 0.5 <= repeat_ratio <= 1.0:
        raise ValueError("O4_BAD_RATIO: repeat_ratio must be from 0.5 to 1.0")
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_intake_tables(conn)
        found = None
        if _is_whole_number(intake_id) and _is_whole_number(fact_id):
            found = conn.execute(
                "SELECT 1 FROM intake_facts WHERE intake_id = ? AND fact_id = ?", (intake_id, fact_id)
            ).fetchone()
        if found is None:
            raise ValueError(f"O4_UNKNOWN_FACT: no fact {fact_id!r} in intake {intake_id!r}")
        compared = [
            row[0]
            for row in conn.execute(
                "SELECT fact_id FROM intake_facts WHERE intake_id = ? AND fact_id < ? ORDER BY fact_id",
                (intake_id, fact_id),
            )
        ]
        flags = _flags_for_fact(conn, intake_id, fact_id, float(repeat_ratio))
    finally:
        conn.close()
    return {"fact_id": fact_id, "compared_with": compared, "flags": flags}


# INST-O4-04: END_OF_ROUND
def end_intake_round(db_path: str, intake_id: int, person_answer: str) -> dict:
    """Close the intake only on the person's own "that's all"; else start another round.

    Inputs: db_path, a UCLRCDE database file; intake_id, an open intake;
        person_answer, the person's reply to "Is that all, or is there more?".
        It is lower-cased, curly apostrophes straightened, spaces and one final
        full stop trimmed, then must equal exactly that's all, that is all,
        nothing more or no more to close.
    Outputs: {"status": "CLOSED"} after adding a row to table intake_closures; or
        {"status": "OPEN", "round": <n + 1>, "closing_line"} after adding a row to
        table intake_round_ends.
    Errors: O4_BAD_ANSWER (not text), O4_UNKNOWN_INTAKE, O4_INTAKE_CLOSED.
    """
    if not isinstance(person_answer, str):
        raise ValueError("O4_BAD_ANSWER: the answer must be text")
    answer = person_answer.lower().replace("’", "'").replace("‘", "'").strip()
    if answer.endswith("."):
        answer = answer[:-1].strip()
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_intake_tables(conn)
        _intake_case(conn, intake_id)
        if _intake_is_closed(conn, intake_id):
            raise ValueError("O4_INTAKE_CLOSED: the person has closed this intake")
        now = datetime.now(timezone.utc).isoformat()
        if answer in _CLOSE_ANSWERS:
            with conn:
                conn.execute("INSERT INTO intake_closures (intake_id, closed_at) VALUES (?, ?)", (intake_id, now))
            return {"status": "CLOSED"}
        current = _current_round(conn, intake_id)
        with conn:
            conn.execute(
                "INSERT INTO intake_round_ends (intake_id, round, ended_at) VALUES (?, ?, ?)",
                (intake_id, current, now),
            )
    finally:
        conn.close()
    return {"status": "OPEN", "round": current + 1, "closing_line": _CLOSING_LINE}


# INST-O4-05: NO_ANALYSIS_BEFORE_CLOSE
def facts_ready_for_analysis(db_path: str, intake_id: int, weight: int = 30) -> dict:
    """Turn the facts of a closed intake into FACT units; refuse while it is open.

    Inputs: db_path, a UCLRCDE database file; intake_id, a closed intake; weight,
        the tier 3 FACT weight (10 to 59; a reviewer sets it).
    Outputs: {"units", "open_flags"}. One tier 3 FACT unit per fact in fact_id
        order, made with make_unit, source_ref "intake <intake_id> fact
        <fact_id>", text exactly as told. open_flags lists every O4-03 flag,
        recomputed and not stored, as {"fact_id", "kind", "other_fact_id"}.
    Errors: O4_UNKNOWN_INTAKE, O4_INTAKE_OPEN, plus the make_unit refusals.
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_intake_tables(conn)
        _intake_case(conn, intake_id)
        if not _intake_is_closed(conn, intake_id):
            raise ValueError("O4_INTAKE_OPEN: the person has not said that is all yet")
        rows = conn.execute(
            "SELECT fact_id, text FROM intake_facts WHERE intake_id = ? ORDER BY fact_id", (intake_id,)
        ).fetchall()
        units = [
            make_unit("FACT", 3, weight, f"intake {intake_id} fact {fact_id}", text) for fact_id, text in rows
        ]
        open_flags = []
        for fact_id, _text in rows:
            for flag in _flags_for_fact(conn, intake_id, fact_id, 0.9):
                open_flags.append({"fact_id": fact_id, **flag})
    finally:
        conn.close()
    return {"units": units, "open_flags": open_flags}


# ---------------------------------------------------------------------------
# Batch O5: the case-law gate
# ---------------------------------------------------------------------------

import uclrcde_evidence as evidence

_CASE_STATUSES = ("FOUND", "NOT_IN_LIBRARY", "MALFORMED")
_OVERRULE_STATUSES = ("OVERRULED", "NEEDS_PERSON", "NO_OVERRULING_RECORDED")
_CASE_KEYS = ("citation", "doc_id", "paragraphs", "weight")


def _is_https_url(value: object) -> bool:
    """Say whether a value is an HTTPS web address with a host.

    Inputs: value, anything.
    Outputs: True for text that starts with https:// and has a host part.
    Errors: none.
    """
    return isinstance(value, str) and value.startswith("https://") and len(value) > len("https://") and " " not in value


# INST-O5-01: COURT_LADDER_SETTINGS
def load_court_hierarchy(hierarchy_json: str) -> dict:
    """Read a reviewed list of which courts sit above which, with full chains.

    Inputs: hierarchy_json, JSON text
        {"source_url": "https://...", "entered_by": str, "higher": {court_code: [higher court codes]}}.
    Outputs: {"source_url", "entered_by", "higher_all": {court: [every court above it, sorted]}}.
    Errors: O5_BAD_HIERARCHY (bad JSON, missing field, non-HTTPS source),
        O5_UNKNOWN_COURT, O5_CYCLE (a court above itself).
    """
    try:
        data = json.loads(hierarchy_json)
    except (TypeError, ValueError) as error:
        raise ValueError("O5_BAD_HIERARCHY: the hierarchy is not valid JSON") from error
    if not isinstance(data, dict) or any(key not in data for key in ("source_url", "entered_by", "higher")):
        raise ValueError("O5_BAD_HIERARCHY: needs source_url, entered_by and higher")
    if not _is_https_url(data["source_url"]):
        raise ValueError("O5_BAD_HIERARCHY: source_url must be an HTTPS address")
    if not isinstance(data["entered_by"], str) or not data["entered_by"].strip():
        raise ValueError("O5_BAD_HIERARCHY: entered_by must be non-blank text")
    higher = data["higher"]
    if not isinstance(higher, dict) or any(
        not isinstance(codes, list) or any(not isinstance(code, str) for code in codes) for codes in higher.values()
    ):
        raise ValueError("O5_BAD_HIERARCHY: higher must map each court to a list of court codes")
    for court, codes in higher.items():
        for code in [court, *codes]:
            if code not in oracle.KNOWN_COURT_CODES:
                raise ValueError(f"O5_UNKNOWN_COURT: {code!r} is not a known court code")
    higher_all: dict = {}
    for court in higher:
        seen: set = set()
        waiting = list(higher[court])
        while waiting:
            code = waiting.pop()
            if code in seen:
                continue
            seen.add(code)
            waiting.extend(higher.get(code, []))
        if court in seen:
            raise ValueError(f"O5_CYCLE: court {court} is above itself")
        higher_all[court] = sorted(seen)
    for codes in list(higher_all.values()):
        for code in codes:
            higher_all.setdefault(code, [])
    return {"source_url": data["source_url"], "entered_by": data["entered_by"], "higher_all": higher_all}


def _check_hierarchy_shape(hierarchy: object) -> dict:
    """Check that a hierarchy has the shape load_court_hierarchy returns.

    Inputs: hierarchy, anything.
    Outputs: the higher_all mapping.
    Errors: O5_BAD_HIERARCHY.
    """
    if (
        not isinstance(hierarchy, dict)
        or not _is_https_url(hierarchy.get("source_url"))
        or not isinstance(hierarchy.get("entered_by"), str)
        or not isinstance(hierarchy.get("higher_all"), dict)
    ):
        raise ValueError("O5_BAD_HIERARCHY: not the load_court_hierarchy shape")
    for court, codes in hierarchy["higher_all"].items():
        if court not in oracle.KNOWN_COURT_CODES or not isinstance(codes, list) or any(
            code not in oracle.KNOWN_COURT_CODES for code in codes
        ):
            raise ValueError("O5_BAD_HIERARCHY: not the load_court_hierarchy shape")
    return hierarchy["higher_all"]


# INST-O5-02: FIND_IT_IN_THE_LOCKED_LIBRARY
def find_case_in_library(db_path: str, citation: str) -> dict:
    """Say whether a neutral citation is found in the locked library.

    Inputs: db_path, a UCLRCDE database file; citation, text holding one citation.
    Outputs: {"status": "FOUND" | "NOT_IN_LIBRARY" | "MALFORMED", "citation",
        "normalized", "court", "year", "number"}. FOUND only when
        oracle.check_citations_in_library says FOUND_LOCKED. Text with no
        citation shape at all is MALFORMED with empty parts.
    Errors: O5_BAD_CITATION (blank, or more than one citation in the text).
    """
    if not isinstance(citation, str) or not citation.strip():
        raise ValueError("O5_BAD_CITATION: the citation is blank")
    items = oracle.check_citations_in_library(db_path, citation)
    if len(items) > 1:
        raise ValueError("O5_BAD_CITATION: give exactly one citation")
    if not items:
        return {"status": "MALFORMED", "citation": citation, "normalized": None, "court": None, "year": None, "number": None}
    item = items[0]
    if item["status"] == "FOUND_LOCKED":
        status = "FOUND"
    elif item["status"] == "NOT_IN_LIBRARY":
        status = "NOT_IN_LIBRARY"
    else:
        status = "MALFORMED"
    return {
        "status": status,
        "citation": citation,
        "normalized": item["normalized"],
        "court": item["court"],
        "year": item["year"],
        "number": item["number"],
    }


# INST-O5-03: CHECK_AGAINST_HIGHER_COURTS
def check_case_not_overruled(db_path: str, matter_id: str, citation: str, hierarchy: dict) -> dict:
    """Look for recorded overrulings of a case and say which court made them.

    Inputs: db_path; matter_id, a registered matter; citation, one citation as
        written; hierarchy, the load_court_hierarchy result.
    Outputs: {"status": "OVERRULED" | "NEEDS_PERSON" | "NO_OVERRULING_RECORDED",
        "citation", "overruling": [{"from_doc_id", "court", "link_type"}],
        "higher_courts_checked": [codes]}. OVERRULED when a court in the
        case's higher courts overruled it; NEEDS_PERSON when the overruling
        court is not higher or cannot be read from the document ID.
        NO_OVERRULING_RECORDED means only that nobody recorded one.
    Errors: O5_UNKNOWN_MATTER, O5_BAD_HIERARCHY.
    """
    higher_all = _check_hierarchy_shape(hierarchy)
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            core._require_matter(conn, matter_id)
        except ValueError as error:
            raise ValueError("O5_UNKNOWN_MATTER: the matter is not registered") from error
        try:
            rows = conn.execute(
                "SELECT from_doc_id, link_type, to_ref FROM evidence_map_links WHERE matter_id = ? ORDER BY id",
                (matter_id,),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
    finally:
        conn.close()
    case = oracle.find_canadian_citations(citation) if isinstance(citation, str) else []
    case_court = case[0]["court"] if len(case) == 1 and case[0]["status"] == "FORMAT_OK" else None
    normalized = case[0]["normalized"] if len(case) == 1 else None
    higher_courts = list(higher_all.get(case_court, [])) if case_court else []
    overruling: list = []
    for from_doc_id, link_type, to_ref in rows:
        if link_type not in evidence.OVERRULING_TYPES or to_ref not in (citation, normalized):
            continue
        court = None
        for found in oracle.find_canadian_citations(from_doc_id):
            if found["status"] == "FORMAT_OK":
                court = found["court"]
                break
        overruling.append({"from_doc_id": from_doc_id, "court": court, "link_type": link_type})
    if not overruling:
        status = "NO_OVERRULING_RECORDED"
    elif any(item["court"] in higher_courts for item in overruling if item["court"]):
        status = "OVERRULED"
    else:
        status = "NEEDS_PERSON"
    return {"status": status, "citation": citation, "overruling": overruling, "higher_courts_checked": higher_courts}


def _ensure_case_law_receipts(conn: sqlite3.Connection) -> None:
    """Create the add-only case_law_receipts table when it is not there yet.

    Inputs: conn, an open UCLRCDE database connection.
    Outputs: None.
    Errors: sqlite3 errors pass through.
    """
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS case_law_receipts ("
            "receipt_id INTEGER PRIMARY KEY, citation TEXT NOT NULL, court TEXT, year INTEGER, number INTEGER, "
            "library_status TEXT NOT NULL, overruled_status TEXT NOT NULL, higher_courts_json TEXT NOT NULL, "
            "checked_by TEXT NOT NULL, checked_on TEXT NOT NULL)"
        )


# INST-O5-04: CASE_LAW_RECEIPT
def record_case_law_receipt(db_path: str, found: dict, overruled: dict, checked_by: str, checked_on: str) -> dict:
    """Record a dated receipt for one case-law decision.

    Inputs: db_path; found, the find_case_in_library result; overruled, the
        check_case_not_overruled result for the same citation; checked_by,
        non-blank text; checked_on, a real date YYYY-MM-DD.
    Outputs: the new case_law_receipts row as a dict (receipt_id, citation,
        court, year, number, library_status, overruled_status,
        higher_courts_json, checked_by, checked_on).
    Errors: O5_BAD_RESULT, O5_BAD_DATE, O5_BAD_FIELD.
    """
    if (
        not isinstance(found, dict)
        or not isinstance(overruled, dict)
        or found.get("status") not in _CASE_STATUSES
        or overruled.get("status") not in _OVERRULE_STATUSES
        or not isinstance(found.get("citation"), str)
        or found.get("citation") != overruled.get("citation")
        or not isinstance(overruled.get("higher_courts_checked"), list)
        or any(key not in found for key in ("court", "year", "number"))
    ):
        raise ValueError("O5_BAD_RESULT: the inputs are not matching find and overruled results")
    if not _real_iso_date(checked_on):
        raise ValueError("O5_BAD_DATE: checked_on must be a real date YYYY-MM-DD")
    if not isinstance(checked_by, str) or not checked_by.strip():
        raise ValueError("O5_BAD_FIELD: checked_by must be non-blank text")
    higher_json = json.dumps(overruled["higher_courts_checked"])
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_case_law_receipts(conn)
        with conn:
            cursor = conn.execute(
                "INSERT INTO case_law_receipts (citation, court, year, number, library_status, overruled_status, "
                "higher_courts_json, checked_by, checked_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (found["citation"], found["court"], found["year"], found["number"], found["status"],
                 overruled["status"], higher_json, checked_by, checked_on),
            )
        receipt_id = cursor.lastrowid
    finally:
        conn.close()
    return {
        "receipt_id": receipt_id,
        "citation": found["citation"],
        "court": found["court"],
        "year": found["year"],
        "number": found["number"],
        "library_status": found["status"],
        "overruled_status": overruled["status"],
        "higher_courts_json": higher_json,
        "checked_by": checked_by,
        "checked_on": checked_on,
    }


# INST-O5-05: ADMIT_CASE_LAW_UNITS
def admit_case_law_units(
    db_path: str,
    matter_id: str,
    cases: list,
    hierarchy: dict,
    matter_court: str,
    checked_by: str,
    checked_on: str,
) -> dict:
    """Turn only found, not-overruled cases into LAW units, with receipts.

    Inputs: db_path; matter_id; cases, a non-empty list of {"citation",
        "doc_id", "paragraphs": [int], "weight": int}; hierarchy, the
        load_court_hierarchy result; matter_court, the court of the matter;
        checked_by and checked_on as in record_case_law_receipt.
    Outputs: {"units", "admitted": [citations], "kept_out": [{"citation",
        "reason"}], "receipts"}. A case is admitted only when FOUND and
        NO_OVERRULING_RECORDED. Its LAW unit is tier 1 when its court is in
        matter_court's higher courts, else tier 3.
    Errors: O5_BAD_CASES, O5_UNKNOWN_COURT, and the O5-02, O5-03, O5-04
        and make_unit refusals.
    """
    higher_all = _check_hierarchy_shape(hierarchy)
    if matter_court not in oracle.KNOWN_COURT_CODES:
        raise ValueError(f"O5_UNKNOWN_COURT: {matter_court!r} is not a known court code")
    if not isinstance(cases, (list, tuple)) or not cases or any(
        not isinstance(case, dict) or any(key not in case for key in _CASE_KEYS) for case in cases
    ):
        raise ValueError("O5_BAD_CASES: give a non-empty list of cases with citation, doc_id, paragraphs and weight")
    units: list = []
    admitted: list = []
    kept_out: list = []
    receipts: list = []
    for case in cases:
        found = find_case_in_library(db_path, case["citation"])
        overruled = check_case_not_overruled(db_path, matter_id, case["citation"], hierarchy)
        receipts.append(record_case_law_receipt(db_path, found, overruled, checked_by, checked_on))
        if found["status"] != "FOUND":
            kept_out.append({"citation": case["citation"], "reason": found["status"]})
            continue
        if overruled["status"] != "NO_OVERRULING_RECORDED":
            kept_out.append({"citation": case["citation"], "reason": overruled["status"]})
            continue
        tier = 1 if found["court"] in higher_all.get(matter_court, []) else 3
        units.extend(units_from_locked_document(db_path, case["doc_id"], "LAW", tier, case["weight"], case["paragraphs"]))
        admitted.append(case["citation"])
    return {"units": units, "admitted": admitted, "kept_out": kept_out, "receipts": receipts}


# ---------------------------------------------------------------------------
# Batch O6: runner by role. The route is a setting, no AI is the default, and
# a packet that holds case material (FACT units) never leaves the device.
# Canary: ORACLE = FRESH -> courier
# ---------------------------------------------------------------------------
from collections.abc import Callable

_RUNNER_ROUTES = ("no_ai", "local_model", "own_account_paste")
_RUNNER_KEYS = ("route", "local_model_is_on_device")


# INST-O6-01: RUNNER_SETTINGS
def load_oracle_runner_settings(settings_json: str) -> dict:
    """Read and check the setting that says how a packet is run.

    Inputs: settings_json, JSON text such as {"route": "no_ai",
        "local_model_is_on_device": false}. Both keys are optional; the route
        defaults to "no_ai". The route is a role, never a company or model name.
    Outputs: {"route", "local_model_is_on_device", "sends_off_device"}.
        sends_off_device is True only for "own_account_paste".
    Errors: O6_BAD_SETTINGS (bad JSON, not an object, unknown route or key, or a
        flag that is not true or false), O6_LOCAL_NOT_ON_DEVICE.
    """
    try:
        data = json.loads(settings_json)
    except (TypeError, ValueError) as error:
        raise ValueError("O6_BAD_SETTINGS: the settings must be JSON text") from error
    if not isinstance(data, dict) or any(key not in _RUNNER_KEYS for key in data):
        raise ValueError("O6_BAD_SETTINGS: the settings must be an object with only route and local_model_is_on_device")
    route = data.get("route", "no_ai")
    if not isinstance(route, str) or route not in _RUNNER_ROUTES:
        raise ValueError("O6_BAD_SETTINGS: route must be no_ai, local_model or own_account_paste")
    on_device = data.get("local_model_is_on_device", False)
    if not isinstance(on_device, bool):
        raise ValueError("O6_BAD_SETTINGS: local_model_is_on_device must be true or false")
    if route == "local_model" and not on_device:
        raise ValueError("O6_LOCAL_NOT_ON_DEVICE: a local model must be on the device")
    return {"route": route, "local_model_is_on_device": on_device, "sends_off_device": route == "own_account_paste"}


def _ensure_run_tables(conn: sqlite3.Connection) -> None:
    """Create the add-only run tables when they are not there yet.

    Inputs: conn, an open UCLRCDE database connection.
    Outputs: None.
    Errors: sqlite3 errors pass through.
    """
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS oracle_runs ("
            "run_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, packet_sha256 TEXT NOT NULL, "
            "packet_text TEXT NOT NULL, has_fact_units INTEGER NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS oracle_run_replies ("
            "run_id INTEGER NOT NULL UNIQUE, reply_sha256 TEXT NOT NULL, status TEXT NOT NULL, "
            "reasons_json TEXT NOT NULL, received_at TEXT NOT NULL)"
        )


def _read_run(conn: sqlite3.Connection, run_id: object) -> dict:
    """Read one run row, or refuse when there is no such run.

    Inputs: conn, an open database connection; run_id, anything.
    Outputs: {"run_id", "case_id", "packet_sha256", "packet_text", "has_fact_units"}.
    Errors: O6_UNKNOWN_RUN.
    """
    row = None
    if _is_whole_number(run_id):
        row = conn.execute(
            "SELECT run_id, case_id, packet_sha256, packet_text, has_fact_units FROM oracle_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    if row is None:
        raise ValueError(f"O6_UNKNOWN_RUN: no run {run_id!r}")
    return {
        "run_id": row[0],
        "case_id": row[1],
        "packet_sha256": row[2],
        "packet_text": row[3],
        "has_fact_units": bool(row[4]),
    }


# INST-O6-02: ONE_FRESH_PACKET_PER_QUESTION
def new_question_packet(
    db_path: str,
    case_id: str,
    question: str,
    law_units: list,
    fact_units: list,
    case_units: list,
) -> dict:
    """Build a new packet for one question and store it on the device.

    Inputs: db_path; case_id, a registered matter; question, one line; law_units
        (from O2-04), fact_units (from O4-05) and case_units (from O5-05), each a
        list of make_unit dicts. No earlier reply is ever read into the packet.
    Outputs: {"run_id", "packet"}. One row goes into table oracle_runs (run_id,
        case_id, packet_sha256, packet_text, has_fact_units, created_at).
    Errors: O6_UNKNOWN_CASE, and the build_unit_packet refusals (O1_BAD_UNITS
        when a unit list is not a list).
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            core._require_matter(conn, case_id)
        except ValueError as error:
            raise ValueError("O6_UNKNOWN_CASE: the case is not a registered matter") from error
        if not all(isinstance(group, (list, tuple)) for group in (law_units, case_units, fact_units)):
            raise ValueError("O1_BAD_UNITS: each group of units must be a list")
        all_units = list(law_units) + list(case_units) + list(fact_units)
        packet = build_unit_packet(all_units, question)
        has_fact = any(unit["ladder"] == "FACT" for unit in all_units)
        _ensure_run_tables(conn)
        with conn:
            cursor = conn.execute(
                "INSERT INTO oracle_runs (case_id, packet_sha256, packet_text, has_fact_units, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (case_id, packet["packet_sha256"], packet["packet_text"], int(has_fact), datetime.now(timezone.utc).isoformat()),
            )
        run_id = cursor.lastrowid
    finally:
        conn.close()
    return {"run_id": run_id, "packet": packet}


# INST-O6-03: RUN_BY_ROLE
def run_packet_by_role(
    db_path: str,
    run_id: int,
    settings: dict,
    local_model_fn: Callable | None = None,
    approved_by_person: bool = False,
) -> dict:
    """Hand a stored packet to the route the settings name, without any network.

    Inputs: db_path; run_id from new_question_packet; settings, the
        load_oracle_runner_settings result (the run does not store its route);
        local_model_fn, a function from packet text to reply text (used only by
        "local_model"); approved_by_person, the person's yes for this run.
    Outputs: "no_ai": {"status": "PACKET_ONLY", "packet_text"}. "local_model":
        {"status": "REPLY_READY", "reply_text"}. "own_account_paste": a run with
        FACT units gives {"status": "CASE_FILE_STAYS"}; without approval
        {"status": "NEEDS_APPROVAL"}; with approval {"status": "PASTE_READY",
        "packet_text"}. Nothing here opens a network connection.
    Errors: O6_UNKNOWN_RUN, O6_NO_MODEL_FN, O6_BAD_SETTINGS (also a local model
        not marked as on the device, or a reply that is not text).
    """
    if (
        not isinstance(settings, dict)
        or settings.get("route") not in _RUNNER_ROUTES
        or not isinstance(settings.get("route"), str)
    ):
        raise ValueError("O6_BAD_SETTINGS: settings must come from load_oracle_runner_settings")
    route = settings["route"]
    if route == "local_model" and settings.get("local_model_is_on_device") is not True:
        raise ValueError("O6_BAD_SETTINGS: a local model must be marked as on the device")
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_run_tables(conn)
        run = _read_run(conn, run_id)
    finally:
        conn.close()
    if route == "no_ai":
        return {"status": "PACKET_ONLY", "packet_text": run["packet_text"]}
    if route == "local_model":
        if not callable(local_model_fn):
            raise ValueError("O6_NO_MODEL_FN: the local model route needs a function")
        reply = local_model_fn(run["packet_text"])
        if not isinstance(reply, str):
            raise ValueError("O6_BAD_SETTINGS: the local model must return text")
        return {"status": "REPLY_READY", "reply_text": reply}
    if run["has_fact_units"]:
        return {"status": "CASE_FILE_STAYS"}
    if approved_by_person is not True:
        return {"status": "NEEDS_APPROVAL"}
    return {"status": "PASTE_READY", "packet_text": run["packet_text"]}


# INST-O6-04: TAKE_THE_REPLY_BACK
def accept_reply_for_run(db_path: str, run_id: int, reply_text: str) -> dict:
    """Check the one reply that comes back for a run, and close the run.

    Inputs: db_path; run_id from new_question_packet; reply_text, the AI's reply.
    Outputs: the check_oracle_reply result ({"status", "reasons", "notice"})
        plus "run_id". One row goes into table oracle_run_replies (run_id unique,
        reply_sha256, status, reasons_json, received_at): the fingerprint and
        reason codes only, never the reply text.
    Errors: O6_UNKNOWN_RUN, O6_RUN_CLOSED (the run already has a reply), O6_BAD_TEXT.
    """
    if not isinstance(reply_text, str):
        raise ValueError("O6_BAD_TEXT: the reply must be text")
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_run_tables(conn)
        run = _read_run(conn, run_id)
        if conn.execute("SELECT 1 FROM oracle_run_replies WHERE run_id = ?", (run["run_id"],)).fetchone():
            raise ValueError("O6_RUN_CLOSED: this run already has a reply; a new question needs a new packet")
    finally:
        conn.close()
    parsed = parse_unit_packet(run["packet_text"])
    packet = {
        "status": "READY",
        "packet_text": run["packet_text"],
        "packet_sha256": run["packet_sha256"],
        "expected_unit_count": parsed["expected_unit_count"],
        "units": parsed["units"],
    }
    result = check_oracle_reply(db_path, packet, reply_text)
    stored = [{key: reason[key] for key in ("check", "reason", "id") if key in reason} for reason in result["reasons"]]
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            with conn:
                conn.execute(
                    "INSERT INTO oracle_run_replies (run_id, reply_sha256, status, reasons_json, received_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        run["run_id"],
                        hashlib.sha256(reply_text.encode("utf-8")).hexdigest(),
                        result["status"],
                        json.dumps(stored),
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
        except sqlite3.IntegrityError as error:
            raise ValueError("O6_RUN_CLOSED: this run already has a reply; a new question needs a new packet") from error
    finally:
        conn.close()
    return {**result, "run_id": run["run_id"]}


def _receipt_rules(rule_receipts: object) -> list:
    """Keep the receipt fields of each rule version used.

    Inputs: rule_receipts, the PICKED results from law_units_for_date.
    Outputs: list of {rule_id, version_label, in_force_from, in_force_to, key_date}.
    Errors: O6_BAD_RECEIPTS.
    """
    keys = ("rule_id", "version_label", "in_force_from", "in_force_to", "key_date")
    if not isinstance(rule_receipts, (list, tuple)) or any(
        not isinstance(item, dict) or any(key not in item for key in keys) for item in rule_receipts
    ):
        raise ValueError("O6_BAD_RECEIPTS: rule receipts must be the O2-04 receipts")
    return [{key: item[key] for key in keys} for item in rule_receipts]


def _receipt_cases(case_receipts: object) -> list:
    """Keep the citation and date of each case that was admitted.

    Inputs: case_receipts, the receipts from admit_case_law_units. A receipt
        that says the case was missing from the library or overruled is left out.
    Outputs: list of {citation, checked_on}.
    Errors: O6_BAD_RECEIPTS.
    """
    if not isinstance(case_receipts, (list, tuple)) or any(
        not isinstance(item, dict) or "citation" not in item or "checked_on" not in item for item in case_receipts
    ):
        raise ValueError("O6_BAD_RECEIPTS: case receipts must be the O5-05 receipts")
    return [
        {"citation": item["citation"], "checked_on": item["checked_on"]}
        for item in case_receipts
        if item.get("library_status", "FOUND") == "FOUND"
        and item.get("overruled_status", "NO_OVERRULING_RECORDED") == "NO_OVERRULING_RECORDED"
    ]


# INST-O6-05: ANSWER_WITH_ITS_RECEIPT
def build_answer_receipt(
    db_path: str,
    run_id: int,
    rule_receipts: list,
    case_receipts: list,
    reply_text: str | None = None,
) -> dict:
    """Show what an answer rests on, or show nothing when the reply failed.

    Inputs: db_path; run_id; rule_receipts (the O2-04 receipts); case_receipts
        (the O5-05 receipts); reply_text, the reply that O6-04 stored a
        fingerprint for (its SHA-256 must match).
    Outputs: ACCEPTED: {"status", "units_used": IDs quoted in the reply, "rules",
        "case_law", "gaps": each [CHECK] and [CONFLICT] marker, "notice"}. Any
        other reply status: only {"status", "reasons", "notice"}; the reply is
        never shown. A run with no reply and reply_text None gives the
        PACKET_ONLY receipt: every unit ID in the packet, the rules, the case
        law, and gaps [].
    Errors: O6_UNKNOWN_RUN, O6_NO_REPLY (reply_text given but no reply stored),
        O6_REPLY_MISMATCH (reply_text missing or not the stored reply),
        O6_BAD_RECEIPTS.
    """
    rules = _receipt_rules(rule_receipts)
    cases = _receipt_cases(case_receipts)
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_run_tables(conn)
        run = _read_run(conn, run_id)
        stored = conn.execute(
            "SELECT reply_sha256, status, reasons_json FROM oracle_run_replies WHERE run_id = ?", (run["run_id"],)
        ).fetchone()
    finally:
        conn.close()
    notice = core.LEGAL_INFORMATION_NOTICE
    if stored is None:
        if reply_text is not None:
            raise ValueError("O6_NO_REPLY: check the reply with accept_reply_for_run first")
        parsed = parse_unit_packet(run["packet_text"])
        return {
            "status": "PACKET_ONLY",
            "units_used": [unit["id"] for unit in parsed["units"]],
            "rules": rules,
            "case_law": cases,
            "gaps": [],
            "notice": notice,
        }
    if not isinstance(reply_text, str) or hashlib.sha256(reply_text.encode("utf-8")).hexdigest() != stored[0]:
        raise ValueError("O6_REPLY_MISMATCH: the reply is not the one stored for this run")
    if stored[1] != "ACCEPTED":
        return {"status": stored[1], "reasons": json.loads(stored[2]), "notice": notice}
    analysis, _ = _analysis_part(reply_text)
    units_used: list = []
    for _quote, inner in _cited_quotes(analysis):
        read = _read_citation(inner)
        if read and read[0] not in units_used:
            units_used.append(read[0])
    gaps = [match.group(0) for match in re.finditer(r"\[(?:CHECK|CONFLICT):[^\]]*\]", analysis)]
    return {"status": "ACCEPTED", "units_used": units_used, "rules": rules, "case_law": cases, "gaps": gaps, "notice": notice}
