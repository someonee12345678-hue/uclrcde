"""Re-sort search passages for the chatbot packet (B29 job 2, apccs #621).

search_passages finds the right passage far more often than the old exact
phrase search (B25 job 8, idea 1), but the packet kept the search order,
and readers -- people and chatbots alike -- remember the first and last
things best and lose the middle (the U-shaped bias uclrcde_position_bias
was built to measure). This module re-sorts the top passages with what the
engine already knows, then bookends them: strongest first, second
strongest last, the rest in between in strength order. Only the order
changes; the passages' words never do, and the claim gate still checks
every answer against its sources.

The strength score, all standard library, every part stated here:

* term list (#607): +3 for each certified term the search matched on the
  passage, +1 for each uncertified one (shown "not checked" there too);
* the section's own title: +2 for each distinct question word in it;
* the words close together: up to +5 -- the distinct question words found
  in the passage, scaled by how small a window of the passage's words
  covers one of each (all of them in a tight window earns the most);
* in force on the case date: +2 when the passage is in force on that
  date, -3 when it is out of force, 0 when no date is given or the
  passage's dates are not recorded;
* legal rank (#604 idea 2's result -- sorting by legal rank first was
  measured an IMPROVEMENT there, and that test is not repeated here):
  +3 for a primary source (PUBLIC_LAW), +1 otherwise; ties in the total
  are broken by the earlier in-force-from date, then by search order;
* plus the search's own fused score x100, so the search still speaks,
  just not last.

Made-up data only in this file's tests; no model is called here.
"""

from __future__ import annotations

import re

import uclrcde_passages as passages

_WORD_RE = re.compile(r"[A-Za-z0-9']+")


def _words(text: str) -> list:
    return [w for w in _WORD_RE.findall((text or "").casefold()) if len(w) > 1]


def _proximity_points(query_words: list, text: str) -> float:
    """Up to +5: distinct question words present, scaled by the smallest
    window of passage words covering one occurrence of each present word."""
    text_words = _words(text)
    positions: dict[str, list[int]] = {}
    for index, word in enumerate(text_words):
        positions.setdefault(word, []).append(index)
    present = [w for w in dict.fromkeys(query_words) if w in positions]
    if not present:
        return 0.0
    if len(present) == 1:
        return 1.0
    # Smallest window covering one occurrence of every present word.
    best = None
    starts = sorted(pos for w in present for pos in positions[w])
    for start in starts:
        ends = []
        ok = True
        for w in present:
            after = [p for p in positions[w] if p >= start]
            if not after:
                ok = False
                break
            ends.append(after[0])
        if ok:
            window = max(ends) - start + 1
            best = window if best is None else min(best, window)
    if best is None:
        return 1.0
    return min(5.0, 10.0 * len(present) / best)


def _in_force_points(hit: dict, on_date: str | None) -> float:
    if not on_date:
        return 0.0
    start = hit.get("in_force_from") or None
    end = hit.get("in_force_to") or None
    if start is None and end is None:
        return 0.0  # dates not recorded: neither rewarded nor punished
    if start is not None and on_date < start:
        return -3.0
    if end is not None and on_date > end:
        return -3.0
    return 2.0


def passage_strength(query: str, hit: dict, on_date: str | None = None) -> float:
    """One number for one search hit, from the five signals above."""
    query_words = _words(query)
    score = 100.0 * float(hit.get("score") or 0.0)
    for term in hit.get("terms") or []:
        score += 3.0 if term.get("certified") else 1.0
    title_words = set(_words(hit.get("section") or ""))
    score += 2.0 * len({w for w in query_words if w in title_words})
    score += _proximity_points(query_words, hit.get("text") or "")
    score += _in_force_points(hit, on_date)
    score += 3.0 if hit.get("doc_type") in passages._PRIMARY_TYPES else 1.0
    return round(score, 6)


def bookend_order(scored: list) -> list:
    """scored: [(strength, search_index, hit)] already sorted strongest
    first. Returns the hits bookended: strongest first, second strongest
    last, the rest in between in strength order."""
    hits = [hit for _strength, _index, hit in scored]
    if len(hits) <= 2:
        return hits
    return [hits[0]] + hits[2:] + [hits[1]]


def resort_results(query: str, results: list, on_date: str | None = None) -> list:
    """The packet order for one search: each hit annotated with its
    strength, sorted by strength (earlier in-force-from wins a tie, then
    search order), then bookended. The hit dicts themselves are copied,
    never edited in place, and their text is never touched."""
    scored = []
    for index, hit in enumerate(results):
        annotated = {**hit, "strength": passage_strength(query, hit, on_date)}
        scored.append((annotated["strength"], index, annotated))
    scored.sort(key=lambda item: (-item[0],
                                  item[2].get("in_force_from") or "9999",
                                  item[1]))
    return bookend_order(scored)
