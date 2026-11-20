"""BC court days: a checked court-day table and deadline counts (Batch CD-1, COURT-DAYS-1).

The module carries the closed days of the BC court registries for 2026 and 2027
as public facts, each with its official page, keeps them in the engine's own
database (add-only), builds the VERIFIED court-day table that the procedure
checker accepts, and counts last days from it. Every count is information only.

Inputs: a database path, a jurisdiction code and the data or requests named in each function.
Outputs: plain dicts. Nothing is written to a file and no AI model is used.
Errors: ValueError whose message starts with a CD_ code; PE_ errors from the
procedure checker pass through unchanged.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import uclrcde_core as core
import uclrcde_procedure as procedure

OFFICIAL_HOSTS = (
    "www2.gov.bc.ca", "www.bclaws.gov.bc.ca", "free.bcpublications.ca",
    "provincialcourt.bc.ca", "justice.gov.bc.ca", "www.bccourts.ca",
)

BC_COURT_DAY_CHECK = {
    "jurisdiction": "BC",
    "checked_by": "CLAUDE",
    "checked_on": "2026-11-19",
    "how": "Each row was read on the official pages linked in it by the W3 research run (Claude); not checked by a lawyer.",
    "years_complete": [2026, 2027],
}

_ESA = "https://www2.gov.bc.ca/gov/content/employment-business/employment-standards-advice/employment-standards/statutory-holidays"
_DH = "https://www2.gov.bc.ca/gov/content/health/practitioner-professional-resources/msp/claim-submission-payment/designated-holidays-and-close-off-dates"
_REG = "https://www2.gov.bc.ca/gov/content/justice/courthouse-services/courthouse-roles/court-registry-services"
_IA = "https://free.bcpublications.ca/civix/document/id/complete/statreg/96238_01"
_PS = "https://www2.gov.bc.ca/gov/content/careers-myhr/all-employees/leave-time-off/statutory-holidays"
_SOURCE_KEYS = {"ESA": _ESA, "DH": _DH, "REG": _REG, "IA": _IA, "PS": _PS}

_ROW_KEYS = {"date", "weekday", "office_closed", "s29_holiday", "reason", "date_source", "sources", "read_on"}
_CHECK_KEYS = {"jurisdiction", "checked_by", "checked_on", "how", "years_complete"}
_REQUEST_KEYS = {"from_date", "days", "direction", "clear_days", "skip_holidays", "office_act", "rule_ref"}
_DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}")
_LETTERS = re.compile(r"[A-Za-z]{1,8}")
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

_TABLE_SCHEMAS = (
    "CREATE TABLE IF NOT EXISTS cd_court_days("
    "row_id INTEGER PRIMARY KEY, jurisdiction TEXT NOT NULL, day TEXT NOT NULL, row_json TEXT NOT NULL, "
    "row_sha256 TEXT NOT NULL, checked_by TEXT NOT NULL, checked_on TEXT NOT NULL, recorded_at TEXT NOT NULL, "
    "UNIQUE(jurisdiction, day, row_sha256))",
    "CREATE TABLE IF NOT EXISTS cd_year_checks("
    "check_id INTEGER PRIMARY KEY, jurisdiction TEXT NOT NULL, year INTEGER NOT NULL, complete INTEGER NOT NULL, "
    "checked_by TEXT NOT NULL, checked_on TEXT NOT NULL, how TEXT NOT NULL, recorded_at TEXT NOT NULL, "
    "UNIQUE(jurisdiction, year, checked_by, checked_on))",
)

# (date, weekday, office_closed, s29_holiday, reason, date_source, source keys), as read by the W3 research run.
_ROW_SOURCE = (
    ("2026-01-01", "Thu", "YES", "YES", "New Year's Day", "PAGE", "ESA REG IA"),
    ("2026-02-16", "Mon", "YES", "YES", "Family Day", "PAGE", "ESA DH REG IA"),
    ("2026-04-03", "Fri", "YES", "YES", "Good Friday", "PAGE", "ESA DH REG IA"),
    ("2026-04-06", "Mon", "YES", "YES", "Easter Monday", "PAGE", "DH REG IA"),
    ("2026-05-18", "Mon", "YES", "YES", "Victoria Day", "PAGE", "ESA DH REG IA"),
    ("2026-07-01", "Wed", "YES", "YES", "Canada Day", "PAGE", "ESA DH REG IA"),
    ("2026-08-03", "Mon", "YES", "YES", "B.C. Day", "PAGE", "ESA DH REG IA"),
    ("2026-09-07", "Mon", "YES", "YES", "Labour Day", "PAGE", "ESA DH REG IA"),
    ("2026-09-30", "Wed", "YES", "YES", "National Day for Truth and Reconciliation", "PAGE", "ESA DH REG IA"),
    ("2026-10-12", "Mon", "YES", "UNCERTAIN",
     "Thanksgiving Day (a statutory holiday on ESA; not named in s.29(a)–(c); s.29(d) not read in full)",
     "PAGE", "ESA DH REG"),
    ("2026-11-11", "Wed", "YES", "YES", "Remembrance Day", "PAGE", "ESA DH REG IA"),
    ("2026-12-25", "Fri", "YES", "YES", "Christmas Day", "PAGE", "ESA DH REG IA"),
    ("2026-12-26", "Sat", "YES", "YES", 'Boxing Day, "December 26" in s.29(c); a Saturday', "PAGE", "IA REG"),
    ("2026-12-28", "Mon", "UNCERTAIN", "NO",
     "Boxing Day as the BC Public Service observes it; the registry page names Boxing Day without a date",
     "PAGE", "DH PS REG"),
    ("2027-01-01", "Fri", "YES", "YES", "New Year's Day", "PAGE", "ESA REG IA"),
    ("2027-02-15", "Mon", "YES", "YES", "Family Day", "PAGE", "ESA REG IA"),
    ("2027-03-26", "Fri", "YES", "YES", "Good Friday", "PAGE", "ESA REG IA"),
    ("2027-03-29", "Mon", "YES", "YES",
     "Easter Monday (named in s.29(a) and on the registry page; date by the Gregorian Easter rule, CD-1-01)",
     "COMPUTED", "REG IA"),
    ("2027-05-24", "Mon", "YES", "YES", "Victoria Day", "PAGE", "ESA REG IA"),
    ("2027-07-01", "Thu", "YES", "YES", "Canada Day", "PAGE", "ESA REG IA"),
    ("2027-08-02", "Mon", "YES", "YES", "B.C. Day", "PAGE", "ESA REG IA"),
    ("2027-09-06", "Mon", "YES", "YES", "Labour Day", "PAGE", "ESA REG IA"),
    ("2027-09-30", "Thu", "YES", "YES", "National Day for Truth and Reconciliation", "PAGE", "ESA REG IA"),
    ("2027-10-11", "Mon", "YES", "UNCERTAIN", "Thanksgiving Day (as 2026)", "PAGE", "ESA REG"),
    ("2027-11-11", "Thu", "YES", "YES", "Remembrance Day", "PAGE", "ESA REG IA"),
    ("2027-12-25", "Sat", "YES", "YES", "Christmas Day; a Saturday", "PAGE", "ESA IA"),
    ("2027-12-26", "Sun", "YES", "YES", 'Boxing Day, "December 26" in s.29(c); a Sunday', "PAGE", "IA"),
    ("2027-12-27", "Mon", "UNCERTAIN", "NO",
     "possible in-lieu day for Christmas Day 2027; the 2027 designated-holidays table is not published yet",
     "PAGE", "DH PS"),
    ("2027-12-28", "Tue", "UNCERTAIN", "NO",
     "possible in-lieu day for Boxing Day 2027; as above", "PAGE", "DH PS"),
)

BC_COURT_DAY_ROWS = tuple(
    {
        "date": day, "weekday": weekday, "office_closed": closed, "s29_holiday": s29, "reason": reason,
        "date_source": date_source, "sources": [_SOURCE_KEYS[key] for key in keys.split()], "read_on": "2026-11-19",
    }
    for day, weekday, closed, s29, reason, date_source, keys in _ROW_SOURCE
)


class _OutsideTable(Exception):
    """Raised inside a count when a day falls outside the checked table. Inputs: none. Outputs: none. Errors: none."""


def _bad(code: str, detail: str) -> ValueError:
    """Build the ValueError for a CD_ code. Inputs: code and detail. Outputs: the error."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Canonical JSON text. Inputs: a JSON value. Outputs: text."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _is_whole(value: object) -> bool:
    """True for a whole number that is not a bool. Inputs: any value. Outputs: a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_text(value: object, low: int, high: int) -> bool:
    """True for text of low to high characters. Inputs: value and limits. Outputs: a bool."""
    return isinstance(value, str) and low <= len(value) <= high


def _real_date(value: object) -> date | None:
    """Read YYYY-MM-DD text as a real date. Inputs: any value. Outputs: a date or None."""
    if not isinstance(value, str) or not _DATE_TEXT.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _today() -> date:
    """Today's date in UTC. Inputs: none. Outputs: a date."""
    return datetime.now(timezone.utc).date()


def _now_text() -> str:
    """The current UTC time as ISO text. Inputs: none. Outputs: text."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _plus_three_years(start: date) -> date:
    """The date three calendar years after start. Inputs: a date. Outputs: a date."""
    try:
        return start.replace(year=start.year + 3)
    except ValueError:
        return start.replace(year=start.year + 3, day=28)


def _check_jurisdiction(jurisdiction: object) -> str:
    """Check a jurisdiction code. Inputs: the value. Outputs: the code. Errors: CD_BAD_JURISDICTION."""
    if not isinstance(jurisdiction, str) or jurisdiction not in core.SUPPORTED_JURISDICTIONS:
        raise _bad("CD_BAD_JURISDICTION", "the jurisdiction must be one of the supported jurisdiction codes")
    return jurisdiction


def _ensure_tables(conn) -> None:
    """Create the two add-only tables if they are missing. Inputs: an open connection. Outputs: none."""
    with conn:
        for schema in _TABLE_SCHEMAS:
            conn.execute(schema)


def _current_rows(conn, jurisdiction: str) -> dict[str, dict]:
    """The newest recorded row of each day. Inputs: a connection and a jurisdiction. Outputs: {day: row}."""
    current: dict[str, dict] = {}
    cursor = conn.execute(
        "SELECT day, row_json FROM cd_court_days WHERE jurisdiction = ? ORDER BY row_id", (jurisdiction,)
    )
    for day, row_json in cursor.fetchall():
        current[day] = json.loads(row_json)
    return current


def _rows_between(db_path: str, jurisdiction: str, start: date, end: date) -> dict[date, dict]:
    """Current rows whose day is inside a cover. Inputs: db_path, jurisdiction, two dates. Outputs: {date: row}."""
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_tables(conn)
        current = _current_rows(conn, jurisdiction)
    finally:
        conn.close()
    inside: dict[date, dict] = {}
    for day, row in current.items():
        parsed = _real_date(day)
        if parsed is not None and start <= parsed <= end:
            inside[parsed] = row
    return inside


def easter_monday(year: int) -> str:
    """Easter Monday of a year by the Gregorian Easter rule (Meeus/Jones/Butcher).

    Inputs: year, a whole number from 1900 to 2199.
    Outputs: the date as YYYY-MM-DD.
    Errors: CD_BAD_YEAR.
    """
    if not _is_whole(year) or not 1900 <= year <= 2199:
        raise _bad("CD_BAD_YEAR", "the year must be a whole number from 1900 to 2199")
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month = (h + el - 7 * m + 114) // 31
    day = (h + el - 7 * m + 114) % 31 + 1
    return (date(year, month, day) + timedelta(days=1)).isoformat()


def _check_row(row: object) -> dict:
    """Check one court-day row. Inputs: the value. Outputs: a copy. Errors: CD_BAD_ROWS."""
    if not isinstance(row, dict) or set(row) != _ROW_KEYS:
        raise _bad("CD_BAD_ROWS", "a row must have exactly the eight keys date, weekday, office_closed, s29_holiday, reason, date_source, sources and read_on")
    label = repr(row["date"])

    def refuse(field: str, why: str) -> ValueError:
        """Build the refusal for one field. Inputs: field and reason. Outputs: the error."""
        return _bad("CD_BAD_ROWS", f"row {label}: field {field}: {why}")

    day = _real_date(row["date"])
    if day is None:
        raise refuse("date", "must be a real date written YYYY-MM-DD")
    if row["weekday"] != _WEEKDAYS[day.weekday()]:
        raise refuse("weekday", f"must be {_WEEKDAYS[day.weekday()]}")
    if row["office_closed"] not in ("YES", "NO", "UNCERTAIN"):
        raise refuse("office_closed", "must be YES, NO or UNCERTAIN")
    if row["s29_holiday"] not in ("YES", "NO", "UNCERTAIN"):
        raise refuse("s29_holiday", "must be YES, NO or UNCERTAIN")
    if not _is_text(row["reason"], 1, 200):
        raise refuse("reason", "must be 1 to 200 characters")
    if row["date_source"] not in ("PAGE", "COMPUTED"):
        raise refuse("date_source", "must be PAGE or COMPUTED")
    if row["date_source"] == "COMPUTED":
        monday = date.fromisoformat(easter_monday(day.year)) if 1900 <= day.year <= 2199 else None
        easter_ok = row["reason"].startswith("Easter Monday") and day == monday
        friday_ok = row["reason"].startswith("Good Friday") and monday is not None and day == monday - timedelta(days=3)
        if not (easter_ok or friday_ok):
            raise refuse("date_source", "COMPUTED is only allowed for Easter Monday or Good Friday that match the Easter rule")
    sources = row["sources"]
    if not isinstance(sources, list) or not 1 <= len(sources) <= 5 or len(set(map(str, sources))) != len(sources):
        raise refuse("sources", "must be a list of 1 to 5 distinct addresses")
    for address in sources:
        parts = urlsplit(address) if isinstance(address, str) else None
        if parts is None or parts.scheme != "https" or parts.hostname not in OFFICIAL_HOSTS or parts.netloc != parts.hostname:
            raise refuse("sources", "every address must be https on an official host")
    read_on = _real_date(row["read_on"])
    if read_on is None or read_on > _today():
        raise refuse("read_on", "must be a real date no later than today")
    return copy.deepcopy(row)


def check_court_day_rows(rows: list) -> dict:
    """Check a list of court-day rows against the row shape and the Easter rule.

    Inputs: rows, a list of row dicts (see BC_COURT_DAY_ROWS).
    Outputs: {"status": "OK", "rows": copies in date order, "years": sorted years,
    "uncertain": [{"date", "reason"}] for rows whose office_closed is UNCERTAIN}.
    Errors: CD_BAD_ROWS naming the row's date and the field.
    """
    if not isinstance(rows, list) or not rows:
        raise _bad("CD_BAD_ROWS", "rows must be a list with at least one row")
    checked: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        good = _check_row(row)
        if good["date"] in seen:
            raise _bad("CD_BAD_ROWS", f"row {good['date']!r}: field date: the date is listed twice")
        seen.add(good["date"])
        checked.append(good)
    checked.sort(key=lambda item: item["date"])
    return {
        "status": "OK",
        "rows": checked,
        "years": sorted({int(item["date"][:4]) for item in checked}),
        "uncertain": [
            {"date": item["date"], "reason": item["reason"]} for item in checked if item["office_closed"] == "UNCERTAIN"
        ],
    }


def _check_check(check: object, jurisdiction: str, years: list[int]) -> dict:
    """Check the year-check record. Inputs: the value, the jurisdiction and the rows' years. Errors: CD_BAD_CHECK."""
    if not isinstance(check, dict) or set(check) != _CHECK_KEYS:
        raise _bad("CD_BAD_CHECK", "a check must have exactly jurisdiction, checked_by, checked_on, how and years_complete")
    if check["jurisdiction"] != jurisdiction:
        raise _bad("CD_BAD_CHECK", "the check names another jurisdiction")
    if not isinstance(check["checked_by"], str) or not _LETTERS.fullmatch(check["checked_by"]):
        raise _bad("CD_BAD_CHECK", "checked_by must be 1 to 8 letters")
    checked_on = _real_date(check["checked_on"])
    if checked_on is None or checked_on > _today():
        raise _bad("CD_BAD_CHECK", "checked_on must be a real date no later than today")
    if not _is_text(check["how"], 1, 300):
        raise _bad("CD_BAD_CHECK", "how must be 1 to 300 characters")
    complete = check["years_complete"]
    if not isinstance(complete, list) or any(not _is_whole(year) for year in complete) or len(set(complete)) != len(complete):
        raise _bad("CD_BAD_CHECK", "years_complete must be a list of distinct whole numbers")
    if any(year not in years for year in complete):
        raise _bad("CD_BAD_CHECK", "years_complete may only name years that the rows cover")
    return check


def record_court_days(db_path: str, jurisdiction: str, rows: list, check: dict) -> dict:
    """Keep court-day rows and year checks in the database; nothing is ever overwritten.

    Inputs: db_path; jurisdiction; rows as in check_court_day_rows; check shaped like BC_COURT_DAY_CHECK.
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "added_days": dates with no earlier row,
    "changed_days": dates whose current row was replaced, "years": [{"year", "complete"}]}.
    Errors: CD_BAD_JURISDICTION, CD_BAD_ROWS, CD_BAD_CHECK.
    """
    _check_jurisdiction(jurisdiction)
    checked_rows = check_court_day_rows(rows)
    check = _check_check(check, jurisdiction, checked_rows["years"])
    years = [{"year": year, "complete": 1 if year in check["years_complete"] else 0} for year in checked_rows["years"]]
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_tables(conn)
        current = _current_rows(conn, jurisdiction)
        old_hashes = {
            (day, sha) for day, sha in conn.execute(
                "SELECT day, row_sha256 FROM cd_court_days WHERE jurisdiction = ?", (jurisdiction,)
            ).fetchall()
        }
        new_rows, added, changed = [], [], []
        for row in checked_rows["rows"]:
            text = _canonical(row)
            sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            before = current.get(row["date"])
            if before is not None and _canonical(before) == text:
                continue
            if (row["date"], sha) in old_hashes:
                raise _bad("CD_BAD_ROWS", f"row {row['date']!r}: field date: this exact row was recorded before and then corrected; record a new corrected row instead")
            new_rows.append((row["date"], text, sha))
            (added if before is None else changed).append(row["date"])
        new_checks = []
        for item in years:
            same_key = conn.execute(
                "SELECT complete FROM cd_year_checks WHERE jurisdiction = ? AND year = ? AND checked_by = ? AND checked_on = ?",
                (jurisdiction, item["year"], check["checked_by"], check["checked_on"]),
            ).fetchone()
            if same_key is None:
                new_checks.append(item)
            elif same_key[0] != item["complete"]:
                raise _bad("CD_BAD_CHECK", f"a check by {check['checked_by']} on {check['checked_on']} for {item['year']} is already recorded; use a new date or initials to change it")
        recorded_at = _now_text()
        with conn:
            for day, text, sha in new_rows:
                conn.execute(
                    "INSERT INTO cd_court_days (jurisdiction, day, row_json, row_sha256, checked_by, checked_on, recorded_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (jurisdiction, day, text, sha, check["checked_by"], check["checked_on"], recorded_at),
                )
            for item in new_checks:
                conn.execute(
                    "INSERT INTO cd_year_checks (jurisdiction, year, complete, checked_by, checked_on, how, recorded_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (jurisdiction, item["year"], item["complete"], check["checked_by"], check["checked_on"], check["how"], recorded_at),
                )
    finally:
        conn.close()
    status = "RECORDED" if new_rows or new_checks else "ALREADY_RECORDED"
    return {"status": status, "added_days": added, "changed_days": changed, "years": years}


def _year_list_text(years: list[int]) -> str:
    """Years as text for a message. Inputs: years. Outputs: text such as '2027, 2028'."""
    return ", ".join(str(year) for year in years)


def build_court_day_table(db_path: str, jurisdiction: str, covers_from: str, covers_to: str) -> dict:
    """Build the VERIFIED court-day table that the procedure checker accepts, or say it is a DRAFT.

    Inputs: db_path; jurisdiction; covers_from and covers_to, real dates in order, at most three years apart.
    Outputs: DRAFT: {"status": "DRAFT", "table": None, "missing_years", "reason"}. VERIFIED: {"status",
    "table" (the nine fields of the procedure checker), "uncertain_dates", "holidays", "uncertain_holidays",
    "sources", "check_line", "notice"}.
    Errors: CD_BAD_JURISDICTION, CD_BAD_COVER.
    """
    _check_jurisdiction(jurisdiction)
    start, end = _real_date(covers_from), _real_date(covers_to)
    if start is None or end is None or end < start or end > _plus_three_years(start):
        raise _bad("CD_BAD_COVER", "covers_from and covers_to must be real dates in order, at most three years apart")
    conn = core.open_uclrcde_db(db_path)
    try:
        _ensure_tables(conn)
        newest: list[tuple] = []
        missing: list[int] = []
        for year in range(start.year, end.year + 1):
            found = conn.execute(
                "SELECT check_id, complete, checked_by, checked_on FROM cd_year_checks "
                "WHERE jurisdiction = ? AND year = ? ORDER BY check_id DESC LIMIT 1", (jurisdiction, year),
            ).fetchone()
            if found is None or found[1] != 1:
                missing.append(year)
            else:
                newest.append(found)
        current = _current_rows(conn, jurisdiction)
    finally:
        conn.close()
    if missing:
        return {
            "status": "DRAFT", "table": None, "missing_years": missing,
            "reason": f"no complete check for {_year_list_text(missing)}; no date is counted",
        }
    verified_by = max(newest)[2]
    verified_on = min(item[3] for item in newest)
    inside = sorted(
        (day, row) for day, row in current.items()
        if (parsed := _real_date(day)) is not None and start <= parsed <= end
    )
    table = {
        "status": "VERIFIED",
        "jurisdiction": jurisdiction,
        "source": f"{jurisdiction} registry closed days {covers_from} to {covers_to} (table cd_court_days)"[:200],
        "verified_by": verified_by,
        "verified_on": verified_on,
        "covers_from": covers_from,
        "covers_to": covers_to,
        "closed_weekdays": [5, 6],
        "closed_dates": [day for day, row in inside if row["office_closed"] == "YES"],
    }
    return {
        "status": "VERIFIED",
        "table": table,
        "uncertain_dates": [{"date": day, "reason": row["reason"]} for day, row in inside if row["office_closed"] == "UNCERTAIN"],
        "holidays": [day for day, row in inside if row["s29_holiday"] == "YES"],
        "uncertain_holidays": [day for day, row in inside if row["s29_holiday"] == "UNCERTAIN"],
        "sources": sorted({address for _, row in inside for address in row["sources"]}),
        "check_line": f"Court days checked by {verified_by} on {verified_on} against the official pages linked; not checked by a lawyer.",
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def _check_request(request: object) -> dict:
    """Check a deadline request. Inputs: the value. Outputs: the request. Errors: CD_BAD_REQUEST."""
    if not isinstance(request, dict) or set(request) != _REQUEST_KEYS:
        raise _bad("CD_BAD_REQUEST", "a request must have exactly from_date, days, direction, clear_days, skip_holidays, office_act and rule_ref")
    from_date = _real_date(request["from_date"])
    if from_date is None or not 1900 <= from_date.year <= 2199:
        raise _bad("CD_BAD_REQUEST", "from_date must be a real date from 1900 to 2199 written YYYY-MM-DD")
    if not _is_whole(request["days"]) or not 1 <= request["days"] <= 365:
        raise _bad("CD_BAD_REQUEST", "days must be a whole number from 1 to 365")
    if request["direction"] not in ("AFTER", "BEFORE"):
        raise _bad("CD_BAD_REQUEST", "direction must be AFTER or BEFORE")
    for name in ("clear_days", "skip_holidays", "office_act"):
        if not isinstance(request[name], bool):
            raise _bad("CD_BAD_REQUEST", f"{name} must be true or false")
    if request["clear_days"] and request["skip_holidays"]:
        raise _bad("CD_BAD_REQUEST", "clear_days and skip_holidays cannot both be true")
    if not _is_text(request["rule_ref"], 1, 120):
        raise _bad("CD_BAD_REQUEST", "rule_ref must be 1 to 120 characters")
    return request


class _Calendar:
    """Answers 'is this day a holiday or closed?' for one reading of the uncertain days."""

    def __init__(self, rows: dict[date, dict], start: date, end: date, uncertain_is_closed: bool, used: dict[str, str]) -> None:
        """Set up a calendar. Inputs: rows, cover dates, how uncertain days count, a dict that collects used uncertain days. Outputs: none."""
        self._rows, self._start, self._end = rows, start, end
        self._closed_reading, self._used = uncertain_is_closed, used

    def _row(self, day: date) -> dict | None:
        """The row of a day, or a refusal outside the table. Inputs: a date. Errors: _OutsideTable."""
        if not self._start <= day <= self._end:
            raise _OutsideTable()
        return self._rows.get(day)

    def _answer(self, day: date, field: str) -> bool:
        """Read one YES/NO/UNCERTAIN field. Inputs: a date and a field name. Outputs: a bool."""
        row = self._row(day)
        if row is None or row[field] == "NO":
            return False
        if row[field] == "UNCERTAIN":
            self._used[day.isoformat()] = row["reason"]
            return self._closed_reading
        return True

    def is_holiday(self, day: date) -> bool:
        """True for a holiday as the Interpretation Act s.29 defines it (Sunday included).

        Inputs: a date. Outputs: a bool. Errors: _OutsideTable when the day is outside the checked table.
        """
        self._row(day)
        return day.weekday() == 6 or self._answer(day, "s29_holiday")

    def is_closed(self, day: date) -> bool:
        """True when the registry is closed (Saturday and Sunday included).

        Inputs: a date. Outputs: a bool. Errors: _OutsideTable when the day is outside the checked table.
        """
        self._row(day)
        return day.weekday() >= 5 or self._answer(day, "office_closed")


def _step(day: date, direction: str, amount: int = 1) -> date:
    """Move a date forward (AFTER) or back (BEFORE). Inputs: date, direction, days. Outputs: a date."""
    return day + timedelta(days=amount if direction == "AFTER" else -amount)


def _count_once(calendar: _Calendar, request: dict) -> dict:
    """Count one reading of the uncertain days. Inputs: a calendar and the request. Outputs: raw day, last day, moves."""
    from_date = date.fromisoformat(request["from_date"])
    direction, days = request["direction"], request["days"]
    if request["skip_holidays"]:
        day, counted = from_date, 0
        while counted < days:
            day = _step(day, direction)
            if not calendar.is_holiday(day):
                counted += 1
    else:
        day = _step(from_date, direction, days + (1 if request["clear_days"] else 0))
    raw, moves = day, []
    after = direction == "AFTER"
    if calendar.is_holiday(day):
        start = day
        while calendar.is_holiday(day):
            day = _step(day, direction)
        moves.append({
            "from": start.isoformat(), "to": day.isoformat(),
            "why": f"holiday (Interpretation Act s.25(3)({'a' if after else 'b'})): {'next' if after else 'previous'} day that is not a holiday",
        })
    if request["office_act"] and calendar.is_closed(day):
        start = day
        while calendar.is_closed(day):
            day = _step(day, direction)
        moves.append({
            "from": start.isoformat(), "to": day.isoformat(),
            "why": (
                "closed registry (Interpretation Act s.25(4)(a)): next open day" if after
                else "closed registry (Interpretation Act s.25(4)(b), not read in full): previous open day"
            ),
        })
    return {"raw": raw, "last": day, "moves": moves}


def count_calendar_deadline(db_path: str, jurisdiction: str, request: dict) -> dict:
    """Count the last day of a calendar-day period, with the Interpretation Act moves, from checked court days only.

    Inputs: db_path; jurisdiction; request with exactly from_date, days, direction (AFTER or BEFORE),
    clear_days, skip_holidays, office_act and rule_ref.
    Outputs: COUNTED: {"status", "last_day", "raw_last_day", "moves", "other_possible_day", "uncertain_days_used",
    "warnings", "line", "rule_ref", "check_line", "notice", "ai_used": False}. Otherwise
    {"status": "NOT_CHECKED", "last_day": None, "reason"} and nothing is counted.
    Errors: CD_BAD_REQUEST, CD_BAD_JURISDICTION.
    """
    _check_jurisdiction(jurisdiction)
    request = _check_request(request)
    from_date = date.fromisoformat(request["from_date"])
    span = timedelta(days=2 * request["days"] + 31)
    window_start, window_end = (from_date, from_date + span) if request["direction"] == "AFTER" else (from_date - span, from_date)
    cover_from, cover_to = date(window_start.year, 1, 1), date(window_end.year, 12, 31)
    if cover_to > _plus_three_years(cover_from):
        return {"status": "NOT_CHECKED", "last_day": None, "reason": "the counting window needs more than three years of court days; no date is counted"}
    built = build_court_day_table(db_path, jurisdiction, cover_from.isoformat(), cover_to.isoformat())
    if built["status"] != "VERIFIED":
        return {"status": "NOT_CHECKED", "last_day": None, "reason": built["reason"]}
    rows = _rows_between(db_path, jurisdiction, cover_from, cover_to)
    used: dict[str, str] = {}
    try:
        closed_reading = _count_once(_Calendar(rows, cover_from, cover_to, True, used), request)
        open_reading = _count_once(_Calendar(rows, cover_from, cover_to, False, used), request)
    except _OutsideTable:
        return {"status": "NOT_CHECKED", "last_day": None, "reason": "the count runs outside the checked court-day table; no date is counted"}
    chosen, other = (closed_reading, open_reading) if closed_reading["last"] <= open_reading["last"] else (open_reading, closed_reading)
    other_day = other["last"].isoformat() if other["last"] != chosen["last"] else None
    days, clear = request["days"], "clear " if request["clear_days"] else ""
    warnings = []
    if days < 7 and not request["skip_holidays"]:
        warnings.append("Supreme Court Civil Rule 22-4(1) leaves holidays out of periods under 7 days. Check whether your rule does.")
    if request["direction"] == "BEFORE" and request["office_act"]:
        warnings.append("Interpretation Act s.25(4)(b) was not read in full (NOT CHECKED); the earlier open day is shown.")
    uncertain_used = [{"date": day, "reason": used[day]} for day in sorted(used)]
    warnings += [f"{item['date']} may be a closed day or a holiday ({item['reason']})." for item in uncertain_used]
    last_day = chosen["last"].isoformat()
    return {
        "status": "COUNTED",
        "last_day": last_day,
        "raw_last_day": chosen["raw"].isoformat(),
        "moves": chosen["moves"],
        "other_possible_day": other_day,
        "uncertain_days_used": uncertain_used,
        "warnings": warnings,
        "line": (
            f"Information only: {days} {clear}days {request['direction'].lower()} {request['from_date']} gives {last_day}. "
            f"Check the court's own rule {request['rule_ref']}."
        ),
        "rule_ref": request["rule_ref"],
        "check_line": built["check_line"],
        "notice": core.LEGAL_INFORMATION_NOTICE,
        "ai_used": False,
    }


def _map_jurisdiction(db_path: str, map_id: str) -> str:
    """Read the jurisdiction of a map's newest version, read only. Inputs: db_path, map_id. Errors: PE_UNKNOWN_MAP."""
    conn = core.open_uclrcde_db(db_path)
    try:
        has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pe_procedure_maps'").fetchone()
        row = None
        if has_table and isinstance(map_id, str):
            row = conn.execute(
                "SELECT map_json FROM pe_procedure_maps WHERE map_id = ? ORDER BY version DESC LIMIT 1", (map_id,)
            ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"PE_UNKNOWN_MAP: no procedure map {map_id!r} is recorded")
    return json.loads(row[0])["jurisdiction"]


def count_court_day_deadlines(db_path: str, map_id: str, done_steps: list) -> dict:
    """Count a map's court-day deadlines through the procedure checker, using only the checked court-day table.

    Inputs: db_path; map_id of a recorded procedure map; done_steps as the procedure checker takes them.
    Outputs: the procedure checker's result unchanged, plus "table_status" (VERIFIED, DRAFT or NOT_NEEDED),
    "missing_years", "uncertain_in_period" ([{"step_id", "dates", "lines"}] for each counted deadline) and "check_line".
    Errors: PE_ errors unchanged (PE_UNKNOWN_MAP, PE_BAD_STEPS, PE_UNKNOWN_STEP); CD_BAD_COVER when the done dates fall in more than two calendar years.
    """
    jurisdiction = _map_jurisdiction(db_path, map_id)
    done_dates = []
    if isinstance(done_steps, list) and all(isinstance(item, dict) and _real_date(item.get("done_on")) for item in done_steps):
        done_dates = [date.fromisoformat(item["done_on"]) for item in done_steps]
    elif not isinstance(done_steps, list) or done_steps:
        procedure.check_step_deadlines(db_path, map_id, done_steps, None)
        raise ValueError("PE_BAD_STEPS: done_steps is not a list of done steps")
    table_status, missing, built = "NOT_NEEDED", [], None
    cover_from = cover_to = None
    if done_dates:
        first, last = min(done_dates).year, max(done_dates).year
        if last - first > 1:
            raise _bad("CD_BAD_COVER", "the done dates fall in more than two calendar years")
        cover_from, cover_to = date(first, 1, 1), date(last + 1, 12, 31)
        built = build_court_day_table(db_path, jurisdiction, cover_from.isoformat(), cover_to.isoformat())
        table_status, missing = built["status"], built.get("missing_years", [])
    result = procedure.check_step_deadlines(db_path, map_id, done_steps, built["table"] if built and built["status"] == "VERIFIED" else None)
    uncertain_in_period = []
    if table_status == "VERIFIED":
        rows = _rows_between(db_path, jurisdiction, cover_from, cover_to)
        for deadline in result["deadlines"]:
            if deadline["status"] != "COUNTED":
                continue
            begin, finish = date.fromisoformat(deadline["from_date"]), date.fromisoformat(deadline["last_day"])
            hits = sorted(day for day, row in rows.items() if row["office_closed"] == "UNCERTAIN" and begin < day <= finish)
            uncertain_in_period.append({
                "step_id": deadline["step_id"],
                "dates": [day.isoformat() for day in hits],
                "lines": [
                    f"{day.isoformat()} was counted as a court day but may be closed ({rows[day]['reason']}); "
                    "if it is, the last day is one court day later."
                    for day in hits
                ],
            })
    if table_status == "VERIFIED":
        check_line = built["check_line"]
    elif table_status == "DRAFT":
        check_line = f"No court days were counted: {built['reason']}."
    else:
        check_line = "No court-day table was needed because no step is marked done."
    return {
        **result, "table_status": table_status, "missing_years": missing,
        "uncertain_in_period": uncertain_in_period, "check_line": check_line,
    }
