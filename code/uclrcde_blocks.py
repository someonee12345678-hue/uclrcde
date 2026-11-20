"""Text blocks inside Form 2 and affidavits, page numbers and exhibit labels (Batch LS-L).

A locked original is cut into blocks (headings, numbered paragraphs, sub-paragraphs, exhibit
stamps, a jurat, page numbers) whose offsets point at its exact words. The map is kept in an
add-only table and says plainly whether a person has reviewed it. A checker finds a missing
jurat, an unstamped exhibit, a skipped paragraph number or a missing part. Another checker reads
the lines of any OCR engine and shows anything uncertain to a person. No AI model is used and
nothing is written to a file. Information only; this is not legal advice.

Inputs: text, a database path and the values named in each function.
Outputs: plain dicts.
Errors: ValueError whose message starts with a BL_ code.
"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from datetime import date, datetime, timezone

import uclrcde_core as core

MAX_TEXT = 2_000_000
FORM_KINDS = ("FORM_2", "AFFIDAVIT", "OTHER")
BLOCK_KINDS = ("PAGE_NUMBER", "EXHIBIT_STAMP", "JURAT", "PARAGRAPH", "SUBPARAGRAPH", "HEADING", "OTHER")
LINE_KINDS = ("TEXT", "HANDWRITING", "STAMP", "PICTURE")
NOT_CHECKED_LINE = "NOT CHECKED: no person has reviewed this block map."
ENGINE_LINE = "none: this checker reads any engine's lines"
DEFAULT_MIN_CONFIDENCE = 0.8
BY_EYE = {"HANDWRITING": "handwriting: check it by eye", "STAMP": "stamp: check it by eye", "PICTURE": "picture: check it by eye"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bl_block_maps (
    map_id TEXT PRIMARY KEY, case_id TEXT NOT NULL, doc_id TEXT NOT NULL, form_kind TEXT NOT NULL,
    text_sha256 TEXT NOT NULL, blocks_json TEXT NOT NULL, pages_json TEXT NOT NULL, refs_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bl_block_reviews (
    review_id INTEGER PRIMARY KEY, map_id TEXT NOT NULL, review_json TEXT NOT NULL,
    review_sha256 TEXT NOT NULL UNIQUE, recorded_at TEXT NOT NULL);
"""
_PAGE_NUMBER = (
    re.compile(r"^(?:page\s+)?(\d+)(?:\s+of\s+\d+)?$", re.IGNORECASE),
    re.compile(r"^-\s*(\d+)\s*-$"),
)
_STAMP = re.compile(r"""^this\s+is\s+exhibit\s+["“‘'(\[]*([A-Za-z0-9]+)""", re.IGNORECASE)
_JURAT = re.compile(r"(?:sworn|affirmed).*before\s+me", re.IGNORECASE)
_PARAGRAPH = re.compile(r"^(?:(\d+)[.)]|\((\d+)\))\s")
_SUBPARAGRAPH = re.compile(r"^(?:\(([a-z])\)|([a-z])\))\s")
_PART = re.compile(r"^Part\s+\d+")
_REF = re.compile(r"""(?i:exhibit)\s+["“‘'(\[]*([A-Z]{1,2}|\d{1,3})\b""")
_LETTERS = re.compile(r"^[A-Za-z]{1,8}$")


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: a BL_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _canonical(value: object) -> str:
    """Inputs: a JSON-ready value. Outputs: canonical JSON text. Errors: none."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    """Inputs: text. Outputs: lowercase SHA-256 hex of its UTF-8 bytes. Errors: none."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _real_date(value: object) -> date | None:
    """Inputs: a value. Outputs: a date if it is a real YYYY-MM-DD date, else None. Errors: none."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _open(db_path: str):
    """Inputs: a database path. Outputs: an open connection with this batch's tables. Errors: ValueError."""
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_SCHEMA)
    return conn


def _page_number_of(line: str) -> int | None:
    """Inputs: one stripped line. Outputs: the printed page number if the line is only a page number, else None. Errors: none."""
    for pattern in _PAGE_NUMBER:
        found = pattern.match(line)
        if found:
            return int(found.group(1))
    return None


def _classify(line: str) -> tuple:
    """Inputs: one stripped line (not the page-number line). Outputs: (kind, label) or (None, None) for a continuation. Errors: none."""
    stamp = _STAMP.match(line)
    if stamp:
        return "EXHIBIT_STAMP", stamp.group(1)
    if _JURAT.search(line):
        return "JURAT", None
    para = _PARAGRAPH.match(line)
    if para:
        return "PARAGRAPH", para.group(1) or para.group(2)
    sub = _SUBPARAGRAPH.match(line)
    if sub:
        return "SUBPARAGRAPH", sub.group(1) or sub.group(2)
    if _PART.match(line) or (3 <= len(line) <= 80 and any(c.isalpha() for c in line) and not any(c.islower() for c in line)):
        return "HEADING", None
    return None, None


# ---------------------------------------------------------------- LS-L-01

def split_document_blocks(text: str) -> dict:
    """Cut a text into blocks, check its page numbers and list its exhibit mentions.

    Inputs: the text; each form feed starts the next page.
    Outputs: {"blocks": [{"block_id", "kind", "label", "page", "start", "end", "text"}], "exhibit_refs", "pages", "page_lines", "text_sha256"};
    text == text_in[start:end] for every block. Only the given text is read.
    Errors: BL_BAD_TEXT for text that is not a str, is empty or is over 2,000,000 characters.
    """
    if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
        raise _bad("BL_BAD_TEXT", "the text must be 1 to 2,000,000 characters")
    blocks: list = []
    pages: list = []
    offset = 0
    for page_no, page in enumerate(text.split("\f"), 1):
        lines = []
        position = offset
        for raw in page.split("\n"):
            stripped = raw.strip()
            if stripped:
                start = position + (len(raw) - len(raw.lstrip()))
                lines.append((stripped, start, start + len(stripped)))
            else:
                lines.append(None)
            position += len(raw) + 1
        last = max((i for i, item in enumerate(lines) if item), default=None)
        printed = None
        current = None
        for index, item in enumerate(lines):
            if item is None:
                current = None
                continue
            line, start, end = item
            if index == last and _page_number_of(line) is not None:
                printed = _page_number_of(line)
                kind, label = "PAGE_NUMBER", str(printed)
            else:
                kind, label = _classify(line)
            if kind is None and current is not None:
                current["end"] = end
                continue
            current = {"block_id": f"B{len(blocks) + 1:03d}", "kind": kind or "OTHER", "label": label, "page": page_no,
                       "start": start, "end": end}
            blocks.append(current)
            if kind == "PAGE_NUMBER":
                current = None
        if printed is None:
            status = "NO_NUMBER"
        else:
            status = "OK" if printed == page_no else "WRONG_NUMBER"
        pages.append({"page": page_no, "printed_number": printed, "status": status})
        offset += len(page) + 1
    for block in blocks:
        block["text"] = text[block["start"]:block["end"]]
    refs = [{"label": found.group(1), "block_id": block["block_id"], "page": block["page"]}
            for block in blocks if block["kind"] != "EXHIBIT_STAMP" for found in _REF.finditer(block["text"])]
    page_lines = []
    for page in pages:
        if page["status"] == "NO_NUMBER":
            page_lines.append(f"Page {page['page']} has no page number. Add one at the bottom right.")
        elif page["status"] == "WRONG_NUMBER":
            page_lines.append(f"Page {page['page']} is numbered {page['printed_number']}.")
    return {"blocks": blocks, "exhibit_refs": refs, "pages": pages, "page_lines": page_lines, "text_sha256": _sha(text)}


# ---------------------------------------------------------------- LS-L-02

def _review_line_of(conn, map_id: str) -> str:
    """Inputs: a connection and a map id. Outputs: the current review line. Errors: none."""
    row = conn.execute("SELECT review_json FROM bl_block_reviews WHERE map_id = ? ORDER BY review_id DESC LIMIT 1", (map_id,)).fetchone()
    return NOT_CHECKED_LINE if row is None else _line_for(json.loads(row[0]))


def _line_for(review: dict) -> str:
    """Inputs: a review dict. Outputs: its review line. Errors: none."""
    head = f"Reviewed by {review['reviewed_by']} on {review['reviewed_on']}: "
    if review["decision"] == "CONFIRMED":
        return head + "confirmed."
    return (head + "corrections needed: " + review["note"]).rstrip()


def _map_row(conn, map_id: object) -> dict:
    """Inputs: a connection and a map id. Outputs: the stored map as a dict. Errors: BL_UNKNOWN_MAP."""
    row = None
    if isinstance(map_id, str):
        row = conn.execute("SELECT map_id, case_id, doc_id, form_kind, text_sha256, blocks_json, pages_json, refs_json "
                           "FROM bl_block_maps WHERE map_id = ?", (map_id,)).fetchone()
    if row is None:
        raise _bad("BL_UNKNOWN_MAP", "no block map has that id")
    return {"map_id": row[0], "case_id": row[1], "doc_id": row[2], "form_kind": row[3], "text_sha256": row[4],
            "blocks": json.loads(row[5]), "pages": json.loads(row[6]), "refs": json.loads(row[7])}


def _counts(blocks: list) -> dict:
    """Inputs: blocks. Outputs: a count per kind that occurs. Errors: none."""
    return {kind: sum(1 for b in blocks if b["kind"] == kind) for kind in BLOCK_KINDS if any(b["kind"] == kind for b in blocks)}


def _page_lines_of(pages: list) -> list:
    """Inputs: page results. Outputs: the plain page-number problem lines. Errors: none."""
    lines = []
    for page in pages:
        if page["status"] == "NO_NUMBER":
            lines.append(f"Page {page['page']} has no page number. Add one at the bottom right.")
        elif page["status"] == "WRONG_NUMBER":
            lines.append(f"Page {page['page']} is numbered {page['printed_number']}.")
    return lines


def record_block_map(db_path: str, case_id: str, doc_id: str, form_kind: str) -> dict:
    """Cut a locked original into blocks and keep the map (add-only).

    Inputs: a database path, the matter id, a locked document id of that matter and a form kind (FORM_2, AFFIDAVIT or OTHER).
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "map_id", "block_count", "kinds", "page_lines", "review_line"}.
    Errors: BL_BAD_KIND; BL_UNKNOWN_DOC for a document that is not a locked document of this matter; BL_TAMPERED when the stored hash does not match the text.
    """
    if form_kind not in FORM_KINDS:
        raise _bad("BL_BAD_KIND", "the form kind is FORM_2, AFFIDAVIT or OTHER")
    with closing(_open(db_path)) as conn:
        row = None
        if isinstance(case_id, str) and isinstance(doc_id, str):
            row = conn.execute("SELECT raw_text, sha256 FROM source_documents WHERE doc_id = ? AND case_id = ?", (doc_id, case_id)).fetchone()
        if row is None:
            raise _bad("BL_UNKNOWN_DOC", "that is not a locked document of this matter")
        raw_text, stored = row
        if _sha(raw_text) != stored:
            raise _bad("BL_TAMPERED", "the document no longer matches its sealed SHA-256")
        split = split_document_blocks(raw_text)
        map_id = f"{doc_id}:{split['text_sha256'][:12]}:{form_kind}"
        exists = conn.execute("SELECT 1 FROM bl_block_maps WHERE map_id = ?", (map_id,)).fetchone() is not None
        if not exists:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            conn.execute("INSERT INTO bl_block_maps (map_id, case_id, doc_id, form_kind, text_sha256, blocks_json, pages_json, refs_json, recorded_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (map_id, case_id, doc_id, form_kind, split["text_sha256"], _canonical(split["blocks"]),
                          _canonical(split["pages"]), _canonical(split["exhibit_refs"]), now))
            conn.commit()
        return {"status": "ALREADY_RECORDED" if exists else "RECORDED", "map_id": map_id, "block_count": len(split["blocks"]),
                "kinds": _counts(split["blocks"]), "page_lines": split["page_lines"], "review_line": _review_line_of(conn, map_id)}


def list_blocks(db_path: str, map_id: str, kind: str | None = None) -> dict:
    """List a recorded map's blocks, all or of one kind.

    Inputs: a database path, a map id and optionally a block kind.
    Outputs: {"map_id", "doc_id", "form_kind", "blocks", "review_line"}.
    Errors: BL_UNKNOWN_MAP; BL_BAD_KIND for a kind that is not a block kind.
    """
    if kind is not None and kind not in BLOCK_KINDS:
        raise _bad("BL_BAD_KIND", "the block kind is not one of " + ", ".join(BLOCK_KINDS))
    with closing(_open(db_path)) as conn:
        found = _map_row(conn, map_id)
        review_line = _review_line_of(conn, found["map_id"])
    blocks = [b for b in found["blocks"] if kind is None or b["kind"] == kind]
    return {"map_id": found["map_id"], "doc_id": found["doc_id"], "form_kind": found["form_kind"], "blocks": blocks, "review_line": review_line}


# ---------------------------------------------------------------- LS-L-03

def _heading_matches(block_text: str, heading: str) -> bool:
    """Inputs: a heading block's text and a wanted heading. Outputs: True when it is that heading. Errors: none."""
    have, want = " ".join(block_text.split()).casefold(), " ".join(heading.split()).casefold()
    return have == want or (have.startswith(want) and not have[len(want)].isalnum())


def _stamp_sequence_ok(labels: list) -> int | None:
    """Inputs: stamp labels in page order. Outputs: the index of the first out-of-order label, or None. Errors: none."""
    numeric = labels[0].isdigit()
    for index, label in enumerate(labels):
        expected = str(index + 1) if numeric else (chr(65 + index) if index < 26 else None)
        if label.upper() != expected:
            return index
    return None


def check_block_map(db_path: str, map_id: str, outline: list | None = None) -> dict:
    """Check a recorded map by its form kind.

    Inputs: a database path, a map id and, for a FORM_2 map only, an outline of 1-20 headings the form must hold, in order.
    Outputs: {"status": "OK" or "PROBLEMS", "problems": [{"code", "line", "block_id"}], "review_line", "notice"}.
    Errors: BL_UNKNOWN_MAP; BL_BAD_OUTLINE for a FORM_2 map without an outline, an outline on another kind or a badly shaped outline.
    """
    with closing(_open(db_path)) as conn:
        found = _map_row(conn, map_id)
        review_line = _review_line_of(conn, found["map_id"])
    kind, blocks = found["form_kind"], found["blocks"]
    if kind == "FORM_2":
        if not isinstance(outline, list) or not 1 <= len(outline) <= 20 \
                or not all(isinstance(h, str) and 1 <= len(h.strip()) <= 80 for h in outline):
            raise _bad("BL_BAD_OUTLINE", "a FORM_2 map needs an outline of 1 to 20 headings of 1-80 characters")
    elif outline is not None:
        raise _bad("BL_BAD_OUTLINE", "only a FORM_2 map takes an outline")
    problems: list = []

    def add(code: str, line: str, block_id: str | None) -> None:
        """Inputs: a code, a line and a block id. Outputs: none (adds a problem). Errors: none."""
        problems.append({"code": code, "line": line, "block_id": block_id})

    for page_line, page in zip(_page_lines_of(found["pages"]), [p for p in found["pages"] if p["status"] != "OK"]):
        on_page = [b["block_id"] for b in blocks if b["page"] == page["page"]]
        add("PAGE_NUMBER", page_line, on_page[-1] if on_page else None)
    expected = 1
    for block in [b for b in blocks if b["kind"] == "PARAGRAPH"]:
        number = int(block["label"])
        if number == expected:
            expected += 1
        elif number > expected:
            add("PARA_GAP", f"Paragraph {number} comes after paragraph {expected - 1}. Paragraph {expected} is missing.", block["block_id"])
            expected = number + 1
        else:
            add("PARA_REPEAT", f"Paragraph number {number} is used again or out of order.", block["block_id"])
    if kind == "AFFIDAVIT":
        paragraphs = [i for i, b in enumerate(blocks) if b["kind"] == "PARAGRAPH"]
        after = paragraphs[-1] if paragraphs else -1
        if not any(b["kind"] == "JURAT" for b in blocks[after + 1:]):
            add("NO_JURAT", "No \"sworn\" or \"affirmed before me\" part follows the last numbered paragraph.", None)
        stamps = [b for b in blocks if b["kind"] == "EXHIBIT_STAMP"]
        stamped = {b["label"].upper() for b in stamps}
        referenced = {ref["label"].upper() for ref in found["refs"]}
        for ref in found["refs"]:
            if ref["label"].upper() not in stamped:
                add("REF_WITHOUT_STAMP", f"Exhibit {ref['label']} is mentioned but no page is stamped \"This is Exhibit {ref['label']}\".", ref["block_id"])
        for stamp in stamps:
            if stamp["label"].upper() not in referenced:
                add("STAMP_NOT_REFERENCED", f"Exhibit {stamp['label']} is stamped but no paragraph mentions it.", stamp["block_id"])
        if stamps:
            bad = _stamp_sequence_ok([s["label"] for s in stamps])
            if bad is not None:
                add("STAMP_ORDER", f"Exhibit stamp {stamps[bad]['label']} is out of order. Stamps should run A, B, C or 1, 2, 3.", stamps[bad]["block_id"])
    if kind == "FORM_2":
        headings = [b for b in blocks if b["kind"] == "HEADING"]
        last_index = -1
        for wanted in outline:
            index = next((i for i, b in enumerate(headings) if _heading_matches(b["text"], wanted)), None)
            if index is None:
                add("MISSING_PART", f"The form has no part headed \"{wanted}\".", None)
            elif index < last_index:
                add("PART_ORDER", f"\"{wanted}\" comes before a part that should come first.", headings[index]["block_id"])
            else:
                last_index = index
    return {"status": "PROBLEMS" if problems else "OK", "problems": problems, "review_line": review_line,
            "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- LS-L-04

def _number(value: object) -> bool:
    """Inputs: a value. Outputs: True for an int or float that is not a bool. Errors: none."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_scanned_pages(pages: list, settings: dict) -> dict:
    """Check the lines of any OCR engine for exhibit labels and page order, and flag what a person must see.

    Inputs: pages in scanning order, each {"page_index", "lines": [{"text", "confidence" (0-1 or null), "kind" (TEXT, HANDWRITING, STAMP or PICTURE)}]},
    and settings {} or {"min_confidence": 0.5-0.99} (default 0.8).
    Outputs: {"labels", "needs_a_person", "pages", "page_lines", "text", "engine", "ai_used": False}; the text joins the pages with form feeds.
    Errors: BL_BAD_PAGES for an index out of order or repeated, a confidence outside 0-1, an unknown kind or more than 2,000 pages; BL_BAD_SETTINGS.
    """
    if not isinstance(settings, dict) or set(settings) - {"min_confidence"}:
        raise _bad("BL_BAD_SETTINGS", "settings is {} or {\"min_confidence\": 0.5 to 0.99}")
    minimum = settings.get("min_confidence", DEFAULT_MIN_CONFIDENCE)
    if not _number(minimum) or not 0.5 <= minimum <= 0.99:
        raise _bad("BL_BAD_SETTINGS", "min_confidence is a number from 0.5 to 0.99")
    if not isinstance(pages, list) or len(pages) > 2000:
        raise _bad("BL_BAD_PAGES", "pages is a list of at most 2,000 pages")
    for position, page in enumerate(pages, 1):
        if not isinstance(page, dict) or set(page) != {"page_index", "lines"} or isinstance(page["page_index"], bool) \
                or page["page_index"] != position or not isinstance(page["lines"], list):
            raise _bad("BL_BAD_PAGES", f"page {position} must be {{page_index: {position}, lines: [...]}} in scanning order")
        for line in page["lines"]:
            if not isinstance(line, dict) or set(line) != {"text", "confidence", "kind"} or not isinstance(line["text"], str) \
                    or line["kind"] not in LINE_KINDS:
                raise _bad("BL_BAD_PAGES", f"page {position} has a line that is not {{text, confidence, kind}} with a known kind")
            if line["confidence"] is not None and (not _number(line["confidence"]) or not 0 <= line["confidence"] <= 1):
                raise _bad("BL_BAD_PAGES", f"page {position} has a confidence outside 0 to 1")
    labels, needs, page_results, texts = [], [], [], []
    for page in pages:
        number = page["page_index"]
        if not page["lines"]:
            needs.append({"page_index": number, "line_no": None, "reason": "no text on this page"})
        for line_no, line in enumerate(page["lines"], 1):
            stamp = _STAMP.match(line["text"].strip())
            if stamp and line["kind"] in ("TEXT", "STAMP"):
                labels.append({"label": stamp.group(1), "page_index": number, "line_no": line_no})
            reasons = []
            if line["confidence"] is None:
                reasons.append("confidence not given")
            elif line["confidence"] < minimum:
                reasons.append(f"low confidence {line['confidence']:.2f}")
            if line["kind"] in BY_EYE:
                reasons.append(BY_EYE[line["kind"]])
            if reasons:
                needs.append({"page_index": number, "line_no": line_no, "reason": "; ".join(reasons)})
        spoken = [line["text"].strip() for line in page["lines"] if line["text"].strip()]
        printed = _page_number_of(spoken[-1]) if spoken else None
        status = "NO_NUMBER" if printed is None else ("OK" if printed == number else "WRONG_NUMBER")
        page_results.append({"page": number, "printed_number": printed, "status": status})
        texts.append("\n".join(line["text"] for line in page["lines"]))
    return {"labels": labels, "needs_a_person": needs, "pages": page_results, "page_lines": _page_lines_of(page_results),
            "text": "\f".join(texts), "engine": ENGINE_LINE, "ai_used": False}


# ---------------------------------------------------------------- LS-L-05

def record_block_review(db_path: str, map_id: str, review: dict) -> dict:
    """Keep a person's review of a block map (add-only). A review never changes a block.

    Inputs: a database path, a map id and exactly {"reviewed_by" (1-8 letters), "reviewed_on" (a real date), "decision" (CONFIRMED or CORRECTIONS_NEEDED), "note" (0-500 characters)}.
    Outputs: {"status": "RECORDED" or "ALREADY_RECORDED", "review_id", "review_line"}; the newest review is current.
    Errors: BL_UNKNOWN_MAP; BL_BAD_REVIEW.
    """
    with closing(_open(db_path)) as conn:
        _map_row(conn, map_id)
        if not isinstance(review, dict) or set(review) != {"reviewed_by", "reviewed_on", "decision", "note"} \
                or not isinstance(review["reviewed_by"], str) or not _LETTERS.match(review["reviewed_by"]) \
                or _real_date(review["reviewed_on"]) is None or review["decision"] not in ("CONFIRMED", "CORRECTIONS_NEEDED") \
                or not isinstance(review["note"], str) or len(review["note"]) > 500:
            raise _bad("BL_BAD_REVIEW", "a review is reviewed_by (1-8 letters), reviewed_on (a real date), decision and note (0-500 characters)")
        digest = _sha(_canonical({"map_id": map_id, "review": review}))
        row = conn.execute("SELECT review_id FROM bl_block_reviews WHERE review_sha256 = ?", (digest,)).fetchone()
        if row is None:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            cursor = conn.execute("INSERT INTO bl_block_reviews (map_id, review_json, review_sha256, recorded_at) VALUES (?, ?, ?, ?)",
                                  (map_id, _canonical(review), digest, now))
            conn.commit()
            review_id, status = cursor.lastrowid, "RECORDED"
        else:
            review_id, status = row[0], "ALREADY_RECORDED"
        return {"status": status, "review_id": review_id, "review_line": _review_line_of(conn, map_id)}


def get_block_review(db_path: str, map_id: str) -> dict:
    """Read a block map's reviews, oldest first; the last is current.

    Inputs: a database path and a map id.
    Outputs: {"map_id", "review_line", "reviews": [{"review_id", ...review fields, "recorded_at"}]}.
    Errors: BL_UNKNOWN_MAP.
    """
    with closing(_open(db_path)) as conn:
        _map_row(conn, map_id)
        rows = conn.execute("SELECT review_id, review_json, recorded_at FROM bl_block_reviews WHERE map_id = ? ORDER BY review_id", (map_id,)).fetchall()
        line = _review_line_of(conn, map_id)
    return {"map_id": map_id, "review_line": line,
            "reviews": [{"review_id": r[0], **json.loads(r[1]), "recorded_at": r[2]} for r in rows]}
