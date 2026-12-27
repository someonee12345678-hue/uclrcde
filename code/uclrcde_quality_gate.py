"""Fail-closed quality gate on chatbot answers (apccs #591, bundle B22).

The person pastes the Ask packet into their own chatbot and pastes the answer
back. This gate decides whether anything of that answer may be shown:

    gate_answer(db_path, packet, answers, on_date)

returns {"status": "OPEN", "answer": ...} or
{"status": "CLOSED", "failed": [{"check", "why", "where"}],
 "correction_message": "..."}.

When CLOSED, no part of the answer is in the result: only which checks
failed, in plain words, and a ready correction message to paste back to the
chatbot. Nothing continues on its own after a close.

Checks (any one failing closes the gate): form, traced, exact quotes,
nothing outside the packet, in force, numbers and dates, consistency
(two answers must agree; one answer can never open the gate). The reply
checker is O3 (uclrcde_oracle_engine.check_oracle_reply) when the packet is
a unit packet, and the #538 quote checker, #539 citation resolver and #540
number-claim checker are connected as their own checks below.

Negative controls first: every check must prove, on a known-good made-up
answer built from the packet itself, that it does not reject good answers.
A check that fails its control is reported in "controls_failed" and is not
used to close the gate.

Standard library only. Made-up data only in tests.
"""

import json
import re
from datetime import date

import uclrcde_cite_resolve as cite_resolve
import uclrcde_claim_check as claim_check
import uclrcde_oracle_engine as oracle_engine
import uclrcde_quote_check as quote_check
import uclrcde_sources as sources

REQUIRED_KEYS = {"claims", "not_in_my_files", "missing_from_document", "rules_version_used"}
CLAIM_KEYS = {"says", "source", "exact_words", "pinpoint"}
_NUMBER_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_CITATION_RE = re.compile(r"(?<!\w)(?:\d{4}\s+[A-Z]{2,10}\s+\d{1,6}|[A-Z][\w.]*\s+v\.?\s+[A-Z][\w.]*)")


def _fail(check, why, where):
    return {"check": check, "why": why, "where": where}


def _parse_answer(raw):
    """An answer is a dict (already parsed) or JSON text in the answer form."""
    if isinstance(raw, dict):
        return raw, None
    if not isinstance(raw, str):
        return None, "the answer is not text in the answer form"
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None, "the answer is not valid JSON in the answer form"
    if not isinstance(parsed, dict):
        return None, "the answer is not a JSON object in the answer form"
    return parsed, None


def _check_form(answer):
    failures = []
    if set(answer) != REQUIRED_KEYS:
        failures.append(_fail("form", "the answer form is incomplete: it must carry claims, "
                                      "not_in_my_files, missing_from_document and rules_version_used", "answer"))
        return failures
    if not isinstance(answer["claims"], list):
        return [_fail("form", "claims must be a list", "claims")]
    for index, claim in enumerate(answer["claims"]):
        if not isinstance(claim, dict) or set(claim) != CLAIM_KEYS:
            failures.append(_fail("form", "a claim does not carry says, source, exact_words and pinpoint",
                                  f"claim {index + 1}"))
    return failures


def _passages(packet):
    return packet.get("passages") or []


def _packet_text(packet):
    if isinstance(packet.get("package_text"), str):
        return packet["package_text"]
    parts = []
    for passage in _passages(packet):
        parts.append(str(passage.get("snippet", "")))
    if isinstance(packet.get("packet_text"), str):
        parts.append(packet["packet_text"])
    return "\n".join(parts)


def _check_traced(packet, answer):
    failures = []
    total = len(_passages(packet))
    for index, claim in enumerate(answer["claims"]):
        source = claim.get("source")
        if not isinstance(source, int) or not 1 <= source <= total:
            failures.append(_fail("traced", "a claim does not point to a numbered passage in the packet",
                                  f"claim {index + 1}"))
    return failures


def _check_quotes(db_path, packet, answer):
    failures = []
    passages = _passages(packet)
    for index, claim in enumerate(answer["claims"]):
        words = claim.get("exact_words") or ""
        if not words:
            continue
        source = claim.get("source")
        if not isinstance(source, int) or not 1 <= source <= len(passages):
            continue  # the traced check reports this claim
        passage = passages[source - 1]
        found = sources.verify_quote_in_passage(words, str(passage.get("snippet", "")))
        if not found.get("verified"):
            failures.append(_fail("exact quotes", "a quote does not match its passage word for word",
                                  f"claim {index + 1}"))
            continue
        doc_id = passage.get("doc_id")
        if doc_id and passage.get("pinpoint"):
            result = quote_check.check_quote(db_path, doc_id, words, passage["pinpoint"])
            if result["status"] not in ("MATCH", "MATCH_OTHER_PARAGRAPH"):
                failures.append(_fail("exact quotes", "the quote checker did not confirm the quote "
                                                      "against the locked document", f"claim {index + 1}"))
    return failures


def _check_outside(db_path, packet, answer):
    failures = []
    text = _packet_text(packet)
    for index, claim in enumerate(answer["claims"]):
        for citation in _CITATION_RE.findall(str(claim.get("says", ""))):
            if citation not in text:
                failures.append(_fail("nothing outside the packet",
                                      "the answer names a case or citation that is not in the packet",
                                      f"claim {index + 1}"))
                break
            resolved = cite_resolve.resolve_citation(db_path, citation)
            if resolved["status"] not in ("RESOLVED",):
                failures.append(_fail("nothing outside the packet",
                                      "a citation in the answer does not resolve in the engine's library",
                                      f"claim {index + 1}"))
                break
    version = packet.get("rules_version")
    if version and answer.get("rules_version_used") != version:
        failures.append(_fail("nothing outside the packet",
                              "the answer used a different rules version than the packet", "answer"))
    return failures


def _check_in_force(db_path, packet, answer, on_date):
    failures = []
    if not on_date:
        return failures
    passages = _passages(packet)
    for index, claim in enumerate(answer["claims"]):
        source = claim.get("source")
        if not isinstance(source, int) or not 1 <= source <= len(passages):
            continue
        passage = passages[source - 1]
        if passage.get("doc_id") and passage.get("section"):
            result = sources.check_section_in_force_on(db_path, passage["doc_id"],
                                                       passage["section"], on_date)
            in_force = result.get("in_force", result) if isinstance(result, dict) else result
            if in_force is not True:
                failures.append(_fail("in force", "the law used is not in force on the case date",
                                      f"claim {index + 1}"))
    return failures


def _check_numbers(db_path, packet, answer):
    failures = []
    if packet.get("case_id"):
        recorded = claim_check.check_number_claims(db_path, packet["case_id"])
        if recorded.get("overall") == "BLOCK":
            failures.append(_fail("numbers and dates",
                                  "a recorded number claim for this case does not recompute equal",
                                  "case"))
    text = _packet_text(packet)
    packet_numbers = set(_NUMBER_RE.findall(text))
    for index, claim in enumerate(answer["claims"]):
        said = f"{claim.get('says', '')} {claim.get('exact_words', '')}"
        for token in _DATE_RE.findall(said):
            try:
                date.fromisoformat(token)
            except ValueError:
                failures.append(_fail("numbers and dates", "a date in the answer is not a real date",
                                      f"claim {index + 1}"))
        for token in _NUMBER_RE.findall(said):
            if token not in packet_numbers:
                failures.append(_fail("numbers and dates",
                                      "a number in the answer does not match the packet; numbers are "
                                      "recomputed by the engine, never taken from the answer",
                                      f"claim {index + 1}"))
                break
    return failures


def _claim_key(claim):
    return (re.sub(r"\s+", " ", str(claim.get("says", "")).strip().lower()),
            claim.get("source"), claim.get("exact_words"), claim.get("pinpoint"))


def _check_consistency(first, second):
    if sorted(_claim_key(c) for c in first["claims"]) != sorted(_claim_key(c) for c in second["claims"]):
        return [_fail("consistency", "the two answers disagree on a claim, label or number; "
                                     "the worst disagreement closes the gate, never an average", "answer")]
    if first.get("rules_version_used") != second.get("rules_version_used"):
        return [_fail("consistency", "the two answers used different rules versions", "answer")]
    return []


def _check_o3(db_path, packet, raw_answers):
    """O3 reply check, when the packet is a unit packet. Returns failures."""
    if not all(key in packet for key in ("packet_text", "packet_sha256", "units")):
        return []
    failures = []
    for raw in raw_answers:
        if not isinstance(raw, str):
            continue
        result = oracle_engine.check_oracle_reply(db_path, packet, raw)
        if result["status"] != "ACCEPTED":
            failures.append(_fail("O3 reply check", "the O3 reply checker did not accept the answer", "answer"))
    return failures


def _control_answer(packet):
    """A known-good made-up answer built from the packet itself: every claim
    quotes its passage word for word and points at it."""
    claims = []
    for number, passage in enumerate(_passages(packet), 1):
        claims.append({"says": "The passage says what it says.",
                       "source": number,
                       "exact_words": str(passage.get("snippet", "")),
                       "pinpoint": passage.get("pinpoint", f"para {number}")})
    return {"claims": claims, "not_in_my_files": [], "missing_from_document": [],
            "rules_version_used": packet.get("rules_version", "")}


def _run_controls(db_path, packet, on_date):
    """Run each per-answer check on the control answer. Returns (usable, failed_names)."""
    control = _control_answer(packet)
    checks = {
        "form": lambda: _check_form(control),
        "traced": lambda: _check_traced(packet, control),
        "exact quotes": lambda: _check_quotes(db_path, packet, control),
        "nothing outside the packet": lambda: _check_outside(db_path, packet, control),
        "in force": lambda: _check_in_force(db_path, packet, control, on_date),
        "numbers and dates": lambda: _check_numbers(db_path, packet, control),
    }
    failed = []
    for name, run in checks.items():
        try:
            if run():
                failed.append(name)
        except Exception:
            failed.append(name)
    if _check_consistency(control, control):
        failed.append("consistency")
    return failed


def _correction_message(failed):
    lines = ["Your last answer could not be used, for these reasons:"]
    for item in failed:
        lines.append(f"- {item['check']}: {item['why']} ({item['where']})")
    lines.append("Please answer again using only the material in the packet, quote it word for "
                 "word, point every claim at its numbered passage, and use the answer form exactly.")
    return "\n".join(lines)


def gate_answer(db_path, packet, answers, on_date=None):
    """Decide whether a chatbot answer may be shown. See the module docstring.

    Inputs: db_path; packet (the Ask packet: passages, and optionally a unit
    packet's packet_text/packet_sha256/units and rules_version); answers (the
    two answers, as JSON text or dicts — a single answer can never open the
    gate); on_date (the case date, YYYY-MM-DD, or None).
    Outputs: OPEN with the first answer, or CLOSED with the failed checks and
    a correction message. A CLOSED result never contains answer text.
    """
    if not isinstance(packet, dict):
        raise ValueError("packet must be the Ask packet dict")
    if not isinstance(answers, (list, tuple)):
        raise ValueError("answers must be a list of the two answers")
    controls_failed = _run_controls(db_path, packet, on_date)
    usable = lambda name: name not in controls_failed

    failed = []
    parsed = []
    for raw in answers:
        answer, problem = _parse_answer(raw)
        if problem:
            failed.append(_fail("malformed", problem, "answer"))
            parsed.append(None)
        else:
            parsed.append(answer)
    if len(answers) < 2:
        failed.append(_fail("consistency", "one answer alone can never open the gate; "
                                          "a second answer to the same packet is required", "answer"))
    if not failed:
        first, second = parsed[0], parsed[1]
        if usable("form"):
            failed += _check_form(first) + _check_form(second)
        if not failed:
            for name, run in (
                ("traced", lambda a: _check_traced(packet, a)),
                ("exact quotes", lambda a: _check_quotes(db_path, packet, a)),
                ("nothing outside the packet", lambda a: _check_outside(db_path, packet, a)),
                ("in force", lambda a: _check_in_force(db_path, packet, a, on_date)),
                ("numbers and dates", lambda a: _check_numbers(db_path, packet, a)),
            ):
                if usable(name):
                    failed += run(first) + run(second)
            if usable("consistency"):
                failed += _check_consistency(first, second)
            failed += _check_o3(db_path, packet, answers)
    if failed:
        return {"status": "CLOSED", "failed": failed,
                "correction_message": _correction_message(failed),
                "controls_failed": controls_failed}
    return {"status": "OPEN", "answer": parsed[0], "controls_failed": controls_failed}


# ---------------------------------------------------------------- B25 job 1: three holes in the live gate closed
# Existing bytes above are unchanged; these later definitions replace the earlier ones when the module loads.
# 1. Real Ask packets carry pinpoints such as "line 2, characters 25-39", which name no paragraph. The paragraph
#    checker refuses that wording, so the exact-quotes check failed its own control and was skipped.
# 2. A checker that failed its own control was switched off. A broken checker now closes the gate.
# 3. A claim with no quote at all went through. A claim now needs exact words.

_PARAGRAPH_PINPOINT_RE = re.compile(r"\bpara(?:graph)?\b", re.IGNORECASE)
_B25_PREV_GATE_ANSWER = gate_answer


def _check_quotes(db_path, packet, answer):
    """Every quote must match its passage and the locked document, whatever form the pinpoint takes."""
    failures = []
    passages = _passages(packet)
    for index, claim in enumerate(answer["claims"]):
        words, source = claim.get("exact_words"), claim.get("source")
        if not isinstance(words, str) or not words.strip():
            failures.append(_fail("exact quotes", "a claim gives no exact words from the packet",
                                  f"claim {index + 1}"))
            continue
        if not isinstance(source, int) or not 1 <= source <= len(passages):
            continue  # the traced check reports this claim
        passage = passages[source - 1]
        if not sources.verify_quote_in_passage(words, str(passage.get("snippet", ""))).get("verified"):
            failures.append(_fail("exact quotes", "a quote does not match its passage word for word",
                                  f"claim {index + 1}"))
            continue
        doc_id, pinpoint = passage.get("doc_id"), passage.get("pinpoint")
        if not doc_id or not pinpoint:
            continue
        if _PARAGRAPH_PINPOINT_RE.search(str(pinpoint)):
            confirmed = quote_check.check_quote(db_path, doc_id, words, pinpoint)["status"] in (
                "MATCH", "MATCH_OTHER_PARAGRAPH")
        else:
            confirmed = sources.verify_quote_in_locked_document(db_path, doc_id, words).get("verified") is True
        if not confirmed:
            failures.append(_fail("exact quotes", "the quote checker did not confirm the quote "
                                                  "against the locked document", f"claim {index + 1}"))
    return failures


def gate_answer(db_path, packet, answers, on_date=None):
    """The gate as before, except that a checker which fails its own known-good answer closes it.

    Inputs, outputs and errors: as the earlier gate_answer. A broken checker is reported as "checker down".
    """
    result = _B25_PREV_GATE_ANSWER(db_path, packet, answers, on_date)
    broken = [_fail("checker down", f"the {name} check failed its own test, so nothing can be opened", "gate")
              for name in result["controls_failed"]]
    if not broken:
        return result
    failed = broken + result.get("failed", [])
    return {"status": "CLOSED", "failed": failed, "correction_message": _correction_message(failed),
            "controls_failed": result["controls_failed"]}


# ---------------------------------------------------------------- B25 job 3: the claim gate runs last (apccs #599)
# Existing bytes above are unchanged. The quality gate above decides whether
# the exact words may be shown. The claim gate (uclrcde_claim_gate) then
# decides whether the plain reading of those words may be shown as
# meaning-checked: one door for the reading, decided last.

def gate_answer_with_claims(db_path, packet, answers, on_date=None, context=None):
    """Quality gate first, claim gates last. Outputs: the quality result
    plus "claim_gate", its fixed "label" and its "display" (exact words
    first, the plain reading under them, marked 'meaning not checked'
    until the claim gate opens)."""
    import uclrcde_claim_gate as claim_gate

    result = gate_answer(db_path, packet, answers, on_date)
    claim_result = claim_gate.gate_answer(db_path, packet, answers, on_date, context)
    return {**result, "claim_gate": claim_result, "label": claim_result["label"],
            "display": claim_result["display"], "meaning_checked": claim_result["meaning_checked"]}
