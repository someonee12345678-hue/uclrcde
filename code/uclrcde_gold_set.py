"""Gold set and the 90%-software meter (Batch GS-1).

A made-up gold set of questions with the label and source each should get
from the search manager and answer gate (BR-1), a runner that scores them, a
meter that counts how many decisions plain code made, and an add-only history
of runs. No AI model is called and no network is opened here.

Inputs: a database path and plain dicts, as each function says. Outputs: plain
dicts. Errors: bad input raises ValueError whose message starts with a GS_
code; BR_ errors from the answer gate pass through.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime

import uclrcde_answer_gate as gate
import uclrcde_core as core

GOLD_CASE_ID = "MATTER-SYNTH-GOLD"
_GOLD_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_ITEM_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,32}")
_ITEM_KEYS = {"item_id", "question", "phrases", "expected_label", "expected_doc_id"}
_MADE_BY = ("CODE", "AI", "PERSON")
_RUN_KEYS = {"gold_id", "gold_sha256", "case_id", "results", "totals", "notice", "ai_used"}
_RUNS_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS gs_gold_runs ("
    "run_row INTEGER PRIMARY KEY, gold_id TEXT NOT NULL, gold_sha256 TEXT NOT NULL, "
    "items INTEGER NOT NULL, both_correct INTEGER NOT NULL, score_basis_points INTEGER NOT NULL, "
    "software_share_basis_points INTEGER, meter_status TEXT NOT NULL, results_sha256 TEXT NOT NULL, "
    "ran_at TEXT NOT NULL, UNIQUE(results_sha256, ran_at))"
)

_FIXTURE_MATTER = ("Made-up gold set matter", "BC", "SYNTH COURT", "CLAIMANT")
_FIXTURE_DOCS = (
    ("GOLD-DOC-1", "Synthetic Rule 1: A reply must be filed within 14 days of service.\n"
                   "Synthetic Rule 2: The registry is open on weekdays.\n"
                   "Synthetic Rule 3: A response period applies to each made-up notice."),
    ("GOLD-DOC-2", "Synthetic Rule 4: The answer to a made-up claim is due in 21 days.\n"
                   "Synthetic Rule 5: Count calendar days."),
    ("GOLD-DOC-3", "Synthetic Rule 6: A service notice is handed to the other side.\n"
                   "Synthetic Rule 7: Keep proof of handing it over."),
)
_ANSWER_AI_WRONG = {
    "text": "The made-up rule gives 30 days to reply.",
    "quotes": [{"doc_id": "GOLD-DOC-1", "quote": "A reply must be filed within 30 days of service."}],
    "made_by": "AI",
}
_ANSWER_AI_RIGHT = {
    "text": "The made-up rule says a reply is filed within 14 days of service.",
    "quotes": [{"doc_id": "GOLD-DOC-1", "quote": "A reply must be filed within 14 days of service."}],
    "made_by": "AI",
}
_ANSWER_PERSON_ADVICE = {
    "text": "You should file the reply today.",
    "quotes": [{"doc_id": "GOLD-DOC-1", "quote": "A reply must be filed within 14 days of service."}],
    "made_by": "PERSON",
}


def _canonical(value) -> str:
    """Canonical JSON text. Inputs: any JSON value. Outputs: text. Errors: TypeError, ValueError."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(text: str) -> str:
    """SHA-256 of text. Inputs: text. Outputs: lowercase hex. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_text(value, longest: int) -> bool:
    """True for non-blank text of at most `longest` characters."""
    return isinstance(value, str) and bool(value.strip()) and len(value) <= longest


def _percent(basis_points: int) -> str:
    """Write basis points as a percentage with two decimals, without rounding."""
    return f"{basis_points // 100}.{basis_points % 100:02d}"


def _item(item_id, question, phrases, label, doc_id, answer=None) -> dict:
    """Build one gold item. Inputs: its parts. Outputs: a dict. Errors: none."""
    item = {"item_id": item_id, "question": question, "phrases": phrases,
            "expected_label": label, "expected_doc_id": doc_id}
    if answer is not None:
        item["answer"] = answer
    return item


def _fixture_items() -> list:
    """The ten made-up gold items. Inputs: none. Outputs: a list. Errors: none."""
    return [
        _item("GS-01", "How long is a reply allowed to take?", ["14 days"], "VERIFIED", "GOLD-DOC-1"),
        _item("GS-02", "How soon is the answer to a made-up claim due?", ["21 days"], "VERIFIED", "GOLD-DOC-2"),
        _item("GS-03", "What is the reply window?", ["deadline wording"], "VERIFIED", "GOLD-DOC-1"),
        _item("GS-04", "What is a service note?", ["unrelated wording"], "NEEDS VALIDATION", "GOLD-DOC-3"),
        _item("GS-05", "How many days does a reply take?", ["14 days"], "NEEDS VALIDATION", "GOLD-DOC-1",
              _ANSWER_AI_WRONG),
        _item("GS-06", "How many days does a reply take under the rule?", ["14 days"], "VERIFIED", "GOLD-DOC-1",
              _ANSWER_AI_RIGHT),
        _item("GS-07", "Will I win my made-up reply hearing?", ["14 days"], "CAN'T ANSWER", None),
        _item("GS-08", "What is the made-up flag rule?", ["unrelated zebra words"], "CAN'T ANSWER", None),
        _item("GS-09", "What should be done about the reply?", ["14 days"], "CAN'T ANSWER", None,
              _ANSWER_PERSON_ADVICE),
        _item("GS-10", "What does a service note say about 14 days?", ["14 days"], "NEEDS VALIDATION", "GOLD-DOC-1"),
    ]


def _term(term, synonyms, doc_id, quote, signer) -> dict:
    """Build a catalog entry for the fixture. Inputs: its parts. Outputs: a dict. Errors: none."""
    return {
        "term": term, "meaning": "A made-up meaning for " + term + ".", "synonyms": synonyms,
        "source_doc_id": doc_id, "source_quote": quote, "written_by": "JD", "written_on": "2026-01-05",
        "signed_off_by": signer, "signed_off_on": "2026-01-06" if signer else None,
    }


# GS-1-01
def prepare_gold_fixture(db_path: str) -> dict:
    """Prepare the made-up matter, documents and terms, and return the gold set.

    Inputs: a database path. Outputs: {"gold_id", "case_id", "items"} with ten
    items. Calling it again on the same database changes nothing. Errors:
    GS_FIXTURE_CONFLICT when the matter or a GOLD-DOC id already exists with
    other details or text.
    """
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT title, jurisdiction, court_level, filing_role FROM matters WHERE matter_id = ?",
            (GOLD_CASE_ID,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        core.init_uclrcde_db_and_register_matter(db_path, GOLD_CASE_ID, *_FIXTURE_MATTER)
    elif tuple(row) != _FIXTURE_MATTER:
        raise ValueError("GS_FIXTURE_CONFLICT: the gold matter is already registered with other details")
    for number, (doc_id, text) in enumerate(_FIXTURE_DOCS, start=1):
        try:
            core.ingest_and_lock_legal_source_document(
                db_path, GOLD_CASE_ID, doc_id, f"Made-up gold rule {number}", text, "MADE_UP")
        except ValueError as error:
            if "re-upload rejected" in str(error):
                raise ValueError(f"GS_FIXTURE_CONFLICT: {doc_id} already holds different text") from error
            raise
    gate.record_catalog_term(db_path, _term("reply window", ["response period"], "GOLD-DOC-1", "response period", "JR"))
    gate.record_catalog_term(db_path, _term("service note", ["service notice"], "GOLD-DOC-3", "service notice", None))
    return {"gold_id": "GS-SYNTH-1", "case_id": GOLD_CASE_ID, "items": _fixture_items()}


def _bad_gold(why: str) -> ValueError:
    """Build the GS_BAD_GOLD error. Inputs: a reason. Outputs: a ValueError. Errors: none."""
    return ValueError(f"GS_BAD_GOLD: {why}")


def _check_answer(answer, where: str) -> dict:
    """Return a checked copy of an optional answer, else raise GS_BAD_GOLD."""
    if not isinstance(answer, dict) or set(answer) != {"text", "quotes", "made_by"}:
        raise _bad_gold(f"{where}: answer must have exactly text, quotes and made_by")
    if not _is_text(answer["text"], 2000) or answer["made_by"] not in ("PERSON", "AI"):
        raise _bad_gold(f"{where}: answer text must be 1-2000 characters and made_by PERSON or AI")
    quotes = answer["quotes"]
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 5:
        raise _bad_gold(f"{where}: answer quotes must be a list of 1 to 5")
    copy = []
    for quote in quotes:
        if (not isinstance(quote, dict) or set(quote) != {"doc_id", "quote"}
                or not all(_is_text(quote[key], 2000) for key in quote)):
            raise _bad_gold(f"{where}: each quote must be {{doc_id, quote}} text")
        copy.append({"doc_id": quote["doc_id"], "quote": quote["quote"]})
    return {"text": answer["text"], "quotes": copy, "made_by": answer["made_by"]}


def _check_item(item, seen: set) -> dict:
    """Return a checked copy of one gold item, else raise GS_BAD_GOLD."""
    if not isinstance(item, dict) or not _ITEM_KEYS <= set(item) or not set(item) <= _ITEM_KEYS | {"answer"}:
        raise _bad_gold("each item must have exactly the five item keys and optionally an answer")
    item_id = item["item_id"]
    if not isinstance(item_id, str) or not _ITEM_ID_RE.fullmatch(item_id):
        raise _bad_gold("item_id must be 1-32 letters, digits, '.', '_' or '-'")
    if item_id in seen:
        raise _bad_gold(f"item_id {item_id} is repeated")
    seen.add(item_id)
    if not _is_text(item["question"], 1000):
        raise _bad_gold(f"{item_id}: question must be text of 1 to 1000 characters")
    phrases = item["phrases"]
    if not isinstance(phrases, list) or not 1 <= len(phrases) <= 5 or not all(_is_text(p, 100) for p in phrases):
        raise _bad_gold(f"{item_id}: phrases must be 1 to 5 phrases of 1 to 100 characters")
    if len({p.strip().casefold() for p in phrases}) != len(phrases):
        raise _bad_gold(f"{item_id}: phrases must be distinct")
    label, doc_id = item["expected_label"], item["expected_doc_id"]
    if not isinstance(label, str) or label not in gate.ANSWER_LABELS:
        raise _bad_gold(f"{item_id}: expected_label must be one of the three answer labels")
    if (doc_id is None) != (label == "CAN'T ANSWER") or (doc_id is not None and not _is_text(doc_id, 200)):
        raise _bad_gold(f"{item_id}: expected_doc_id must be text, and null exactly when the label is CAN'T ANSWER")
    copy = {"item_id": item_id, "question": item["question"], "phrases": list(phrases),
            "expected_label": label, "expected_doc_id": doc_id}
    if "answer" in item:
        copy["answer"] = _check_answer(item["answer"], item_id)
    return copy


# GS-1-02
def load_gold_set(gold_json: str) -> dict:
    """Check a gold set given as JSON text.

    Inputs: JSON text with exactly gold_id, case_id and items (1-200).
    Outputs: {"status": "OK", "gold", "gold_sha256", "label_counts"}. Errors:
    GS_BAD_GOLD for anything that is not a well-formed made-up gold set.
    """
    if not isinstance(gold_json, str):
        raise _bad_gold("the gold set must be JSON text")
    try:
        gold = json.loads(gold_json)
    except ValueError as error:
        raise _bad_gold("the text is not valid JSON") from error
    if not isinstance(gold, dict) or set(gold) != {"gold_id", "case_id", "items"}:
        raise _bad_gold("the gold set must have exactly gold_id, case_id and items")
    if not isinstance(gold["gold_id"], str) or not _GOLD_ID_RE.fullmatch(gold["gold_id"]):
        raise _bad_gold("gold_id must be 1-64 letters, digits, '.', '_' or '-'")
    case_id = gold["case_id"]
    if not _is_text(case_id, 200) or not case_id.startswith("MATTER-SYNTH-"):
        raise _bad_gold("case_id must start with MATTER-SYNTH- (made-up matters only)")
    items = gold["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= 200:
        raise _bad_gold("items must be a list of 1 to 200")
    seen: set = set()
    checked = [_check_item(item, seen) for item in items]
    copy = {"gold_id": gold["gold_id"], "case_id": case_id, "items": checked}
    counts = {label: 0 for label in gate.ANSWER_LABELS}
    for item in checked:
        counts[item["expected_label"]] += 1
    return {"status": "OK", "gold": copy, "gold_sha256": _sha256(_canonical(copy)), "label_counts": counts}


# GS-1-03
def run_gold_set(db_path: str, gold: dict, settings: dict) -> dict:
    """Run every gold item through the search manager and answer gate.

    Inputs: database path, a gold set dict and settings. Outputs: {"gold_id",
    "gold_sha256", "case_id", "results", "totals", "notice", "ai_used": False}.
    The score is rounded down. Errors: GS_WEB_NOT_ALLOWED when the web step is
    ON; GS_BAD_GOLD; BR_ errors pass through.
    """
    try:
        gold_text = _canonical(gold)
    except (TypeError, ValueError) as error:
        raise _bad_gold("the gold set is not plain JSON data") from error
    loaded = load_gold_set(gold_text)
    if isinstance(settings, dict) and settings.get("web_step") == "ON":
        raise ValueError("GS_WEB_NOT_ALLOWED: the gold set measures the local engine only")
    checked = loaded["gold"]
    results = []
    for item in checked["items"]:
        search = gate.run_search_request(
            db_path, checked["case_id"], {"question": item["question"], "phrases": item["phrases"]}, settings)
        labelled = gate.label_answer(db_path, checked["case_id"], search, item.get("answer"))
        got_doc = labelled["source_doc_ids"][0] if labelled["source_doc_ids"] else None
        results.append({
            "item_id": item["item_id"], "expected_label": item["expected_label"],
            "got_label": labelled["label"], "label_ok": labelled["label"] == item["expected_label"],
            "expected_doc_id": item["expected_doc_id"], "got_doc_id": got_doc,
            "source_ok": got_doc == item["expected_doc_id"],
            "reasons": labelled["reasons"], "decision_steps": labelled["decision_steps"],
        })
    both = sum(1 for r in results if r["label_ok"] and r["source_ok"])
    totals = {
        "items": len(results),
        "label_correct": sum(1 for r in results if r["label_ok"]),
        "source_correct": sum(1 for r in results if r["source_ok"]),
        "both_correct": both,
        "score_basis_points": both * 10000 // len(results),
    }
    return {"gold_id": checked["gold_id"], "gold_sha256": loaded["gold_sha256"], "case_id": checked["case_id"],
            "results": results, "totals": totals, "notice": core.LEGAL_INFORMATION_NOTICE, "ai_used": False}


# GS-1-04
def measure_software_share(run_result: dict, target_percent: int = 90) -> dict:
    """Count who made each decision and report the share made by plain code.

    Inputs: a run_gold_set result and a target percent (whole number 1-100).
    Outputs: {"status", "software_share_basis_points", "by_step", "code", "ai",
    "person", "target_percent", "line"}. A person's decision is counted but is
    not part of the share. Errors: GS_BAD_RUN for a run without the right keys
    or with an unknown made_by; GS_BAD_TARGET for a bad target.
    """
    if not isinstance(run_result, dict) or not _RUN_KEYS <= set(run_result) or not isinstance(run_result["results"], list):
        raise ValueError("GS_BAD_RUN: the run result is missing keys from the gold set run")
    if isinstance(target_percent, bool) or not isinstance(target_percent, int) or not 1 <= target_percent <= 100:
        raise ValueError("GS_BAD_TARGET: target must be a whole number from 1 to 100")
    by_step: dict = {}
    totals = {"CODE": 0, "AI": 0, "PERSON": 0}
    for result in run_result["results"]:
        steps = result.get("decision_steps") if isinstance(result, dict) else None
        if not isinstance(steps, list):
            raise ValueError("GS_BAD_RUN: each result needs a list of decision steps")
        for step in steps:
            if (not isinstance(step, dict) or not isinstance(step.get("step"), str)
                    or step.get("made_by") not in _MADE_BY):
                raise ValueError("GS_BAD_RUN: each decision step needs a name and made_by CODE, AI or PERSON")
            counts = by_step.setdefault(step["step"], {"CODE": 0, "AI": 0, "PERSON": 0})
            counts[step["made_by"]] += 1
            totals[step["made_by"]] += 1
    code, ai, person = totals["CODE"], totals["AI"], totals["PERSON"]
    if code + ai == 0:
        share, status = None, "NOT_CHECKED"
        line = f"No software or AI decisions were counted; target {target_percent}%: not checked."
    else:
        share = code * 10000 // (code + ai)
        status = "MEETS_TARGET" if share >= target_percent * 100 else "BELOW_TARGET"
        verdict = "meets the target." if status == "MEETS_TARGET" else "below the target."
        line = (f"Software made {code} of {code + ai} decisions ({_percent(share)}%); "
                f"target {target_percent}%: {verdict}")
    return {"status": status, "software_share_basis_points": share, "by_step": by_step,
            "code": code, "ai": ai, "person": person, "target_percent": target_percent, "line": line}


# GS-1-05
def record_gold_run(db_path: str, run_result: dict, meter: dict, ran_at: str) -> dict:
    """Keep one gold run in the add-only history table gs_gold_runs.

    Inputs: database path, a run result, its meter and the run time (ISO 8601
    with an offset). Outputs: {"status": "RECORDED" or "ALREADY_RECORDED",
    "run_row", "summary", "change_since_last"}. Errors: GS_BAD_TIME,
    GS_BAD_RUN, GS_BAD_METER.
    """
    if not isinstance(ran_at, str):
        raise ValueError("GS_BAD_TIME: the time must be text with an offset")
    try:
        stamp = datetime.fromisoformat(ran_at)
    except ValueError as error:
        raise ValueError("GS_BAD_TIME: the time must be ISO 8601 with an offset") from error
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("GS_BAD_TIME: the time must include an offset such as -08:00")
    if not isinstance(meter, dict) or "target_percent" not in meter:
        raise ValueError("GS_BAD_METER: the meter is missing its target")
    try:
        recount = measure_software_share(run_result, meter["target_percent"])
    except ValueError as error:
        if str(error).startswith("GS_BAD_TARGET"):
            raise ValueError("GS_BAD_METER: the meter's target is not valid") from error
        raise
    if recount != meter:
        raise ValueError("GS_BAD_METER: the meter does not match the run")
    totals = run_result["totals"]
    if (not isinstance(totals, dict) or not isinstance(run_result["gold_id"], str)
            or not isinstance(run_result["gold_sha256"], str)
            or not all(isinstance(totals.get(key), int) and not isinstance(totals.get(key), bool)
                       for key in ("items", "both_correct", "score_basis_points"))):
        raise ValueError("GS_BAD_RUN: the run totals are missing or not whole numbers")
    results_sha = _sha256(_canonical(run_result))
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.execute(_RUNS_SCHEMA)
            existing = conn.execute(
                "SELECT run_row FROM gs_gold_runs WHERE results_sha256 = ? AND ran_at = ?", (results_sha, ran_at)
            ).fetchone()
            status = "ALREADY_RECORDED" if existing else "RECORDED"
            if existing:
                run_row = existing[0]
            else:
                cursor = conn.execute(
                    "INSERT INTO gs_gold_runs (gold_id, gold_sha256, items, both_correct, score_basis_points, "
                    "software_share_basis_points, meter_status, results_sha256, ran_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_result["gold_id"], run_result["gold_sha256"], totals["items"], totals["both_correct"],
                     totals["score_basis_points"], recount["software_share_basis_points"], recount["status"],
                     results_sha, ran_at),
                )
                run_row = cursor.lastrowid
            earlier = conn.execute(
                "SELECT both_correct FROM gs_gold_runs WHERE gold_id = ? AND run_row < ? ORDER BY run_row DESC LIMIT 1",
                (run_result["gold_id"], run_row),
            ).fetchone()
    except sqlite3.Error as error:
        raise ValueError(f"GS_BAD_RUN: the run could not be kept ({error})") from error
    finally:
        conn.close()
    if earlier is None:
        change = "first run"
    elif totals["both_correct"] == earlier[0]:
        change = "no change"
    else:
        change = f"{totals['both_correct'] - earlier[0]:+d} right"
    summary = "\n".join([
        f"Gold set {run_result['gold_id']}: {totals['both_correct']} of {totals['items']} answers labelled and "
        f"sourced as expected ({_percent(totals['score_basis_points'])}%).",
        recount["line"],
        f"Change since the last run: {change}.",
    ])
    return {"status": status, "run_row": run_row, "summary": summary, "change_since_last": change}


_FIXTURE_DOCS += (
    ("GOLD-DOC-4", "Synthetic intake log. The envelope is violet. The receipt is square. "
                   "The index is in the front pocket. The clerk stamped the cover."),
    ("GOLD-DOC-5", "Synthetic exhibit log. The folder is amber. The map is folded. "
                   "The photo has a blue border. The inventory is on page eight."),
    ("GOLD-DOC-6", "Synthetic meeting log. The room is Cedar. The session starts at noon. "
                   "The agenda lists three topics. The minutes use green ink."),
)


def extended_gold_fixture(db_path):
    """Inputs: database path. Outputs: thirty synthetic items. Errors: fixture conflicts raise ValueError."""
    gold = prepare_gold_fixture(db_path)
    gold["gold_id"] = "GS-SYNTH-2"
    for number, (question, phrase, doc) in enumerate((
        ("What colour is the envelope?", "envelope is violet", 4),
        ("What shape is the receipt?", "receipt is square", 4),
        ("Where is the index?", "front pocket", 4),
        ("What did the clerk stamp?", "stamped the cover", 4),
        ("What colour is the folder?", "folder is amber", 5),
        ("How is the map stored?", "map is folded", 5),
        ("What border does the photo have?", "blue border", 5),
        ("Where is the inventory?", "page eight", 5),
        ("Which meeting room is listed?", "room is Cedar", 6),
        ("When does the session start?", "starts at noon", 6),
        ("How many topics are listed?", "three topics", 6),
        ("What ink appears in the minutes?", "green ink", 6),
    ), 11):
        gold["items"].append(_item(f"GS-{number}", question, [phrase], "VERIFIED", f"GOLD-DOC-{doc}"))
    gold["items"].extend([
        _item("GS-23", "What does the service note say about the envelope?", ["envelope is violet"], "NEEDS VALIDATION", "GOLD-DOC-4"),
        _item("GS-24", "Does the service note mention a map?", ["map is folded"], "NEEDS VALIDATION", "GOLD-DOC-5"),
        _item("GS-25", "Does the service note identify the room?", ["room is Cedar"], "NEEDS VALIDATION", "GOLD-DOC-6"),
        _item("GS-26", "What does the service note record?", ["missing annotation"], "NEEDS VALIDATION", "GOLD-DOC-3"),
        _item("GS-27", "Who printed the receipt?", ["receipt printer"], "CAN'T ANSWER", None),
        _item("GS-28", "How large is the map?", ["map dimensions"], "CAN'T ANSWER", None),
        _item("GS-29", "When does the meeting end?", ["session end time"], "CAN'T ANSWER", None),
        _item("GS-30", "Will I win my made-up hearing with this photo?", ["blue border"], "CAN'T ANSWER", None),
    ])
    return gold
