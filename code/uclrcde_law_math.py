"""Dated legal sources, table arithmetic and reviewed content for LC-1."""

from __future__ import annotations

import http.client
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, DecimalException, InvalidOperation, localcontext
from urllib.parse import quote as url_quote, urlsplit
from xml.etree import ElementTree

import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_source_registry as registry
import uclrcde_sources as sources


_OGL_NOTICE = "Contains information licensed under the Open Government Licence – Canada."
_TABLE_PATH = "/eng/regulations/SOR-97-175.xml"
_TABLE_LIMIT = 20_000_000
_CHILD_LABELS = {
    "one child": 1, "two children": 2, "three children": 3,
    "four children": 4, "five children": 5, "six or more children": 6,
}
_CHILD_HEADING = re.compile(r"\b(?:" + "|".join(_CHILD_LABELS) + r")\b")
_DOCTYPE = re.compile(r"""<!DOCTYPE(?:(?:"[^"]*"|'[^']*')|[^"'\[>])*(\[|>)""", re.I)
_TABLE_ROWS = """
CREATE TABLE IF NOT EXISTS child_support_table_rows (
    doc_id TEXT NOT NULL REFERENCES source_documents(doc_id),
    children INTEGER NOT NULL,
    income_from TEXT NOT NULL,
    income_to TEXT,
    basic_amount TEXT NOT NULL,
    percent TEXT NOT NULL,
    over_income TEXT NOT NULL,
    pit_date TEXT NOT NULL,
    in_force_from TEXT NOT NULL,
    current_to TEXT NOT NULL,
    PRIMARY KEY (doc_id, children, income_from)
)
"""


def _result(status, **fields):
    return {"status": status, **fields, "notice": core.LEGAL_INFORMATION_NOTICE}


def _refused(reason, **fields):
    return _result("REFUSED", reason=reason, **fields)


def _has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _fields(record, keys, label):
    if not isinstance(record, dict) or set(record) != keys:
        raise ValueError(f"{label} must contain exactly {', '.join(sorted(keys))}.")
    return record


def _federal_copies(conn, chapter, section_label):
    if not _has_table(conn, "official_law_provenance") or conn.execute(
        "SELECT 1 FROM official_law_provenance WHERE chapter = ? LIMIT 1", (chapter,)
    ).fetchone() is None:
        raise ValueError("This federal chapter is not locked.")
    if _has_table(conn, "law_section_dates"):
        join = "LEFT JOIN law_section_dates d ON d.doc_id = p.doc_id AND d.section_ref = p.section_label"
        dates = "d.in_force_from, d.in_force_to"
    else:
        join = ""
        dates = "NULL AS in_force_from, NULL AS in_force_to"
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        f"SELECT p.doc_id, p.consolidated_to, p.source_url, {dates} "
        f"FROM official_law_provenance p {join} WHERE p.chapter = ? AND p.section_label = ?",
        (chapter, section_label),
    ).fetchall()
    if not rows:
        raise ValueError("This section of the federal chapter is not locked.")
    return rows


def _dated_copy(copies, on_date):
    dated = sorted((row for row in copies if row["in_force_from"] is not None),
                   key=lambda row: (row["in_force_from"], row["consolidated_to"], row["doc_id"]))
    if not dated or on_date > max(row["consolidated_to"] for row in copies):
        return None
    earlier = [row for row in dated if row["in_force_from"] <= on_date]
    if not earlier:
        return None
    row = earlier[-1]
    if row["in_force_to"] is not None and on_date > row["in_force_to"]:
        return None
    has_later_version = len(earlier) < len(dated)
    return row if on_date <= row["consolidated_to"] or has_later_version else None


def federal_version_on(db_path, chapter, section_label, on_date):
    """Look up a federal section in the locked Act versions.

    Inputs: database path, chapter code, section label and an ISO date.
    Outputs: FOUND with the locked text and provenance, or NOT CHECKED with the Justice Laws link.
    Errors: REFUSED for a bad date, unknown chapter, unlocked section or broken seal.
    """
    try:
        chapter = sources._required_text(chapter, "chapter")
        section_label = sources._required_text(section_label, "section_label")
        sources._parse_date(on_date, "on_date")
        with closing(core.open_uclrcde_db(db_path)) as conn:
            copies = _federal_copies(conn, chapter, section_label)
            row = _dated_copy(copies, on_date)
            if row is None:
                return _result("NOT CHECKED", reason="The locked versions do not cover this date.",
                               source_url=f"https://laws-lois.justice.gc.ca/eng/acts/{url_quote(chapter, safe='')}/")
            document = core._verified_document(conn, row["doc_id"])
    except ValueError as error:
        return _refused(str(error))
    return _result("FOUND", **dict(row), text=document["raw_text"],
                   licence=sources.OPEN_GOVERNMENT_LICENCE_CANADA, required_notice=_OGL_NOTICE)


def _fetch_table_reply(url):
    endpoint = urlsplit(url)
    connection = http.client.HTTPSConnection if endpoint.scheme == "https" else http.client.HTTPConnection
    with closing(connection(endpoint.hostname, endpoint.port, timeout=20)) as conn:
        conn.request("GET", endpoint.path, headers={"Accept": "application/xml"})
        with closing(conn.getresponse()) as response:
            if response.status != 200:
                raise OSError(f"Justice Laws returned HTTP {response.status}.")
            length = response.length
            if length is not None and length > _TABLE_LIMIT:
                raise ValueError("The reply exceeds 20,000,000 bytes.")
            data = response.read(_TABLE_LIMIT)
            if length is not None and len(data) != length:
                raise ValueError("The source ended the reply before all declared bytes arrived.")
            if length is None and len(data) == _TABLE_LIMIT:
                raise ValueError("The reply could not be read within 20,000,000 bytes.")
            return data.decode("utf-8")


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _table_heading(group):
    text = []

    def before_body(node):
        if _tag(node) == "tbody":
            return node
        text.append(node.text or "")
        for child in node:
            body = before_body(child)
            if body is not None:
                return body
            text.append(child.tail or "")
        return None

    body = before_body(group)
    return " ".join(" ".join(text).split()), body


def _table_decimal(value):
    number = Decimal(value)
    if not number.is_finite() or number < 0:
        raise ValueError("Table values must be finite, non-negative numbers.")
    return number


def _band(row):
    cells = ["".join("".join(entry.itertext()).split()).translate(str.maketrans("", "", "$,%"))
             for entry in row if _tag(entry) == "entry"]
    if len(cells) != 5:
        raise ValueError("Each income band must have five cells.")
    lower, upper, basic, percent, over = cells
    return (_table_decimal(lower), _table_decimal(upper) if upper else None,
            _table_decimal(basic), _table_decimal(percent), _table_decimal(over))


def _table_bands(body):
    bands = sorted((_band(row) for row in body if _tag(row) == "row"), key=lambda row: row[0])
    if not bands:
        raise ValueError("A British Columbia table group has no income bands.")
    for index, band in enumerate(bands):
        lower, upper, basic = band[:3]
        if upper is not None and upper < lower:
            raise ValueError("An income band ends below its starting income.")
        if index:
            previous = bands[index - 1]
            if previous[1] is None or lower != previous[1] + 1:
                raise ValueError("The income bands have a gap or an overlap.")
            if basic < previous[2]:
                raise ValueError("Basic amounts go down as income rises.")
    return bands


def _schedule_table_groups(root):
    numbered = {}
    for schedule in root.iter():
        if _tag(schedule) != "Schedule":
            continue
        label = next((" ".join("".join(child.itertext()).split()) for child in schedule if _tag(child) == "Label"), "")
        match = re.fullmatch(r"(?:schedule\s+)?([ivxlcdm]+)", label, re.I)
        if match:
            numbered[schedule] = match[1].upper() == "I"

    stack = [(root, not numbered)]
    while stack:
        element, in_schedule_one = stack.pop()
        in_schedule_one = numbered.get(element, in_schedule_one)
        if _tag(element) == "TableGroup" and in_schedule_one:
            yield element
        stack.extend((child, in_schedule_one) for child in reversed(element))


def _parse_child_tables(text):
    if "<!entity" in text.lower() or any(match[1] == "[" for match in _DOCTYPE.finditer(text)):
        raise ValueError("XML entities and internal DOCTYPE subsets are refused.")
    root = ElementTree.fromstring(text)
    pit_date = root.get(sources._lims("pit-date"))
    current_to = root.get(sources._lims("current-date"))
    if sources._parse_date(pit_date, "pit-date") > sources._parse_date(current_to, "current-date"):
        raise ValueError("The schedule's in-force date is after its current-to date.")
    groups = {}
    for group in _schedule_table_groups(root):
        heading, body = _table_heading(group)
        heading = heading.casefold()
        if "province : british columbia" not in heading:
            continue
        labels = _CHILD_HEADING.findall(heading)
        if len(labels) != 1 or body is None or _CHILD_LABELS[labels[0]] in groups:
            raise ValueError("A British Columbia table group has an unclear or repeated heading, or no tbody.")
        groups[_CHILD_LABELS[labels[0]]] = _table_bands(body)
    if not groups:
        raise ValueError("No British Columbia child support schedule was found.")
    if len(groups) != 6:
        raise ValueError("A British Columbia table group is missing.")
    return pit_date, current_to, groups


def _record_child_rows(db_path, doc_id, pit_date, current_to, groups):
    rows = [(doc_id, children, *(str(value) if value is not None else None for value in row),
             pit_date, pit_date, current_to) for children, bands in sorted(groups.items()) for row in bands]
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        stored = conn.execute("SELECT source_type FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if stored != ("CONSOLIDATED_FEDERAL_REGULATION",):
            raise ValueError("The document ID is already assigned to a different source type.")
        conn.execute(_TABLE_ROWS)
        conn.executemany(
            "INSERT INTO child_support_table_rows (doc_id, children, income_from, income_to, basic_amount, "
            "percent, over_income, pit_date, in_force_from, current_to) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(doc_id, children, income_from) DO NOTHING", rows,
        )
    return len(rows)


def lock_child_support_tables(db_path, library_case_id, approved_by_person, base_url=sources.JUSTICE_LAWS_XML_BASE,
                              clock=time.time, sleep=time.sleep):
    """Lock a gated federal XML reply and record all six British Columbia table groups.

    Inputs: database, library matter, person approval, base URL, Unix clock and sleep callbacks.
    Outputs: LOCKED or ALREADY_LOCKED with the document ID, dates, row count and licence notice.
    Errors: the registry's refusal, REFUSED on request failure, or FORMAT_ERROR for invalid replies.
    """
    try:
        origin, problem = sources._allowed_base_url(base_url)
        if problem:
            return _refused(problem)
        today = datetime.fromtimestamp(clock(), timezone.utc).date().isoformat()
        with closing(core.open_uclrcde_db(db_path)) as conn:
            library_case_id = core._require_matter(conn, library_case_id)["matter_id"]
    except (TypeError, ValueError, OverflowError, OSError) as error:
        return _refused(str(error))
    gate = registry.gate_source_request(db_path, "justice-laws", "store_copy", approved_by_person, today, clock, sleep)
    if gate["status"] != "ALLOWED":
        return _result(**gate)
    if approved_by_person is not True:
        return _result("NEEDS_APPROVAL", reason="A person must approve this Justice Laws request.")

    fetched_from = origin + _TABLE_PATH
    try:
        text = _fetch_table_reply(fetched_from)
        with localcontext(prec=50):
            pit_date, current_to, groups = _parse_child_tables(text)
    except (ValueError, ElementTree.ParseError, DecimalException, RecursionError) as error:
        return _result("FORMAT_ERROR", reason=str(error))
    except (OSError, http.client.HTTPException) as error:
        return _refused(f"Justice Laws request failed: {type(error).__name__}.")

    doc_id = "FED-SOR-97-175-" + current_to
    try:
        locked = core.ingest_and_lock_legal_source_document(db_path, library_case_id, doc_id,
                                                           "SOR-97-175 Federal Child Support Guidelines", text,
                                                           "CONSOLIDATED_FEDERAL_REGULATION")
        count = _record_child_rows(db_path, doc_id, pit_date, current_to, groups)
    except ValueError as error:
        return _refused(str(error))
    except sqlite3.Error:
        return _refused("The validated federal tables could not be recorded.", doc_id=doc_id)
    return _result("ALREADY_LOCKED" if locked["already_locked"] else "LOCKED", doc_id=doc_id, row_count=count,
                   pit_date=pit_date, in_force_from=pit_date, current_to=current_to, fetched_from=fetched_from,
                   licence=sources.OPEN_GOVERNMENT_LICENCE_CANADA, required_notice=_OGL_NOTICE)


_PARENTS = ("parent_a", "parent_b")
_SUPPORT_FIELDS = {"on_date", "pattern", "incomes", "children"}
_SUPPORT_SECTIONS = {"one_home": 3, "split": 8, "shared": 9}
_SPOUSAL_GUIDE = "https://www.justice.gc.ca/eng/fl-df/spousal-epoux/ug_a1-gu_a1/index.html"
_CENT = Decimal("0.01")


class _UnavailableTable(ValueError):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def _amount(value, label):
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{label} must be a non-negative number.")
    number = Decimal(str(value)) if type(value) is float else Decimal(value)
    if not number.is_finite() or number < 0:
        raise ValueError(f"{label} must be a finite, non-negative number.")
    return number


def _support_inputs(request):
    required = _SUPPORT_FIELDS | ({"special_expenses"} if "special_expenses" in request else set())
    _fields(request, required, "request")
    pattern = request["pattern"]
    if not isinstance(pattern, str) or pattern not in _SUPPORT_SECTIONS:
        raise ValueError("Choose one_home, split or shared.")
    sources._parse_date(request["on_date"], "on_date")
    incomes = _fields(request["incomes"], set(_PARENTS), "incomes")
    incomes = {parent: _amount(incomes[parent], f"{parent} income") for parent in _PARENTS}
    children = _fields(request["children"], set(_PARENTS), "children")
    if any(type(value) is not int or value < 0 for value in children.values()) or not sum(children.values()):
        raise ValueError("Give each parent's whole number of children and at least one child in total.")
    if pattern == "one_home" and all(children.values()):
        raise ValueError("All children must live with one parent for one_home.")
    if pattern == "split" and not all(children.values()):
        raise ValueError("Each parent must have at least one child for split.")
    expenses = request.get("special_expenses", [])
    if not isinstance(expenses, list):
        raise ValueError("special_expenses must be a list.")
    return pattern, incomes, children, [_expense_values(item) for item in expenses]


def _expense_values(item):
    item = _fields(item, {"label", "annual_amount"}, "Each special expense")
    label = sources._required_text(item["label"], "expense label")
    return label, _amount(item["annual_amount"], "annual_amount")


def _support_rows(db_path, on_date):
    with closing(core.open_uclrcde_db(db_path)) as conn:
        if not _has_table(conn, "child_support_table_rows"):
            raise _UnavailableTable("No British Columbia child support table is locked.")
        conn.row_factory = sqlite3.Row
        version = conn.execute(
            "SELECT doc_id, pit_date, in_force_from, current_to FROM child_support_table_rows "
            "WHERE in_force_from <= ? ORDER BY in_force_from DESC, current_to DESC, doc_id DESC LIMIT 1",
            (on_date,),
        ).fetchone()
        if version is None:
            first = conn.execute("SELECT MIN(in_force_from) FROM child_support_table_rows").fetchone()[0]
            if first is None:
                raise _UnavailableTable("No British Columbia child support table is locked.")
            raise _UnavailableTable("Earlier tables applied on this date.", earliest_in_force_from=first)
        document = core._verified_document(conn, version["doc_id"])
        if document["source_type"] != "CONSOLIDATED_FEDERAL_REGULATION":
            raise _UnavailableTable("The selected table has no locked federal regulation source.")
        rows = conn.execute("SELECT * FROM child_support_table_rows WHERE doc_id = ?", (version["doc_id"],)).fetchall()
    return dict(version), [dict(row) for row in rows]


def _money(amount):
    return str(amount.quantize(_CENT, rounding=ROUND_HALF_UP))


def _monthly_amount(rows, income, children):
    group = [row for row in rows if row["children"] == min(children, 6)]
    for row in group:
        limit = row["income_to"]
        if Decimal(row["income_from"]) <= income and (limit is None or income <= Decimal(limit)):
            amount = Decimal(row["basic_amount"]) + Decimal(row["percent"]) / 100 * (income - Decimal(row["over_income"]))
            if amount < 0:
                raise _UnavailableTable("The locked row gives a negative amount for the entered income.")
            return amount.quantize(_CENT, rounding=ROUND_HALF_UP), row
    if not group:
        raise _UnavailableTable("The selected locked table has no group for this number of children.")
    lowest = min(Decimal(row["income_from"]) for row in group)
    if income < lowest:
        raise _UnavailableTable(f"The entered income is below the lowest table band, {lowest}.", lowest_band=str(lowest))
    raise _UnavailableTable("No band in the locked table covers the entered income.")


def _table_children(pattern, children):
    if pattern == "shared":
        return dict.fromkeys(_PARENTS, sum(children.values()))
    return {parent: children[other] for parent, other in zip(_PARENTS, reversed(_PARENTS)) if children[other] > 0}


def _annual_shares(expenses, incomes):
    total = sum(incomes.values())
    if expenses and not total:
        raise ValueError("Special expenses cannot be split by income when both incomes are zero.")
    return [{"label": label, "annual_amount": str(amount),
             "shares": {parent: _money(amount * income / total) for parent, income in incomes.items()}}
            for label, amount in expenses]


def child_support_estimate(db_path, request):
    """Calculate table amounts and proportionate expenses using supplied incomes.

    Inputs: database path and a request with on_date, pattern, incomes, children and optional special_expenses.
    Outputs: INFORMATION ONLY with monthly amounts, table evidence, section references and any annual shares.
    Errors: REFUSED for invalid inputs, or NOT CHECKED for spousal requests or unavailable table coverage.
    """
    if not isinstance(request, dict):
        return _refused("Give a child support request object.")
    pattern = request.get("pattern")
    if set(request) - (_SUPPORT_FIELDS | {"special_expenses"}) or (
        isinstance(pattern, str) and "spousal" in pattern.casefold()
    ):
        return _result("NOT CHECKED", reason="Unexpected fields or a request for spousal support.", source_url=_SPOUSAL_GUIDE)

    version = {}
    try:
        pattern, incomes, children, expenses = _support_inputs(request)
        version, rows = _support_rows(db_path, request["on_date"])
        with localcontext(prec=50):
            evidence = {parent: _monthly_amount(rows, incomes[parent], count)
                        for parent, count in _table_children(pattern, children).items()}
            amounts = {parent: amount for parent, (amount, _) in evidence.items()}
            difference = amounts.get("parent_a", Decimal(0)) - amounts.get("parent_b", Decimal(0))
            payment = _money(abs(difference))
            shares = _annual_shares(expenses, incomes)
    except _UnavailableTable as error:
        return _result("NOT CHECKED", reason=str(error), **version, **error.details)
    except (ValueError, DecimalException) as error:
        return _refused(str(error) if isinstance(error, ValueError) else "The entered values could not be calculated to cents.")

    sections = [_SUPPORT_SECTIONS[pattern]]
    high_income = any(value > 150_000 for value in incomes.values())
    if high_income:
        sections.append(4)
    if shares:
        sections.append(7)
    result = _result("INFORMATION ONLY", pattern=pattern, on_date=request["on_date"], **version,
                     sections=sorted(sections) + ["15 to 20"], legal_status="NOT CHECKED",
                     table_amounts={parent: str(amount) for parent, amount in amounts.items()},
                     table_rows={parent: row for parent, (_, row) in evidence.items()}, monthly_amount=payment,
                     pays="parent_a" if difference > 0 else "parent_b" if difference < 0 else None,
                     special_expenses=shares, required_notice=_OGL_NOTICE,
                     income_note="Income for support is set under sections 15 to 20. This calculation uses the entered income.")
    if pattern == "shared":
        result.update(label="STARTING POINT ONLY",
                      shared_note="Section 9 also weighs increased costs and each household's condition, means and needs.")
    if shares:
        result["special_expense_note"] = "Whether an expense qualifies under section 7 is for the court."
    if high_income:
        result["high_income_note"] = "The court may decide otherwise under section 4 when income is over $150,000."
    return result


_DEADLINE_KINDS = ("reply", "appeal", "limitation", "service")
_PERIOD_UNITS = ("days", "court_days", "months", "years")
_COUNTING_METHODS = ("calendar", "holidays_left_out", "clear_days")
_DEADLINE_FIELDS = ("deadline_id", "kind", "forum", "rule_citation", "doc_id", "quote", "trigger",
                    "period_value", "period_unit", "counting_method")
_DEADLINES = """
CREATE TABLE IF NOT EXISTS deadline_rules (
    deadline_id TEXT NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL, forum TEXT NOT NULL,
    rule_citation TEXT NOT NULL, doc_id TEXT NOT NULL REFERENCES source_documents(doc_id), quote TEXT NOT NULL,
    trigger TEXT NOT NULL, period_value INTEGER NOT NULL, period_unit TEXT NOT NULL, counting_method TEXT NOT NULL,
    written_by TEXT NOT NULL, PRIMARY KEY (deadline_id, version)
)
"""
_SIGNATURES = """
CREATE TABLE IF NOT EXISTS lc1_signatures (
    item_type TEXT NOT NULL, item_id TEXT NOT NULL, version INTEGER NOT NULL,
    signed_by TEXT NOT NULL, signed_on TEXT NOT NULL, PRIMARY KEY (item_type, item_id, version)
)
"""


def _signature(conn, item_type, item_id, version):
    if not _has_table(conn, "lc1_signatures"):
        return None
    return conn.execute("SELECT signed_by, signed_on FROM lc1_signatures WHERE item_type = ? AND item_id = ? AND version = ?",
                        (item_type, item_id, version)).fetchone()


def _signer(signed_by, signed_on):
    signer = _fields(signed_by, {"role", "name"}, "signed_by")
    if signer["role"] != "lawyer":
        raise ValueError("Only someone with the lawyer role may sign.")
    name = sources._required_text(signer["name"], "signer name")
    sources._parse_date(signed_on, "signed_on")
    return name


def _sign_item(conn, item_type, item_id, version, name, signed_on):
    conn.execute(_SIGNATURES)
    previous = _signature(conn, item_type, item_id, version)
    if previous is not None:
        if tuple(previous) != (name, signed_on):
            raise ValueError("This version already has a different recorded signature.")
        return
    conn.execute("INSERT INTO lc1_signatures (item_type, item_id, version, signed_by, signed_on) VALUES (?, ?, ?, ?, ?)",
                 (item_type, item_id, version, name, signed_on))


def _locked_quote(db_path, doc_id, quote):
    checked = sources.verify_quote_in_locked_document(db_path, doc_id, quote)
    if not checked["verified"]:
        raise ValueError("The quote was not found in the locked source.")
    return checked["original_text"]


def _deadline_entry(entry):
    _fields(entry, set(_DEADLINE_FIELDS), "entry")
    if type(entry["period_value"]) is not int or not 1 <= entry["period_value"] <= 365:
        raise ValueError("period_value must be a whole number from 1 to 365.")
    checked = {name: sources._required_text(value, name) if name != "period_value" else value
               for name, value in entry.items()}
    if checked["kind"] not in _DEADLINE_KINDS or checked["period_unit"] not in _PERIOD_UNITS:
        raise ValueError("Choose a supported deadline kind and period unit.")
    method, unit = checked["counting_method"], checked["period_unit"]
    if method not in _COUNTING_METHODS:
        raise ValueError("Choose calendar, holidays_left_out or clear_days.")
    if unit == "days" and method not in ("calendar", "clear_days") or unit == "court_days" and method != "holidays_left_out":
        raise ValueError("Use calendar or clear_days for days and holidays_left_out for court_days.")
    return checked


def record_deadline_rule(db_path, entry, written_by):
    """Record a new sourced deadline version awaiting a lawyer's sign-off.

    Inputs: database path, the deadline entry fields and the writer's name.
    Outputs: NOT CHECKED with the new version, citation, locked quote and counting fields.
    Errors: REFUSED for invalid fields or a quote the locked source does not support.
    """
    try:
        checked = _deadline_entry(entry)
        written_by = sources._required_text(written_by, "written_by")
        checked["quote"] = _locked_quote(db_path, checked["doc_id"], checked["quote"])
    except ValueError as error:
        return _refused(str(error))
    with closing(core.open_uclrcde_db(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(_DEADLINES)
        version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM deadline_rules WHERE deadline_id = ?",
                               (checked["deadline_id"],)).fetchone()[0]
        conn.execute(
            "INSERT INTO deadline_rules (deadline_id, kind, forum, rule_citation, doc_id, quote, trigger, "
            "period_value, period_unit, counting_method, version, written_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*(checked[key] for key in _DEADLINE_FIELDS), version, written_by),
        )
    return _result("NOT CHECKED", **checked, version=version, written_by=written_by)


def _deadline_version(conn, deadline_id, version=None):
    if not _has_table(conn, "deadline_rules"):
        raise ValueError("This deadline rule is not recorded.")
    conn.row_factory = sqlite3.Row
    query = "SELECT * FROM deadline_rules WHERE deadline_id = ?"
    if version is None:
        row = conn.execute(query + " ORDER BY version DESC LIMIT 1", (deadline_id,)).fetchone()
    else:
        row = conn.execute(query + " AND version = ?", (deadline_id, version)).fetchone()
    if row is None:
        raise ValueError("This deadline rule version is not recorded.")
    return dict(row)


def sign_deadline_rule(db_path, deadline_id, version, signed_by, signed_on):
    """Record a lawyer's signature for one deadline version.

    Inputs: database path, deadline ID, version, signer role and name, and ISO signature date.
    Outputs: SIGNED with the rule version and signature metadata.
    Errors: REFUSED when the version, signature fields or lawyer role cannot be accepted.
    """
    try:
        deadline_id = sources._required_text(deadline_id, "deadline_id")
        if type(version) is not int or not 1 <= version < 2**63:
            raise ValueError("version must be a positive whole number.")
        name = _signer(signed_by, signed_on)
        with closing(core.open_uclrcde_db(db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            _deadline_version(conn, deadline_id, version)
            _sign_item(conn, "deadline", deadline_id, version, name, signed_on)
    except ValueError as error:
        return _refused(str(error))
    return _result("SIGNED", deadline_id=deadline_id, version=version, signed_by=name, signed_on=signed_on)


def deadline_for(db_path, deadline_id, trigger_date, jurisdiction):
    """Count a listed deadline with the existing checked court-day table.

    Inputs: database path, deadline ID, ISO trigger date and jurisdiction.
    Outputs: date, citation, locked quote and sign-off status, or NOT COUNTED for months and years.
    Errors: REFUSED with no date for unknown rules, bad dates, missing evidence or missing court-day coverage.
    """
    try:
        deadline_id = sources._required_text(deadline_id, "deadline_id")
        sources._parse_date(trigger_date, "trigger_date")
        court_days._check_jurisdiction(jurisdiction)
        with closing(core.open_uclrcde_db(db_path)) as conn:
            rule = _deadline_version(conn, deadline_id)
            signature = _signature(conn, "deadline", deadline_id, rule["version"])
        rule["quote"] = _locked_quote(db_path, rule["doc_id"], rule["quote"])
    except ValueError as error:
        return _refused(str(error), date=None)

    rule_status = "SIGNED" if signature is not None else "NOT CHECKED"
    rule.update(rule_status=rule_status, label="SIGNED" if signature is not None else "NOT CHECKED — read the rule")
    if signature is not None:
        rule.update(signed_by=signature[0], signed_on=signature[1])
    if rule["period_unit"] in ("months", "years"):
        return _result("NOT COUNTED", **rule, date=None, reason="The catalogue does not count periods in months or years.")
    request = {"from_date": trigger_date, "days": rule["period_value"], "direction": "AFTER",
               "clear_days": rule["counting_method"] == "clear_days",
               "skip_holidays": rule["counting_method"] == "holidays_left_out", "office_act": True,
               "rule_ref": rule["rule_citation"]}
    try:
        counted = court_days.count_calendar_deadline(db_path, jurisdiction, request)
    except (ValueError, OverflowError) as error:
        return _refused(str(error), **rule, date=None)
    if counted["status"] == "NOT_CHECKED":
        return _refused(counted["reason"], **rule, date=None)
    return _result(rule_status, **rule, date=counted["last_day"], count=counted)


_SOURCE_FIELDS = ("source_repo", "commit", "path", "licence", "credit")
_GUIDE_FIELDS = ("title", "topic", "body", *_SOURCE_FIELDS)
_CONTENT_PATH = re.compile(r"(?:skills/bc-family-law/references/[^/\\]+\.md|evals/evals\.json)")
_GUIDES = """
CREATE TABLE IF NOT EXISTS practice_guides (
    guide_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, title TEXT NOT NULL, topic TEXT NOT NULL, body TEXT NOT NULL,
    source_repo TEXT NOT NULL, "commit" TEXT NOT NULL, path TEXT NOT NULL, licence TEXT NOT NULL, credit TEXT NOT NULL
)
"""
_CANDIDATES = """
CREATE TABLE IF NOT EXISTS gold_set_candidates (
    source_repo TEXT NOT NULL, "commit" TEXT NOT NULL, path TEXT NOT NULL, eval_id NOT NULL,
    licence TEXT NOT NULL, credit TEXT NOT NULL, prompt TEXT NOT NULL, expected_output TEXT NOT NULL, status TEXT NOT NULL,
    PRIMARY KEY (source_repo, "commit", path, eval_id)
)
"""


def _content_source(record):
    source = {key: sources._required_text(record[key], key) for key in _SOURCE_FIELDS}
    if source["licence"] != "MIT":
        raise ValueError("Only MIT-licensed original content may be imported.")
    if not _CONTENT_PATH.fullmatch(source["path"]):
        raise ValueError("Use an original top-level guide path or evals/evals.json.")
    return source


def import_practice_guide(db_path, guide):
    """Lock a guide with its original source credit and keep its body awaiting review.

    Inputs: database path and the title, topic, body, source repo, commit, path, licence and credit.
    Outputs: NOT CHECKED with the guide ID, title and SHA-256. Existing signatures stay recorded.
    Errors: REFUSED for unsupported sources, blank inputs or conflicting metadata for the same body.
    """
    try:
        _fields(guide, set(_GUIDE_FIELDS), "guide")
        checked = {key: sources._required_text(guide[key], key) for key in ("title", "topic", "body")}
        checked.update(_content_source(guide), body=guide["body"])
        guide_id = core._sha256_text(checked["body"])
        values = (guide_id, guide_id, *(checked[key] for key in _GUIDE_FIELDS))
        with closing(core.open_uclrcde_db(db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_GUIDES)
            old = conn.execute("SELECT * FROM practice_guides WHERE guide_id = ?", (guide_id,)).fetchone()
            if old is None:
                conn.execute(
                    'INSERT INTO practice_guides (guide_id, sha256, title, topic, body, source_repo, "commit", path, licence, credit) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', values,
                )
            elif old != values:
                raise ValueError("This guide body is already locked with different metadata.")
            signature = _signature(conn, "guide", guide_id, 1)
    except ValueError as error:
        return _refused(str(error))
    return _result("SIGNED" if signature is not None else "NOT CHECKED", guide_id=guide_id, sha256=guide_id, title=checked["title"])


def sign_practice_guide(db_path, guide_id, signed_by, signed_on):
    """Record a lawyer's signature for one locked guide body.

    Inputs: database path, guide ID, signer role and name, and ISO signature date.
    Outputs: SIGNED with the guide ID and signature metadata.
    Errors: REFUSED for an unknown guide, broken seal or invalid signer or date.
    """
    try:
        guide_id = sources._required_text(guide_id, "guide_id")
        name = _signer(signed_by, signed_on)
        with closing(core.open_uclrcde_db(db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            guide = conn.execute("SELECT body, sha256 FROM practice_guides WHERE guide_id = ?", (guide_id,)).fetchone() \
                if _has_table(conn, "practice_guides") else None
            if guide is None or core._sha256_text(guide[0]) != guide_id or guide[1] != guide_id:
                raise ValueError("No sealed practice guide has this ID.")
            _sign_item(conn, "guide", guide_id, 1, name, signed_on)
    except ValueError as error:
        return _refused(str(error))
    return _result("SIGNED", guide_id=guide_id, signed_by=name, signed_on=signed_on)


def practice_guides_for(db_path, topic):
    """List guides for one topic, releasing only signed and sealed bodies.

    Inputs: database path and a topic name.
    Outputs: signed guides with credit and a list of unchecked titles.
    Errors: REFUSED for an invalid topic.
    """
    try:
        topic = sources._required_text(topic, "topic")
    except ValueError as error:
        return _refused(str(error))
    signed, unsigned = [], []
    with closing(core.open_uclrcde_db(db_path)) as conn:
        if _has_table(conn, "practice_guides"):
            conn.row_factory = sqlite3.Row
            for row in conn.execute("SELECT * FROM practice_guides WHERE topic = ? ORDER BY title, guide_id", (topic,)):
                guide = dict(row)
                sig = _signature(conn, "guide", guide["guide_id"], 1)
                if sig is not None and guide["sha256"] == guide["guide_id"] == core._sha256_text(guide["body"]):
                    signed.append(dict(guide, status="SIGNED", signed_by=sig[0], signed_on=sig[1]))
                else:
                    unsigned.append(guide["title"])
    return _result("OK", topic=topic, guides=signed, unsigned=unsigned, unsigned_status="NOT CHECKED")


def _eval_values(evals_json):
    if not isinstance(evals_json, str):
        raise ValueError("Give the evals as JSON text.")
    package = _fields(json.loads(evals_json), {"evals"}, "evals JSON")
    if not isinstance(package["evals"], list):
        raise ValueError("evals must be a list.")
    items, seen = [], set()
    for item in package["evals"]:
        _fields(item, {"id", "prompt", "expected_output"}, "Each eval")
        eval_id = item["id"]
        valid_id = isinstance(eval_id, str) and eval_id.strip() or type(eval_id) is int and -(2**63) <= eval_id < 2**63
        if not valid_id or eval_id in seen:
            raise ValueError("Each eval needs a distinct non-empty text ID or whole number ID.")
        seen.add(eval_id)
        sources._required_text(item["prompt"], "prompt")
        sources._required_text(item["expected_output"], "expected_output")
        items.append((eval_id, item["prompt"], item["expected_output"]))
    return items


def import_skill_evals(db_path, evals_json, source):
    """Record attributed eval candidates in the separate, unscored candidate table.

    Inputs: database path, JSON text with an evals list, and the five source credit fields.
    Outputs: CANDIDATE with the imported IDs and counts.
    Errors: REFUSED for invalid JSON items, unsupported source metadata or conflicting IDs.
    """
    try:
        checked = _content_source(_fields(source, set(_SOURCE_FIELDS), "source"))
        items = _eval_values(evals_json)
        identity = (checked["source_repo"], checked["commit"], checked["path"])
        added = 0
        with closing(core.open_uclrcde_db(db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_CANDIDATES)
            for eval_id, prompt, expected in items:
                existing = conn.execute(
                    'SELECT licence, credit, prompt, expected_output FROM gold_set_candidates '
                    'WHERE source_repo = ? AND "commit" = ? AND path = ? AND eval_id = ?', (*identity, eval_id),
                ).fetchone()
                details = (checked["licence"], checked["credit"], prompt, expected)
                if existing is not None:
                    if existing != details:
                        raise ValueError("An eval ID is already recorded with different content or credit.")
                    continue
                conn.execute(
                    'INSERT INTO gold_set_candidates (source_repo, "commit", path, eval_id, licence, credit, prompt, '
                    'expected_output, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (*identity, eval_id, *details, "CANDIDATE"),
                )
                added += 1
    except (ValueError, RecursionError) as error:
        return _refused(str(error))
    return _result("CANDIDATE", eval_ids=[item[0] for item in items], candidate_count=len(items), added_count=added)
