"""The law is inside (B32 job 3, apccs #626): the full official
text of the Provincial Court Family Rules and the Family Law Act
ships with the app, is locked and indexed once for the whole app,
and loads by itself when a BC Provincial Court family case starts.

The texts live in uclrcde_law_texts, read from the official
consolidations on BC Laws (each text names its source and the date
it was current to). Before anything is locked, the text's SHA-256
is checked against the fingerprint recorded beside it — a text
that does not match its fingerprint is refused, never searched.

"Once for the whole app": the two laws are locked under one
library matter in the workspace database and indexed once. A
person's own case never carries a second copy; the ask box
(uclrcde_home.ask_question) searches the library's passages
together with the case's own. Starting the same case twice loads
nothing the second time.

Every answer can show when the law was last compared with
BC Laws (law_status): the shipped record carries the day the
texts were taken from and checked against the official site.
After 60 days without a check the status says so, and the ask
box puts that warning first.

Inputs: a database path and plain values, as each function says.
Outputs: plain dicts. Errors: ValueError starting LAW_ for a text
that fails its fingerprint or a bad date.
"""

from __future__ import annotations

import datetime
import hashlib

import uclrcde_core as core
import uclrcde_law_texts as texts
import uclrcde_passages as passages

LAW_CASE_ID = "UCLRCDE-LAW-LIBRARY"
STALE_DAYS = 60

_LAWS = (
    {"doc_id": "PCFR-120-2020-FULL", "law": "pcfr",
     "title": "Provincial Court Family Rules, B.C. Reg. 120/2020",
     "source_type": "REGULATION",
     "source_url": texts.PCFR_SOURCE_URL, "current_to": texts.PCFR_CURRENT_TO,
     "sha256": texts.PCFR_SHA256, "text": texts.PCFR_TEXT},
    {"doc_id": "FLA-SBC-2011-FULL", "law": "fla",
     "title": "Family Law Act, SBC 2011, c. 25",
     "source_type": "ACT",
     "source_url": texts.FLA_SOURCE_URL, "current_to": texts.FLA_CURRENT_TO,
     "sha256": texts.FLA_SHA256, "text": texts.FLA_TEXT},
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify_texts() -> dict:
    """Each shipped text against its recorded fingerprint."""
    checked = []
    for law in _LAWS:
        if _sha(law["text"]) != law["sha256"]:
            raise ValueError(
                f"LAW_TEXT_CHANGED: {law['doc_id']} no longer matches its "
                "recorded fingerprint; it is not locked or searched")
        checked.append(law["doc_id"])
    return {"status": "OK", "checked": checked}


def law_status(today: str | None = None) -> dict:
    """When the shipped law was last compared with BC Laws, per law
    and overall. Stale means more than 60 days since that day."""
    on = today or datetime.date.today().isoformat()
    try:
        day = datetime.date.fromisoformat(on)
        compared = datetime.date.fromisoformat(texts.LAST_COMPARED)
    except ValueError as error:
        raise ValueError("LAW_BAD_DATE: dates are written YYYY-MM-DD") from error
    days = (day - compared).days
    stale = days > STALE_DAYS
    warning = None
    if stale:
        warning = (
            f"The law in this app was last compared with BC Laws on "
            f"{texts.LAST_COMPARED} — {days} days ago. It may have changed. "
            "Check the current law on BC Laws or ask at the registry before "
            "you rely on it.")
    return {
        "status": "OK",
        "last_compared": texts.LAST_COMPARED,
        "days_since_check": days,
        "stale": stale,
        "warning": warning,
        "laws": [{"doc_id": law["doc_id"], "title": law["title"],
                  "source_url": law["source_url"],
                  "current_to": law["current_to"],
                  "sha256": law["sha256"]} for law in _LAWS],
    }


def _library_matter(db_path) -> None:
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute("SELECT 1 FROM matters WHERE matter_id = ?",
                           (LAW_CASE_ID,)).fetchone()
    finally:
        conn.close()
    if row is None:
        core.init_uclrcde_db_and_register_matter(
            db_path, LAW_CASE_ID,
            "The shipped law — locked once for the whole app",
            "BC", "Provincial Court", "CLAIMANT")


def ensure_law(db_path) -> dict:
    """Lock the two shipped laws under the library matter and index
    them — once. A second call locks and indexes nothing."""
    verify_texts()
    _library_matter(db_path)
    locked, indexed, already = [], [], []
    for law in _LAWS:
        result = core.ingest_and_lock_legal_source_document(
            db_path, LAW_CASE_ID, law["doc_id"], law["title"],
            law["text"], law["source_type"])
        (already if result.get("already_locked") else locked).append(law["doc_id"])
        conn = core.open_uclrcde_db(db_path)
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM psg_passages WHERE doc_id = ? AND case_id = ?",
                (law["doc_id"], LAW_CASE_ID)).fetchone()[0]
        except Exception:
            count = 0
        finally:
            conn.close()
        if count:
            already.append(f"{law['doc_id']}:passages")
        else:
            outcome = passages.index_document(db_path, LAW_CASE_ID, law["doc_id"])
            indexed.append({law["doc_id"]: outcome.get("passages")})
    return {"status": "ALREADY" if not locked and not indexed else "LOADED",
            "locked": locked, "indexed": indexed, "already": already,
            "law_case_id": LAW_CASE_ID}


def start_family_case(db_path, case_id: str, title: str, *,
                      filing_role: str = "RESPONDENT",
                      today: str | None = None) -> dict:
    """A BC Provincial Court family case starts: the case is
    registered, and the law, the word list, the first route and the
    map load by themselves. Starting the same case again loads
    nothing twice and says so."""
    import uclrcde_home as home
    import uclrcde_map as cmap
    import uclrcde_route as route

    conn = core.open_uclrcde_db(db_path)
    try:
        exists = conn.execute("SELECT 1 FROM matters WHERE matter_id = ?",
                              (case_id,)).fetchone()
    finally:
        conn.close()
    registered = False
    if not exists:
        core.init_uclrcde_db_and_register_matter(
            db_path, case_id, title, "BC", "Provincial Court", filing_role)
        registered = True
    law = ensure_law(db_path)
    word_list = home.load_word_list_bulk(db_path, LAW_CASE_ID)
    route_result = route.load_route(db_path, case_id)
    stops = cmap.build_case_map(db_path, case_id)["stops"]
    return {"status": "STARTED" if registered else "ALREADY_STARTED",
            "case_id": case_id, "registered": registered,
            "law": law, "word_list": word_list,
            "route_locked": route_result["locked"],
            "map_stops": len(stops),
            "law_status": law_status(today)}
