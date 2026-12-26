"""Say what it is, and the small ones (apccs #612, bundle B26 job 7).

The AI label that cannot be turned off, the honest words for a checker
AI disagreeing, "When do I need a lawyer?", using AI in court, "Can I
trust this website?", the feedback form with names and numbers taken
out first, translation marked DRAFT, and the screen-reader / large-text
walk over every screen.

The lawyer list starts from two pages read firsthand on 2026-12-26:
the BC Provincial Court's "Finding a lawyer or getting legal advice"
and the People's Law School's "What Is Unbundling?". The AI-in-court
words are the same court's, from its "Courtroom procedures, conduct
and customs" page, also read firsthand that day. Nothing here is
advice; every entry names its source so a person can check it.

Inputs: plain values and the app's own page text. Outputs: plain
dicts. Errors: ValueError with an SY_ code.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser

import uclrcde_privacy as privacy

AI_LABEL = "This is AI. It is not a second opinion, and it is not a qualified one."
DISAGREE_LINE = "Another AI program disagrees."
DISAGREE_NOTE = ("That means one program's check failed. It does not mean a "
                 "person reviewed or approved anything.")
_CHECKED = "2026-12-26"

# Every screen that can show text a program generated or checked as an
# answer. "page" screens carry the label in the page itself, where it
# cannot be turned off; "generated" screens are built by a function and
# the workspace layer appends the label to what it returns.
AI_TEXT_SCREENS = (
    {"id": "askbox", "name": "Ask in your own words", "where": "page"},
    {"id": "answerbox", "name": "Answer their paper", "where": "page"},
    {"id": "prepbox", "name": "Be ready for anything (practise)", "where": "page"},
    {"id": "lesson", "name": "Teach me (the lesson page)", "where": "generated"},
)

_COURT_FINDING = {
    "name": "Finding a lawyer or getting legal advice",
    "owner": "Provincial Court of British Columbia",
    "url": "https://provincialcourt.bc.ca/navigating-court-case/information-all-types-cases/finding-lawyer-or-getting-legal-advice",
    "checked": _CHECKED,
}
_PLS_UNBUNDLING = {
    "name": "What Is Unbundling?",
    "owner": "People's Law School (Unbundled Legal Services)",
    "url": "https://unbundlinglaw.peopleslawschool.ca/what-is-unbundling/",
    "checked": _CHECKED,
}
_COURTROOM = {
    "name": "Courtroom procedures, conduct and customs",
    "owner": "Provincial Court of British Columbia",
    "url": "https://provincialcourt.bc.ca/navigating-court-case/information-all-types-cases/courtroom-basics/courtroom-procedures-conduct-and-customs",
    "checked": _CHECKED,
}

_LAWYER_LIST = (
    {"situation": "The other side has a lawyer and you do not",
     "reason": "The judge has to stay fair to both sides and cannot give you legal advice, so the gap is yours to close.",
     "who": "Family duty counsel at the courthouse today (free, from Legal Aid BC), or a lawyer for your whole case.",
     "source": _COURT_FINDING},
    {"situation": "Child protection is part of your case",
     "reason": "Different rules and short timelines apply, and Legal Aid BC covers some child protection matters.",
     "who": "Legal Aid BC — phone to find out if you qualify; duty counsel can advise early in the case.",
     "source": _COURT_FINDING},
    {"situation": "You are about to sign an agreement",
     "reason": "Advice on an agreement before you sign it is one of the parts a lawyer can do on its own; after you sign, the words bind you.",
     "who": "A lawyer for that one part only (unbundled). The People's Law School directory lists BC lawyers who offer it.",
     "source": _PLS_UNBUNDLING},
    {"situation": "A court date or deadline is close and you do not know the next step",
     "reason": "Duty counsel give legal advice early in court proceedings to people who do not have a lawyer.",
     "who": "Family duty counsel at the courthouse, today; Family LawLine by phone for some family issues.",
     "source": _COURT_FINDING},
    {"situation": "You cannot afford a lawyer for the whole case",
     "reason": "Help is not all or nothing: you can pay a lawyer for the parts you cannot do yourself — an opinion on your case, drafting one document, coaching, or appearing once — and stay in control of the rest. Take the People's Law School self-assessment to see if unbundling fits you.",
     "who": "The BC Family Law Unbundling Roster or the People's Law School directory; Legal Aid BC may pay for some unbundled family services if you qualify.",
     "source": _PLS_UNBUNDLING},
    {"situation": "One paper decides a lot and you do not understand it (an affidavit, a financial statement, an order)",
     "reason": "Drafting and document help is a standard unbundled part; a mistake in a sworn paper is hard to undo.",
     "who": "A lawyer for that document only (unbundled), before you file or swear it.",
     "source": _PLS_UNBUNDLING},
)


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: an SY_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def lawyer_list() -> dict:
    """'When do I need a lawyer?' — the list, each with its reason, who
    to call today, and the page it came from."""
    return {"entries": [dict(entry) for entry in _LAWYER_LIST],
            "note": "You are not required to have a lawyer in any court case. "
                    "This list is information, not advice."}


def ai_in_court() -> dict:
    """Using AI in court, from the court's own page: disclose when
    asked, and the court suggests saying so anyway. Shown before
    anything is printed."""
    return {
        "must": "Lawyers and litigants must disclose the extent of their use of AI "
                "when asked by the judge or judicial justice.",
        "suggestion": "The court suggests saying so anyway, without being asked.",
        "line_you_can_use": "I used an AI program to help me prepare. I checked "
                            "its work against the court's own rules and the "
                            "papers in my case.",
        "show_before_printing": True,
        "source": _COURTROOM,
    }


def annotate_gate(result: dict) -> dict:
    """The checker rule for the gate result: when a checker program
    objects (the gate is CLOSED), the result carries the honest line —
    'Another AI program disagrees.' — and never the words reviewed or
    approved for that disagreement."""
    gate = result.get("gate") if isinstance(result, dict) else None
    if isinstance(gate, dict) and gate.get("status") == "CLOSED":
        gate["checker_line"] = DISAGREE_LINE
        gate["checker_note"] = DISAGREE_NOTE
    return result


def check_labels(page_html: str) -> dict:
    """Walk every screen that can show AI text and check the label is
    there, in the page, where it cannot be turned off. A screen whose
    label is missing is named."""
    problems: list[str] = []
    checked: list[str] = []
    for screen in AI_TEXT_SCREENS:
        if screen["where"] != "page":
            continue
        marker = f'id="{screen["id"]}"'
        start = page_html.find(marker)
        if start < 0:
            problems.append(f"{screen['name']}: the screen itself is missing")
            continue
        next_div = page_html.find('<div id="', start + len(marker))
        next_section = page_html.find("<section", start + len(marker))
        ends = [pos for pos in (next_div, next_section) if pos > 0]
        window = page_html[start:min(ends) if ends else len(page_html)]
        if AI_LABEL in window:
            checked.append(screen["name"])
        else:
            problems.append(f"{screen['name']}: the AI label is missing")
    return {"ok": not problems, "checked": checked, "problems": problems,
            "label": AI_LABEL}


def trust_checks(entry: dict) -> dict:
    """'Can I trust this website?' — the court's four checks, answered
    from what is stored about the entry: is it about BC, who wrote it,
    are they qualified, and what is its date. Anything not stored is
    NOT CHECKED, never guessed."""
    if not isinstance(entry, dict) or not entry.get("id"):
        raise _bad("SY_NO_ENTRY", "trust checks need a stored library entry")
    level = str(entry.get("level", ""))
    note = str(entry.get("note", "")) + " " + str(entry.get("not_covers", ""))
    if "nothing about BC" in note:
        about_bc: bool | None = False
    elif "BC" in level or "British Columbia" in level:
        about_bc = True
    else:
        about_bc = None
    owner = entry.get("owner") or None
    kind = entry.get("kind")
    qualified = True if kind in ("COURT", "GOVERNMENT", "LEGAL_AID") else None
    checked = entry.get("checked") or None
    checks = [
        {"check": "Is it about BC?", "answer": _yes_no_unknown(about_bc)},
        {"check": "Who wrote it?", "answer": owner or "NOT CHECKED"},
        {"check": "Are they qualified?", "answer": _yes_no_unknown(qualified)},
        {"check": "What is its date?", "answer": checked or "NOT CHECKED"},
    ]
    return {"entry_id": entry["id"], "name": entry.get("name"), "checks": checks,
            "rule": "Four checks from the Provincial Court's guidance. "
                    "A NOT CHECKED answer means the stored entry does not say — check the page itself."}


def _yes_no_unknown(value) -> str:
    """Inputs: True, False or None. Outputs: YES, NO or NOT CHECKED."""
    if value is True:
        return "YES"
    if value is False:
        return "NO"
    return "NOT CHECKED"


def feedback_preview(text: str, names: list, terms: list) -> dict:
    """The feedback form (function 47): names and numbers are taken out
    first, using the engine's own privacy redaction, and the person
    sees exactly what will be sent before anything is sent. Nothing is
    sent by this function."""
    if not isinstance(text, str) or not text.strip():
        raise _bad("SY_NO_FEEDBACK", "the feedback is empty")
    settings = privacy.load_privacy_settings(json.dumps(
        {"names": list(names), "terms": list(terms)}))
    redacted = privacy.build_redacted_copy(text, settings, [])
    return {"send_text": redacted["text"], "removed": redacted["replaced"],
            "kept": redacted["kept"],
            "note": "This is exactly what will be sent. Names and numbers "
                    "were taken out first. Nothing has been sent yet."}


def translation_view(english: str, translated: str, language: str) -> dict:
    """Translation (function 19): always marked DRAFT, the English
    always beside it, and the English is what counts."""
    if not english or not translated or not language:
        raise _bad("SY_BAD_TRANSLATION", "a translation needs the English, the translation and the language")
    return {"draft": True, "banner": "DRAFT — the English is what counts.",
            "language": language, "english": english, "translated": translated,
            "for_court": False,
            "rule": "No translated text goes into a document for the court "
                    "without a person who speaks both languages checking it."}


class _Walk(HTMLParser):
    """Collect every control with the name a screen reader would say."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.labels: dict[str, str] = {}
        self.controls: list[dict] = []
        self.screens: list[str] = []
        self._label_for: str | None = None
        self._label_inside: list[int] = []
        self._in_label = False
        self._button: dict | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div" and attrs.get("id"):
            self.screens.append(attrs["id"])
        if tag == "label":
            self._label_for = attrs.get("for")
            self._label_inside = []
            self._in_label = True
            self._text = []
        if tag == "button":
            self._button = {"tag": "button", "id": attrs.get("id"),
                            "aria": attrs.get("aria-label"), "text": ""}
            self._text = []
        if tag in ("input", "select", "textarea"):
            self.controls.append({"tag": tag, "id": attrs.get("id"),
                                  "aria": attrs.get("aria-label"),
                                  "label_for": None, "text": ""})
            if self._in_label:
                self._label_inside.append(len(self.controls) - 1)

    def handle_data(self, data):
        if self._in_label or self._button:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "label" and self._in_label:
            text = " ".join("".join(self._text).split())
            if self._label_for:
                self.labels[self._label_for] = text
            for index in self._label_inside:
                if not self.controls[index].get("text"):
                    self.controls[index]["text"] = text
            self._label_for = None
            self._in_label = False
        if tag == "button" and self._button:
            self._button["text"] = " ".join("".join(self._text).split())
            self.controls.append(self._button)
            self._button = None


def screen_reader_walk(page_html: str) -> dict:
    """Walk every screen the way a screen reader would: each control
    with the name it would say. A control with no name is a problem.
    Also checks the two large-text basics: a viewport line is present
    and no style traps content in a fixed box that clips it."""
    walk = _Walk()
    walk.feed(page_html)
    problems: list[str] = []
    named: list[dict] = []
    for control in walk.controls:
        name = (control.get("aria") or control.get("text")
                or walk.labels.get(control.get("id") or "", ""))
        if control["tag"] == "input" and not name:
            name = walk.labels.get(control.get("id") or "", "")
        named.append({"tag": control["tag"], "id": control.get("id"), "name": name})
        if not name:
            problems.append(f"a {control['tag']} (id={control.get('id')}) has no name a screen reader could say")
    if 'name="viewport"' not in page_html:
        problems.append("the page has no viewport line, so large text cannot scale it")
    if "overflow:hidden" in page_html.replace(" ", "") or "overflow: hidden" in page_html:
        problems.append("a style hides overflow, which can cut text off at 200 percent")
    return {"screens": walk.screens, "controls": named, "problems": problems,
            "ok": not problems}
