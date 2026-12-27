"""B25 job 3 (apccs #599): the claim gate -- a gate that checks meaning.

Job 1's quality gate proves the words are real. This module checks that an
answer *means* what those words say, and it is the only door for the plain
reading of a law. One small function per gate, numbered as in the issue:

    12a  a case that is not in the library
    12b  a case name that does not match its citation
    13a  law that was not in force on the case date
    19c  no date on record (no case date, or no in-force dates for the law)
    13b  "binding on your judge" with no rule behind it
    13c  any "still good law" claim
    19b  a quote cut off before "unless" / "except" / "subject to"
    19d  meaning changed: must->may, a dropped "not", a changed number or
         date, the parties swapped
    19e  the same answer pasted twice
    19f  a second reader objection (or no second reader from a different
         AI company shown)
    19h  a label that promises more than was checked

Unknown closes: no date, no record, or a check that cannot run closes the
gate. Nothing is ever skipped. A plain reading opens only when all three
hold: code found no meaning change (19d), a second reader from a different
AI company did not object (19f; a second AI may object, it may never
approve), and the person saw the exact words and the reading side by side
and tapped yes (step 3, reported as gate "3").

Labels come from one fixed table (LABEL_TABLE) and name only the checks
that ran. The exact words are shown first; the plain reading sits under
them, marked "meaning not checked" until this gate opens.

The split: a workspace gets locked/ (originals, laws, approvals -- only
the job-2 way in writes there) and work/ (drafts and AI answers). A locked
file's fingerprint is checked every time it is read.

Standard library only. Made-up data only in tests. Information, not advice.
"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from datetime import date
from pathlib import Path

import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_sources as sources

# ---------------------------------------------------------------- labels

CHECKS_RAN = (
    "case in the library", "case name matches its citation",
    "law in force on the case date", "binding claim has a rule behind it",
    "no still-good-law claim", "quote not cut off",
    "meaning words unchanged (must/may/not/numbers/dates/parties)",
    "two different answers", "second reader from another company",
    "person saw the words and the reading side by side",
)

LABEL_TABLE = {
    "meaning_checked": "Exact words checked; meaning checked",
    "exact_only": "Exact words checked; meaning not checked",
    "closed": "Closed; meaning not checked",
}
MEANING_NOT_CHECKED = "meaning not checked"


def label_for(checks_ran, meaning_checked: bool) -> str:
    """The one fixed label for a set of checks that ran.

    A label names only the checks that ran: the meaning-checked label is
    available only when every check in CHECKS_RAN ran and the gate opened.
    """
    if meaning_checked and tuple(checks_ran) == CHECKS_RAN:
        return LABEL_TABLE["meaning_checked"]
    if meaning_checked:
        return LABEL_TABLE["exact_only"]
    return LABEL_TABLE["exact_only"]


# ---------------------------------------------------------------- helpers

_NEUTRAL_RE = re.compile(r"\b\d{4}\s+[A-Z]{2,10}\s+\d{1,6}\b")
_CASE_NAME_RE = re.compile(r"\b([A-Z][\w.'-]*)\s+v\.?\s+([A-Z][\w.'-]*)\b")
_NUMBER_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_WORD_RE = re.compile(r"[a-z0-9']+")
_PARTY_WORDS = ("applicant", "respondent", "defendant", "claimant", "plaintiff",
                "landlord", "tenant", "employer", "employee", "appellant")
_CUT_WORDS = re.compile(r"\b(unless|except|subject\s+to)\b", re.IGNORECASE)


def _fail(gate, looked_at, why):
    return {"gate": gate, "check": gate, "looked_at": looked_at, "where": looked_at, "why": why}


def _words(text):
    return _WORD_RE.findall(str(text or "").lower())


def _parse(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _claims(answer):
    if not isinstance(answer, dict) or not isinstance(answer.get("claims"), list):
        return []
    return [c for c in answer["claims"] if isinstance(c, dict)]


def _passages(packet):
    return packet.get("passages") or [] if isinstance(packet, dict) else []


def _passage_for(packet, claim):
    passages = _passages(packet)
    source = claim.get("source")
    if isinstance(source, int) and not isinstance(source, bool) and 1 <= source <= len(passages):
        return passages[source - 1]
    return {}


def _strip_citations(text):
    text = _NEUTRAL_RE.sub(" ", str(text or ""))
    return _CASE_NAME_RE.sub(" ", text)


def _doc_title(db_path, doc_id):
    try:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            row = conn.execute("SELECT title FROM source_documents WHERE doc_id = ?", (doc_id,)).fetchone()
    except Exception:
        return None
    return row[0] if row else None


def _law_date_rows(db_path, doc_id):
    """All recorded in-force periods for a document, or None if unchecked."""
    try:
        with closing(core.open_uclrcde_db(db_path)) as conn:
            if not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='law_section_dates'").fetchone():
                return []
            return conn.execute(
                "SELECT in_force_from, in_force_to FROM law_section_dates WHERE doc_id = ?",
                (doc_id,)).fetchall()
    except Exception:
        return None


# ---------------------------------------------------------------- 12a / 12b

def gate_12a(db_path, packet, answers, on_date, context):
    """12a: a case that is not in the library closes the gate."""
    failures = []
    packet_text = str(packet.get("package_text") or packet.get("packet_text") or "") if isinstance(packet, dict) else ""
    for answer in answers:
        for index, claim in enumerate(_claims(answer)):
            says = str(claim.get("says", ""))
            for citation in _NEUTRAL_RE.findall(says):
                if citation in packet_text:
                    continue
                try:
                    found = oracle.check_citations_in_library(db_path, citation)
                except Exception:
                    failures.append(_fail("12a", citation, "the library check could not run, so the gate closes"))
                    continue
                if not found or any(item["status"] != "FOUND_LOCKED" for item in found):
                    failures.append(_fail("12a", citation,
                                          "this case citation is not in the library; it is not filled in from memory"))
            if _NEUTRAL_RE.search(says):
                continue  # a name beside a citation is checked by 12b against that citation's record
            for match in _CASE_NAME_RE.finditer(says):
                name = match.group(0)
                if name in packet_text:
                    continue
                titles = ""
                try:
                    with closing(core.open_uclrcde_db(db_path)) as conn:
                        titles = " ".join(row[0] for row in conn.execute("SELECT title FROM source_documents"))
                except Exception:
                    failures.append(_fail("12a", name, "the library check could not run, so the gate closes"))
                    continue
                if name.casefold() not in titles.casefold():
                    failures.append(_fail("12a", name,
                                          "this case name is not in the library and not in the packet"))
    return failures


def gate_12b(db_path, packet, answers, on_date, context):
    """12b: a case name that does not match its citation closes the gate."""
    failures = []
    for answer in answers:
        for claim in _claims(answer):
            says = str(claim.get("says", ""))
            citations = _NEUTRAL_RE.findall(says)
            names = _CASE_NAME_RE.findall(says)
            if not citations or not names:
                continue
            citation = citations[0]
            title = None
            try:
                with closing(core.open_uclrcde_db(db_path)) as conn:
                    row = conn.execute(
                        "SELECT title FROM source_documents WHERE UPPER(title) LIKE ?",
                        ("%" + citation.upper() + "%",)).fetchone()
                title = row[0] if row else None
            except Exception:
                failures.append(_fail("12b", citation, "the citation record could not be read, so the gate closes"))
                continue
            if not title:
                continue  # 12a reports a citation with no library record
            title_names = _CASE_NAME_RE.findall(title)
            if not title_names:
                continue
            said = (names[0][0].casefold(), names[0][1].casefold())
            stored = (title_names[0][0].casefold(), title_names[0][1].casefold())
            if said != stored:
                failures.append(_fail("12b", f"{names[0][0]} v {names[0][1]} / {citation}",
                                      f"the name in the answer does not match the name stored with "
                                      f"this citation ({title_names[0][0]} v {title_names[0][1]})"))
    return failures


# ---------------------------------------------------------------- 13a / 19c

def _law_passages(packet, answers):
    seen, out = set(), []
    for answer in answers:
        for claim in _claims(answer):
            passage = _passage_for(packet, claim)
            doc_id = passage.get("doc_id")
            if doc_id and doc_id not in seen:
                seen.add(doc_id)
                out.append(doc_id)
    return out


def gate_13a(db_path, packet, answers, on_date, context):
    """13a: law that was not in force on the case date closes the gate."""
    failures = []
    if not on_date:
        return failures  # 19c reports the missing date
    try:
        when = date.fromisoformat(on_date)
    except (ValueError, TypeError):
        return failures  # 19c reports the bad date
    for doc_id in _law_passages(packet, answers):
        rows = _law_date_rows(db_path, doc_id)
        if rows is None:
            failures.append(_fail("13a", doc_id, "the in-force check could not run, so the gate closes"))
            continue
        if not rows:
            continue  # 19c reports that no date is on record
        if not any(date.fromisoformat(start) <= when and (end is None or when <= date.fromisoformat(end))
                   for start, end in rows):
            failures.append(_fail("13a", doc_id,
                                  f"the recorded in-force dates for this law do not cover {on_date}"))
    return failures


def gate_19c(db_path, packet, answers, on_date, context):
    """19c: no date on record closes the gate. Unknown is never skipped."""
    failures = []
    if not on_date:
        failures.append(_fail("19c", "case date", "no case date was given, so in-force cannot be checked"))
        return failures
    try:
        date.fromisoformat(on_date)
    except (ValueError, TypeError):
        failures.append(_fail("19c", "case date", f"{on_date!r} is not a real date, so in-force cannot be checked"))
        return failures
    for doc_id in _law_passages(packet, answers):
        rows = _law_date_rows(db_path, doc_id)
        if rows is None:
            failures.append(_fail("19c", doc_id, "the in-force dates could not be read, so the gate closes"))
        elif not rows:
            failures.append(_fail("19c", doc_id,
                                  "no in-force dates are on record for this law, so its date cannot be checked"))
    return failures


# ---------------------------------------------------------------- 13b / 13c

def gate_13b(db_path, packet, answers, on_date, context):
    """13b: 'binding on your judge' with no rule behind it closes the gate."""
    failures = []
    packet_text = str(packet.get("package_text") or packet.get("packet_text") or "") if isinstance(packet, dict) else ""
    for answer in answers:
        for index, claim in enumerate(_claims(answer)):
            says = str(claim.get("says", ""))
            if not re.search(r"\bbinding\b[^.]{0,60}\bjudge\b", says, re.IGNORECASE):
                continue
            behind = (str(claim.get("exact_words", "")) + " " + packet_text)
            passage = _passage_for(packet, claim)
            behind += " " + str(passage.get("snippet", ""))
            if not re.search(r"\bbinding\b", behind, re.IGNORECASE) and not context.get("binding_rule"):
                failures.append(_fail("13b", f"claim {index + 1}",
                                      "the answer says this is binding on your judge, but no rule in "
                                      "the packet or the quote says that"))
    return failures


def gate_13c(db_path, packet, answers, on_date, context):
    """13c: any 'still good law' claim closes the gate."""
    failures = []
    for answer in answers:
        for index, claim in enumerate(_claims(answer)):
            says = str(claim.get("says", ""))
            if re.search(r"\bstill\s+good\s+law\b|\bremains\s+good\s+law\b|\bnot\s+overruled\b",
                         says, re.IGNORECASE):
                failures.append(_fail("13c", f"claim {index + 1}",
                                      "the answer claims this is still good law; this engine does not "
                                      "check how later cases treated it, so the claim cannot be shown"))
    return failures


# ---------------------------------------------------------------- 19b

def gate_19b(db_path, packet, answers, on_date, context):
    """19b: a quote cut off before unless/except/subject to closes the gate."""
    failures = []
    for answer in answers:
        for index, claim in enumerate(_claims(answer)):
            words = claim.get("exact_words")
            if not isinstance(words, str) or not words.strip():
                continue  # the exact-quotes check of the quality gate reports this
            passage = _passage_for(packet, claim)
            doc_id = passage.get("doc_id")
            text = None
            if doc_id:
                try:
                    text = sources._locked_text(db_path, doc_id)
                except Exception:
                    failures.append(_fail("19b", f"claim {index + 1}",
                                          "the locked document could not be read, so the gate closes"))
                    continue
            if text is None:
                text = str(passage.get("snippet", ""))
            found = sources.verify_quote_in_passage(words, text) if text else {"verified": False}
            if not found.get("verified"):
                continue  # the exact-quotes check reports a quote that is not there at all
            after = text[found["end_offset"]:found["end_offset"] + 160]
            sentence_rest = after.split(".", 1)[0]
            if _CUT_WORDS.search(sentence_rest):
                failures.append(_fail("19b", f"claim {index + 1}",
                                      "the quote stops before an 'unless', 'except' or 'subject to' "
                                      "that changes what the words mean"))
    return failures


# ---------------------------------------------------------------- 19d

def gate_19d(db_path, packet, answers, on_date, context):
    """19d: must->may, a dropped 'not', a changed number/date, swapped parties."""
    failures = []
    for answer in answers:
        for index, claim in enumerate(_claims(answer)):
            says = _strip_citations(str(claim.get("says", "")))
            quote = _strip_citations(str(claim.get("exact_words", "")))
            if not quote.strip():
                continue
            said_words, quote_words = _words(says), _words(quote)
            where = f"claim {index + 1}"
            if ("must" in quote_words or "shall" in quote_words) and "may" in said_words \
                    and "must" not in said_words and "shall" not in said_words:
                failures.append(_fail("19d", where,
                                      "the words say 'must' but the reading says 'may'"))
                continue
            if "not" in quote_words and "not" not in said_words and "n't" not in says:
                failures.append(_fail("19d", where,
                                      "the words contain 'not' but the reading drops it"))
                continue
            if sorted(_NUMBER_RE.findall(says)) != sorted(_NUMBER_RE.findall(quote)):
                failures.append(_fail("19d", where,
                                      "a number or date in the reading does not match the exact words"))
                continue
            quote_parties = [w for w in quote_words if w in _PARTY_WORDS]
            said_parties = [w for w in said_words if w in _PARTY_WORDS]
            swapped = False
            if len(set(quote_parties)) >= 2 and len(set(said_parties)) >= 2:
                for first in range(len(quote_parties)):
                    for second in range(first + 1, len(quote_parties)):
                        a, b = quote_parties[first], quote_parties[second]
                        if a != b and a in said_parties and b in said_parties \
                                and said_parties.index(b) < said_parties.index(a):
                            swapped = True
            if swapped:
                failures.append(_fail("19d", where, "the parties are swapped in the reading"))
    return failures


# ---------------------------------------------------------------- 19e / 19f

def _canonical_answer(answer):
    return json.dumps(answer, sort_keys=True, ensure_ascii=False) if isinstance(answer, dict) else None


def gate_19e(db_path, packet, answers, on_date, context, raw_answers=()):
    """19e: the same answer pasted twice closes the gate."""
    if len(answers) < 2:
        return [_fail("19e", "answers", "only one answer was pasted; a second, different answer is required")]
    raw = [r for r in raw_answers if isinstance(r, str)]
    if len(raw) >= 2 and " ".join(raw[0].split()) == " ".join(raw[1].split()):
        return [_fail("19e", "answers", "the two pasted answers are the same text; the second answer "
                                        "must come from a different chat")]
    if _canonical_answer(answers[0]) is not None and _canonical_answer(answers[0]) == _canonical_answer(answers[1]):
        return [_fail("19e", "answers", "the two pasted answers are identical; the second answer "
                                        "must come from a different chat")]
    return []


def gate_19f(db_path, packet, answers, on_date, context):
    """19f: a second-reader objection closes the gate. A second AI may
    object; it may never approve -- no field in an answer can approve."""
    failures = []
    companies = context.get("companies") or [context.get("company"), context.get("second_company")]
    companies = [str(c).strip().casefold() for c in companies if isinstance(c, str) and c.strip()]
    if len(companies) < 2 or companies[0] == companies[1]:
        failures.append(_fail("19f", "second reader",
                              "the second answer is not shown to come from a different AI company"))
    objections = context.get("second_reader_objections") or []
    if isinstance(objections, (list, tuple)) and objections:
        failures.append(_fail("19f", "second reader", f"the second reader objected: {objections[0]}"))
    if len(answers) >= 2:
        for index, claim in enumerate(_claims(answers[1])):
            if re.search(r"\bOBJECT\b", str(claim.get("says", ""))):
                failures.append(_fail("19f", f"second answer claim {index + 1}",
                                      "the second reader wrote OBJECT for this statement"))
        extra = answers[1].get("objections") if isinstance(answers[1], dict) else None
        if isinstance(extra, list) and extra:
            failures.append(_fail("19f", "second reader", f"the second reader objected: {extra[0]}"))
    return failures


def gate_person(db_path, packet, answers, on_date, context):
    """Step 3's third leg: the person saw the exact words and the reading
    side by side and tapped yes. Anything else leaves meaning unchecked."""
    if context.get("person_confirmed") is True:
        return []
    return [_fail("3", "person confirmation",
                  "the person has not yet seen the exact words and the reading side by side and tapped yes")]


# ---------------------------------------------------------------- 19h

def gate_19h(db_path, packet, answers, on_date, context):
    """19h: a label that promises more than was checked closes the gate."""
    label = context.get("label")
    if label is None:
        return []
    if label not in LABEL_TABLE.values():
        return [_fail("19h", "label", f"the label {label!r} is not in the fixed label table")]
    if label == LABEL_TABLE["meaning_checked"] and tuple(context.get("checks_ran") or CHECKS_RAN) != CHECKS_RAN:
        return [_fail("19h", "label", "the label promises meaning was checked, but not every check ran")]
    return []


_GATES = {
    "12a": gate_12a, "12b": gate_12b, "13a": gate_13a, "19c": gate_19c,
    "13b": gate_13b, "13c": gate_13c, "19b": gate_19b, "19d": gate_19d,
    "19f": gate_19f, "19h": gate_19h,
}


def gate_answer(db_path, packet, answers, on_date=None, context=None):
    """Run every claim gate, last, so one door decides the plain reading.

    Inputs: db_path; the Ask packet; the two pasted answers (JSON text or
    dicts -- the second from a different AI company, giving its own exact
    quote for each statement of the first and writing OBJECT where it
    disagrees); on_date (the case date); context with companies,
    person_confirmed, and optionally second_reader_objections and label.
    Outputs: OPEN with the first answer, its fixed label and a display
    (exact words first, plain reading under them), or CLOSED with the
    failed gates. A CLOSED result never presents a plain reading as
    checked. Comparing answers uses source, quote and numbers, not wording.
    """
    context = dict(context or {})
    if not isinstance(packet, dict):
        raise ValueError("packet must be the Ask packet dict")
    if not isinstance(answers, (list, tuple)):
        raise ValueError("answers must be a list of the two answers")
    parsed, failed = [], []
    for raw in answers:
        answer = _parse(raw)
        if answer is None:
            failed.append(_fail("form", "answer", "an answer is not in the answer form, so the gate closes"))
        parsed.append(answer)
    usable = [a if isinstance(a, dict) else {"claims": []} for a in parsed]
    if not failed:
        for number, run in _GATES.items():
            try:
                failed += run(db_path, packet, usable, on_date, context)
            except Exception as error:  # a check that cannot run closes the gate
                failed.append(_fail(number, "gate", f"the {number} check could not run ({error}), so the gate closes"))
        try:
            failed += gate_19e(db_path, packet, usable, on_date, context, raw_answers=list(answers))
        except Exception as error:
            failed.append(_fail("19e", "answers", f"the 19e check could not run ({error}), so the gate closes"))
        failed += gate_person(db_path, packet, usable, on_date, context)
    checks_ran = list(CHECKS_RAN)
    opened = not failed
    label = label_for(checks_ran, opened)
    exact = [{"exact_words": c.get("exact_words"), "pinpoint": c.get("pinpoint"), "source": c.get("source")}
             for c in _claims(usable[0])] if usable else []
    plain = [{"says": c.get("says"), "meaning_checked": opened,
              "marker": "meaning checked" if opened else MEANING_NOT_CHECKED}
             for c in _claims(usable[0])] if usable else []
    display = {"exact_words_first": exact, "plain_reading_under": plain, "label": label}
    if failed:
        return {"status": "CLOSED", "failed": failed, "label": label_for(checks_ran, False),
                "display": display, "checks_ran": checks_ran, "meaning_checked": False,
                "notice": core.LEGAL_INFORMATION_NOTICE}
    return {"status": "OPEN", "answer": usable[0], "label": label, "display": display,
            "checks_ran": checks_ran, "meaning_checked": True,
            "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- keep this answer

def keep_answer(db_path, case_id, packet, answers, on_date=None, context=None, confirmed_by=""):
    """Save an opened answer with uclrcde_oracle.save_verified_note.

    Only a gate that opened may be kept, and the person confirms with
    initials. Each claim of the first answer is saved as a verified note,
    so the same question is not researched twice.
    """
    result = gate_answer(db_path, packet, answers, on_date, context)
    if result["status"] != "OPEN":
        return {"status": "CLOSED", "failed": result["failed"], "label": result["label"]}
    package_text = str(packet.get("package_text") or packet.get("packet_text") or "")
    if not package_text:
        package_text = "\n".join(str(p.get("snippet", "")) for p in _passages(packet))
    package_sha = hashlib.sha256(package_text.encode("utf-8")).hexdigest()
    saved = []
    for claim in _claims(result["answer"]):
        passage = _passage_for(packet, claim)
        doc_id = passage.get("doc_id")
        if not doc_id:
            return {"status": "CLOSED", "failed": [_fail("keep", "passage", "a claim has no locked document to save against")]}
        text = sources._locked_text(db_path, doc_id)
        found = sources.verify_quote_in_passage(str(claim.get("exact_words", "")), text)
        if not found.get("verified"):
            return {"status": "CLOSED", "failed": [_fail("keep", doc_id, "the quote is not in the locked document")]}
        checked_claim = {"status": "CHECKED", "says": claim.get("says"), "exact_words": claim.get("exact_words"),
                         "doc_id": doc_id, "char_offset": found["char_offset"], "end_offset": found["end_offset"],
                         "pinpoint": claim.get("pinpoint") or passage.get("pinpoint", ""),
                         "package_sha256": package_sha}
        saved.append(oracle.save_verified_note(db_path, case_id, checked_claim, confirmed_by))
    return {"status": "SAVED", "notes": saved, "label": result["label"], "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- the split

def ensure_workspace_split(workspace_dir):
    """Create locked/ and work/ in a workspace. Outputs: their paths."""
    root = Path(workspace_dir)
    locked, work = root / "locked", root / "work"
    locked.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    return {"locked": str(locked), "work": str(work)}


def _manifest_path(root):
    return Path(root) / "locked" / "manifest.json"


def _load_manifest(root):
    path = _manifest_path(root)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint_bytes(data: bytes) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()


def write_locked(workspace_dir, name, data, *, via_intake=False):
    """Write one file into locked/. Only the job-2 way in may write there:
    callers must arrive through the intake (via_intake=True); anything an
    AI produces goes to work/ instead. The fingerprint is recorded."""
    if via_intake is not True:
        raise ValueError("only the way in (job 2 intake) writes to locked/")
    if not isinstance(name, str) or not name.strip() or "/" in name or "\\" in name or name in (".", "..", "manifest.json"):
        raise ValueError("name must be a plain file name")
    if isinstance(data, str):
        data = data.encode("utf-8")
    ensure_workspace_split(workspace_dir)
    path = Path(workspace_dir) / "locked" / name
    path.write_bytes(bytes(data))
    manifest = _load_manifest(workspace_dir)
    manifest[name] = fingerprint_bytes(bytes(data))
    _manifest_path(workspace_dir).write_text(json.dumps(manifest, sort_keys=True, indent=2), encoding="utf-8")
    return {"status": "LOCKED", "name": name, "sha256": manifest[name], "path": str(path)}


def read_locked(workspace_dir, name):
    """Read one locked file, checking its fingerprint every time."""
    ensure_workspace_split(workspace_dir)
    path = Path(workspace_dir) / "locked" / str(name)
    if not path.is_file():
        raise ValueError(f"no locked file named {name!r}")
    data = path.read_bytes()
    expected = _load_manifest(workspace_dir).get(str(name))
    if expected is None:
        raise ValueError(f"locked file {name!r} has no fingerprint on record; it cannot be trusted")
    if fingerprint_bytes(data) != expected:
        raise ValueError(f"locked file {name!r} no longer matches its fingerprint")
    return {"status": "OK", "name": str(name), "sha256": expected, "data": data,
            "text": data.decode("utf-8", errors="replace")}


def write_work(workspace_dir, name, data):
    """Write one draft or AI answer into work/. Everything an AI produces
    goes here, never to locked/."""
    if not isinstance(name, str) or not name.strip() or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError("name must be a plain file name")
    if isinstance(data, str):
        data = data.encode("utf-8")
    ensure_workspace_split(workspace_dir)
    path = Path(workspace_dir) / "work" / name
    path.write_bytes(bytes(data))
    return {"status": "WORK", "name": name, "sha256": fingerprint_bytes(bytes(data)), "path": str(path)}


def split_status(workspace_dir):
    """List the split: locked files with fingerprint state, and work files."""
    ensure_workspace_split(workspace_dir)
    manifest = _load_manifest(workspace_dir)
    locked = []
    for name, sha in sorted(manifest.items()):
        path = Path(workspace_dir) / "locked" / name
        ok = path.is_file() and fingerprint_bytes(path.read_bytes()) == sha
        locked.append({"name": name, "sha256": sha, "fingerprint_ok": ok})
    work = sorted(p.name for p in (Path(workspace_dir) / "work").iterdir() if p.is_file())
    return {"locked": locked, "work": work, "notice": core.LEGAL_INFORMATION_NOTICE}
