"""Calibration for the Gate 3 suggestion confidence and its second reader.

Bundle B29, job 1 (apccs issue #621). Standard library only. Every case in
this file is MADE UP: the generator invents a checker that is overconfident
in a known way, plus a second reader that objects to most of the checker's
mistakes and to a few of its right answers. No real matter, no real person,
no real model output is used anywhere here.

What this answers, with numbers:

* A reliability table: when the checker says "I am X sure", how often is it
  actually right? (Stated confidence beside the real rate, bin by bin.)
* A corrected confidence: the bin's real rate, made monotone, so a higher
  stated score never maps to a lower corrected one.
* A cutoff: the lowest corrected confidence at which a case may be shown as
  "sure" while the cases that pass still almost never include a mistake --
  where "almost never" is MISTAKE_TARGET (2 in 100) measured on the training
  two-thirds, with the second reader's objection also keeping a case out of
  "sure" (gate 19f: an objection closes the gate).
* The honest verdict on the held-out third, which the cutoff never saw:
  KEEP the score with the cutoff, DROP the score, or UNDECIDED.

The display rule that follows from it: never show a raw score. Show "sure"
(corrected confidence at or above the cutoff and no second-reader
objection), "not sure" (checked, but below the cutoff or objected to), or
"not checked" (no suggestion, or no confidence in it). The gate stays
fail-closed: nothing in this file can open a gate; it only labels how much
a suggestion's confidence deserves to be trusted.
"""

from __future__ import annotations

import random
from typing import Any, Iterable, Optional

import uclrcde_decisions as decisions

LABEL_SURE = "sure"
LABEL_NOT_SURE = "not sure"
LABEL_NOT_CHECKED = "not checked"

# A case may be shown "sure" only if, on the training cases, at most this
# share of the "sure" cases were mistakes.
MISTAKE_TARGET = 0.02
# And only if at least this many training cases stand behind the cutoff, so
# a lucky handful cannot set it.
MIN_SURE_CASES = 30

# The made-up checker and second reader. These rates are INVENTED to build
# the measuring tool; they are not measurements of any real checker.
CASE_COUNT = 300
CASE_SEED = 20261226
SECOND_READER_CATCH = 0.85   # share of the checker's mistakes it objects to
SECOND_READER_FALSE = 0.05   # share of right answers it objects to anyway

# Stated-confidence bins for the reliability table.
BINS = ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01))


def _bin_of(stated: float) -> tuple:
    for lo, hi in BINS:
        if lo <= stated < hi:
            return (lo, hi)
    return BINS[-1] if stated >= BINS[-1][0] else BINS[0]


def make_made_up_cases(count: int = CASE_COUNT, seed: int = CASE_SEED) -> list:
    """Deterministic made-up cases: a stated confidence, whether the
    checker was right, and whether the second reader objected.

    The invented checker is overconfident on purpose: its real chance of
    being right is the stated confidence squared (says 0.9, right 81 times
    in 100; says 0.7, right 49 in 100). The invented second reader objects
    to SECOND_READER_CATCH of its mistakes and SECOND_READER_FALSE of its
    right answers. Same seed, same cases, every run.
    """
    rng = random.Random(seed)
    cases = []
    for _ in range(count):
        stated = round(0.5 + 0.49 * rng.random(), 2)
        correct = rng.random() < stated ** 2
        objection = rng.random() < (SECOND_READER_FALSE if correct else SECOND_READER_CATCH)
        cases.append({"stated": stated, "correct": bool(correct), "objection": bool(objection)})
    return cases


def split_cases(cases: list) -> tuple:
    """The training two-thirds and the held-out third, in order."""
    cut = (2 * len(cases)) // 3
    return cases[:cut], cases[cut:]


def reliability_table(cases: Iterable) -> list:
    """One row per bin: how many cases, what the checker said on average,
    and how often it was actually right."""
    cases = list(cases)
    rows = []
    for lo, hi in BINS:
        sel = [c for c in cases if _bin_of(c["stated"]) == (lo, hi)]
        rows.append({
            "bin": (lo, hi),
            "count": len(sel),
            "mean_stated": (sum(c["stated"] for c in sel) / len(sel)) if sel else None,
            "accuracy": (sum(1 for c in sel if c["correct"]) / len(sel)) if sel else None,
        })
    return rows


def fit_correction(train: list) -> dict:
    """Map each bin to its training accuracy, pooled so the map never goes
    down as the stated score goes up (weighted pool-adjacent-violators)."""
    stack = []  # [accuracy, count, [bins]]
    for row in reliability_table(train):
        if not row["count"]:
            continue
        stack.append([row["accuracy"], row["count"], [row["bin"]]])
        while len(stack) >= 2 and stack[-2][0] > stack[-1][0]:
            acc2, n2, bins2 = stack.pop()
            acc1, n1, bins1 = stack.pop()
            stack.append([(acc1 * n1 + acc2 * n2) / (n1 + n2), n1 + n2, bins1 + bins2])
    correction = {}
    for acc, _n, bins in stack:
        for b in bins:
            correction[b] = acc
    return correction


def corrected_confidence(stated: float, correction: dict) -> Optional[float]:
    return correction.get(_bin_of(stated))


def expected_calibration_error(cases: list, correction: Optional[dict] = None) -> float:
    """Average gap between confidence and the real rate, weighted by bin
    size. With no correction, the stated confidence is used as-is."""
    cases = list(cases)
    if not cases:
        return 0.0
    total = 0.0
    for row in reliability_table(cases):
        if not row["count"]:
            continue
        conf = row["mean_stated"] if correction is None else correction.get(row["bin"])
        if conf is None:
            continue
        total += (row["count"] / len(cases)) * abs(conf - row["accuracy"])
    return total


def _sure_cases(cases: list, correction: dict, cutoff: float, use_second_reader: bool) -> list:
    out = []
    for c in cases:
        corrected = corrected_confidence(c["stated"], correction)
        if corrected is None or corrected < cutoff:
            continue
        if use_second_reader and c["objection"]:
            continue
        out.append(c)
    return out


def _mistake_rate(cases: list) -> Optional[float]:
    if not cases:
        return None
    return sum(1 for c in cases if not c["correct"]) / len(cases)


def choose_cutoff(train: list, correction: dict) -> Optional[float]:
    """The lowest corrected confidence whose training "sure" set (second
    reader included) has at most MISTAKE_TARGET mistakes and at least
    MIN_SURE_CASES cases. None when no cutoff earns it."""
    for cutoff in sorted(set(correction.values())):
        sure = _sure_cases(train, correction, cutoff, use_second_reader=True)
        rate = _mistake_rate(sure)
        if rate is not None and len(sure) >= MIN_SURE_CASES and rate <= MISTAKE_TARGET:
            return cutoff
    return None


def confidence_label(corrected: Optional[float], cutoff: Optional[float],
                     *, checked: bool, objection: bool = False) -> str:
    """The only three things a person is ever shown. Fail-closed: anything
    short of a checked, uncorrected-risk-free pass is not "sure"."""
    if not checked or corrected is None:
        return LABEL_NOT_CHECKED
    if objection:
        return LABEL_NOT_SURE
    if cutoff is not None and corrected >= cutoff:
        return LABEL_SURE
    return LABEL_NOT_SURE


def calibrate(cases: Optional[list] = None) -> dict:
    """Run the whole measurement on the made-up cases and report it,
    including the held-out third the cutoff never saw."""
    if cases is None:
        cases = make_made_up_cases()
    train, held_out = split_cases(cases)
    correction = fit_correction(train)
    cutoff = choose_cutoff(train, correction)

    train_sure = _sure_cases(train, correction, cutoff, True) if cutoff is not None else []
    held_sure = _sure_cases(held_out, correction, cutoff, True) if cutoff is not None else []
    first_only = None
    if cutoff is not None:
        first_only = _mistake_rate(_sure_cases(held_out, correction, cutoff, False))

    ece_before = expected_calibration_error(held_out)
    ece_after = expected_calibration_error(held_out, correction)
    held_rate = _mistake_rate(held_sure)

    if cutoff is None:
        recommendation = "DROP"
        why = ("no corrected-confidence cutoff keeps the training mistakes "
               "among 'sure' cases at or under the target; the raw score "
               "should be dropped and only 'not sure' / 'not checked' shown")
    elif held_rate is not None and held_rate <= MISTAKE_TARGET:
        recommendation = "KEEP"
        why = ("the cutoff chosen on the training two-thirds also holds on "
               "the held-out third, and the corrected confidence is closer "
               "to the real rate than the raw score")
    else:
        recommendation = "UNDECIDED"
        why = ("a cutoff meets the target on the training two-thirds, but "
               "the held-out third still shows mistakes among 'sure' cases "
               "above the target; keep the corrected score and the labels, "
               "do not trust 'sure' yet, and rerun with more made-up cases")

    return {
        "case_count": len(cases),
        "train_count": len(train),
        "held_out_count": len(held_out),
        "made_up_rates": {
            "checker": "right with probability stated^2 (invented)",
            "second_reader_catch": SECOND_READER_CATCH,
            "second_reader_false_objection": SECOND_READER_FALSE,
        },
        "reliability_table_train": reliability_table(train),
        "reliability_table_held_out": reliability_table(held_out),
        "correction": {f"{lo:.1f}-{hi:.1f}": acc for (lo, hi), acc in sorted(correction.items())},
        "ece_held_out_before": ece_before,
        "ece_held_out_after": ece_after,
        "mistake_target": MISTAKE_TARGET,
        "cutoff": cutoff,
        "train_sure_count": len(train_sure),
        "train_sure_mistake_rate": _mistake_rate(train_sure),
        "held_out_sure_count": len(held_sure),
        "held_out_sure_mistake_rate": held_rate,
        "held_out_sure_mistake_rate_first_reader_only": first_only,
        "recommendation": recommendation,
        "recommendation_reason": why,
        "notice": decisions.LEGAL_INFORMATION_NOTICE if hasattr(decisions, "LEGAL_INFORMATION_NOTICE")
                  else "Information, not legal advice.",
    }


_STANDARD = None
_STANDARD_FIT = None


def standard_calibration() -> dict:
    """The calibration over the standard made-up cases, computed once."""
    global _STANDARD
    if _STANDARD is None:
        _STANDARD = calibrate()
    return _STANDARD


def _standard_fit() -> tuple:
    """(correction, cutoff) fitted on the standard cases' training split."""
    global _STANDARD_FIT
    if _STANDARD_FIT is None:
        train, _held = split_cases(make_made_up_cases())
        correction = fit_correction(train)
        _STANDARD_FIT = (correction, choose_cutoff(train, correction))
    return _STANDARD_FIT


def calibrated_suggestion(point_text: str, quote: str, page: str, data_class: Any,
                          *, second_reader_objected: bool = False, **kwargs) -> dict:
    """suggest_gate3_tag with the calibrated label added. The suggestion is
    unchanged; two fields ride along: corrected_confidence (None when the
    suggestion carries no confidence) and confidence_label -- one of
    "sure", "not sure", "not checked". Fail-closed: any problem at all and
    the label is "not checked"."""
    suggestion = decisions.suggest_gate3_tag(point_text, quote, page, data_class, **kwargs)
    correction, cutoff = _standard_fit()
    confidence = suggestion.get("confidence")
    if confidence is None or suggestion.get("tag") is None:
        suggestion["corrected_confidence"] = None
        suggestion["confidence_label"] = LABEL_NOT_CHECKED
        return suggestion
    corrected = corrected_confidence(float(confidence), correction)
    suggestion["corrected_confidence"] = corrected
    suggestion["confidence_label"] = confidence_label(
        corrected, cutoff, checked=True, objection=second_reader_objected)
    return suggestion
