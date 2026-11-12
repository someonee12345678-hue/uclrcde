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
