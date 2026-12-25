"""B25 job 4 (apccs #600): finished documents in Word and PDF, read back
before they are handed over.

Word: the .docx is written directly with zipfile -- no libraries. Letter
size, numbered paragraphs, headings, page numbers in the footer and a
signature block. The form's fixed (prescribed) words sit in locked content
controls (w:lock="sdtContentLocked"); every blank is a named content
control whose tag is its field id.

PDF: no PDF library is added. build_print_document lays out a separate,
full-size Letter print page (HTML with @page size: Letter) from the same
locked form; the phone's own Print makes the PDF from that page. The phone
screen is never called a preview of the finished file: the finished file
is its own document.

Read-back: a finished Word file is reopened, its words are taken out and
compared with the approved paragraphs. Any difference means no file:
save_document raises DOC_READBACK_MISMATCH and records nothing.

Save refuses while a check fails -- a missing answer, a quote that was
not found in its locked document, or a case that is not in the library
(citations and case names are also scanned for in the answers themselves).
The person can still save as a draft; then the file's first lines say
DRAFT and list what is not checked. Every saved file says no lawyer has
reviewed it, until one has (lawyer_reviewed_by).

Determinism: the same answers give the same file byte for byte -- fixed
zip entry dates, a fixed entry order and fixed document properties.

Versions: a document's versions are its form fills. Listing and opening
an older version never change it; bringing one back (restore) fills the
form again and so makes a new version.

Standard library only. Made-up data only in tests. Information, not advice.
"""

from __future__ import annotations

import base64
import hashlib
import html as html_lib
import io
import json
import re
import zipfile
from contextlib import closing
from xml.etree import ElementTree
from xml.sax.saxutils import escape as xml_escape

import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_sources as sources
import uclrcde_ui_forms as forms

NO_LAWYER_LINE = "No lawyer has reviewed this document."
DRAFT_FIRST_LINE = "DRAFT - this document has not passed its checks."
_FIXED_DATE = (1980, 1, 1, 0, 0, 0)
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS = {"w": _W_NS}
_CASE_NAME_RE = re.compile(r"\b([A-Z][\w.'-]*)\s+v\.?\s+([A-Z][\w.'-]*)\b")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS doc_saved (
    doc_id INTEGER PRIMARY KEY, filled_id INTEGER NOT NULL, case_id TEXT NOT NULL, form_id TEXT NOT NULL,
    version INTEGER NOT NULL, draft INTEGER NOT NULL, docx_sha256 TEXT NOT NULL,
    failed_json TEXT NOT NULL, at TEXT NOT NULL);
"""


def _bad(code: str, detail: str) -> ValueError:
    """Inputs: a DOC_ code and a detail. Outputs: a ValueError. Errors: none."""
    return ValueError(f"{code}: {detail}")


def _sha_bytes(data: bytes) -> str:
    """Inputs: bytes. Outputs: lowercase SHA-256 hex. Errors: none."""
    return hashlib.sha256(bytes(data)).hexdigest()


def _open(db_path: str):
    """Inputs: a database path. Outputs: a connection with this module's table. Errors: ValueError."""
    conn = forms._open(db_path)
    conn.executescript(_SCHEMA)
    return conn


# ---------------------------------------------------------------- checks

def _missing_answers(fill: dict) -> list:
    """Inputs: a fill row. Outputs: the required field ids with no answer. Errors: none."""
    fields = {p["field_id"]: p for p in fill["template"]["parts"] if p["kind"] == "FIELD"}
    return [fid for fid, field in fields.items() if field["required"] and fid not in fill["answers"]]


def _case_failures(db_path: str, case: object) -> list:
    """Inputs: one case citation or name. Outputs: a failure list (empty when it is in the library). Errors: none."""
    if not isinstance(case, str) or not case.strip():
        return [{"check": "case not in the library", "detail": "a case entry is not text"}]
    found = oracle.check_citations_in_library(db_path, case)
    if found:
        return [] if all(item["status"] == "FOUND_LOCKED" for item in found) else [
            {"check": "case not in the library",
             "detail": f"{case} is not in the library; it is not filled in from memory"}]
    with closing(core.open_uclrcde_db(db_path)) as conn:
        titles = " ".join(row[0] or "" for row in conn.execute("SELECT title FROM source_documents"))
    if case.casefold() in titles.casefold():
        return []
    return [{"check": "case not in the library",
             "detail": f"{case} is not in the library; it is not filled in from memory"}]


def document_checks(db_path: str, filled_id: int, quotes=(), cases=()) -> dict:
    """Run the save checks for one fill.

    Inputs: a database path, a fill id, quotes (a list of {"doc_id", "quote"}
    the document relies on) and cases (a list of citations or case names).
    Outputs: {"status": "OK" or "FAILED", "failed": [...], "missing": [...]}.
    A failure is a missing answer, a quote that was not found in its locked
    document, or a case that is not in the library. Citations and case names
    written in the answers themselves are checked the same way.
    Errors: FM_UNKNOWN_FILL for an unknown fill.
    """
    with closing(_open(db_path)) as conn:
        fill = forms._fill_row(conn, filled_id)
    failed = []
    missing = _missing_answers(fill)
    for fid in missing:
        failed.append({"check": "missing answer", "detail": f"no answer for {fid}"})
    for item in quotes or ():
        quote = item.get("quote") or item.get("text") if isinstance(item, dict) else None
        doc_id = item.get("doc_id") if isinstance(item, dict) else None
        try:
            verified = sources.verify_quote_in_locked_document(db_path, doc_id, quote).get("verified") is True
        except Exception:
            verified = False
        if not verified:
            failed.append({"check": "quote not found",
                           "detail": f"the quote {quote!r} was not found in {doc_id}"})
    named = list(cases or ())
    answer_text = "\n".join(
        "\n".join(value) if isinstance(value, list) else str(value) for value in fill["answers"].values())
    for citation in oracle.find_canadian_citations(answer_text):
        if citation["status"] == "FORMAT_OK":
            named.append(citation["citation"])
    for match in _CASE_NAME_RE.finditer(answer_text):
        named.append(match.group(0))
    seen = set()
    for case in named:
        if case not in seen:
            seen.add(case)
            failed.extend(_case_failures(db_path, case))
    return {"status": "FAILED" if failed else "OK", "failed": failed, "missing": missing}


# ---------------------------------------------------------------- paragraphs

def _lawyer_line(lawyer_reviewed_by: object) -> str:
    """Inputs: the reviewing lawyer's name or None. Outputs: the review line. Errors: none."""
    if isinstance(lawyer_reviewed_by, str) and lawyer_reviewed_by.strip():
        return f"Reviewed by a lawyer: {lawyer_reviewed_by.strip()}."
    return NO_LAWYER_LINE


def document_paragraphs(db_path: str, filled_id: int, draft_failed=None, lawyer_reviewed_by=None) -> list:
    """The approved paragraphs of a finished document, in order.

    Inputs: a database path, a fill id, the failed checks when this is a
    draft (None for a finished document) and the reviewing lawyer or None.
    Outputs: a list of {"kind", "text", "control", "locked"}; kinds are
    TITLE, HEADING, NUMBERED, LINE, STATEMENT, NOTICE and SIGNATURE.
    Errors: FM_UNKNOWN_FILL.
    """
    with closing(_open(db_path)) as conn:
        fill = forms._fill_row(conn, filled_id)
    template = fill["template"]
    paragraphs = []
    if draft_failed is not None:
        paragraphs.append({"kind": "LINE", "text": DRAFT_FIRST_LINE, "control": None, "locked": False})
        listing = "; ".join(f"{item['check']}: {item['detail']}" for item in draft_failed) or \
            "nothing outstanding; saved as a draft by choice"
        paragraphs.append({"kind": "LINE", "text": f"Not checked: {listing}.", "control": None, "locked": False})
    paragraphs.append({"kind": "TITLE", "text": template["title"], "control": None, "locked": False})
    paragraphs.append({"kind": "LINE", "text": _lawyer_line(lawyer_reviewed_by), "control": None, "locked": False})
    blocks = forms._form_blocks(template, fill["title"], fill["answers"])
    paragraphs.append({"kind": "HEADING", "text": blocks[0]["text"], "control": None, "locked": False})
    fixed_number = 0
    for part, block in zip(template["parts"], blocks[1:]):
        if part["kind"] == "PRESCRIBED":
            fixed_number += 1
            paragraphs.append({"kind": "NUMBERED", "text": block["text"],
                               "control": f"fixed-{fixed_number}", "locked": True})
        else:
            paragraphs.append({"kind": "NUMBERED", "text": block["text"],
                               "control": part["field_id"], "locked": False})
    for line in forms._licence_lines(template):
        paragraphs.append({"kind": "LINE", "text": line, "control": None, "locked": False})
    printed, _text = forms._print_parts(fill)
    for block in printed:
        if block["kind"] == "STATEMENT":
            paragraphs.append({"kind": "STATEMENT", "text": block["text"], "control": None, "locked": False})
    paragraphs.append({"kind": "NOTICE", "text": core.LEGAL_INFORMATION_NOTICE, "control": None, "locked": False})
    paragraphs.append({"kind": "HEADING", "text": "Signature", "control": None, "locked": False})
    paragraphs.append({"kind": "SIGNATURE", "text": "Signed: ______________________",
                       "control": "signature", "locked": False})
    paragraphs.append({"kind": "SIGNATURE", "text": "Print name: ______________________",
                       "control": "printed_name", "locked": False})
    paragraphs.append({"kind": "SIGNATURE", "text": "Date signed: ______________________",
                       "control": "date_signed", "locked": False})
    return paragraphs


# ---------------------------------------------------------------- Word (.docx)

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
    '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    '</Types>')

_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
    '</Relationships>')

_DOC_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
    '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
    '</Relationships>')

_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{_W_NS}">'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/>'
    '<w:pPr><w:spacing w:after="240"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
    '<w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>'
    '</w:styles>')

_NUMBERING = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:numbering xmlns:w="{_W_NS}">'
    '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
    '<w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/>'
    '<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
    '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')

_FOOTER = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:ftr xmlns:w="{_W_NS}"><w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
    '<w:r><w:t xml:space="preserve">Page </w:t></w:r>'
    '<w:fldSimple w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple>'
    '<w:r><w:t xml:space="preserve"> of </w:t></w:r>'
    '<w:fldSimple w:instr=" NUMPAGES "><w:r><w:t>1</w:t></w:r></w:fldSimple>'
    '</w:p></w:ftr>')

_CORE_PROPS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    '<dc:title>UCLRCDE finished document</dc:title><dc:creator>UCLRCDE</dc:creator>'
    '<dcterms:created xsi:type="dcterms:W3CDTF">2000-01-01T00:00:00Z</dcterms:created>'
    '<dcterms:modified xsi:type="dcterms:W3CDTF">2000-01-01T00:00:00Z</dcterms:modified></cp:coreProperties>')


def _paragraph_xml(paragraph: dict, control_id: int) -> str:
    """Inputs: one paragraph dict and a content-control id. Outputs: its Word XML. Errors: none."""
    style = {"TITLE": "Title", "HEADING": "Heading1"}.get(paragraph["kind"])
    number = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>' if paragraph["kind"] == "NUMBERED" else ""
    ppr = f'<w:pPr>{number}' + (f'<w:pStyle w:val="{style}"/>' if style else "") + '</w:pPr>'
    runs = "".join(f'<w:r><w:t xml:space="preserve">{xml_escape(piece)}</w:t></w:r>'
                   for piece in paragraph["text"].split("\n"))
    body = f'<w:p>{ppr}{runs}</w:p>'
    if not paragraph.get("control"):
        return body
    lock = '<w:lock w:val="sdtContentLocked"/>' if paragraph.get("locked") else ""
    alias = xml_escape(str(paragraph["control"]), {'"': "&quot;"})
    return (f'<w:sdt><w:sdtPr><w:alias w:val="{alias}"/><w:tag w:val="{alias}"/>'
            f'<w:id w:val="{control_id}"/>{lock}</w:sdtPr>'
            f'<w:sdtContent>{body}</w:sdtContent></w:sdt>')


def build_docx(paragraphs: list) -> bytes:
    """Build the .docx bytes for approved paragraphs.

    Inputs: the paragraph list from document_paragraphs.
    Outputs: the package bytes. Letter size (12240 x 15840 twips), numbered
    paragraphs, a footer with page numbers, fixed zip dates and a fixed
    entry order, so the same paragraphs always give the same bytes.
    Errors: none.
    """
    parts = []
    for index, paragraph in enumerate(paragraphs, start=1):
        parts.append(_paragraph_xml(paragraph, 1000 + index))
    section = ('<w:sectPr><w:footerReference w:type="default" r:id="rId3"/>'
               '<w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" '
               'w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>')
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document xmlns:w="{_W_NS}" xmlns:r="{_R_NS}"><w:body>'
                + "".join(parts) + section + '</w:body></w:document>')
    entries = (("[Content_Types].xml", _CONTENT_TYPES), ("_rels/.rels", _ROOT_RELS),
               ("word/document.xml", document), ("word/_rels/document.xml.rels", _DOC_RELS),
               ("word/styles.xml", _STYLES), ("word/numbering.xml", _NUMBERING),
               ("word/footer1.xml", _FOOTER), ("docProps/core.xml", _CORE_PROPS))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        for name, text in entries:
            info = zipfile.ZipInfo(name, date_time=_FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0
            package.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


def extract_docx_text(data: bytes) -> list:
    """Reopen a finished Word file and take out its words, paragraph by paragraph.

    Inputs: the .docx bytes. Outputs: the paragraph texts in order.
    Errors: DOC_NOT_A_WORD_FILE when the bytes are not a Word package.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(bytes(data))) as package:
            raw = package.read("word/document.xml")
        root = ElementTree.fromstring(raw)
    except Exception:
        raise _bad("DOC_NOT_A_WORD_FILE", "the bytes are not a readable Word package") from None
    texts = []
    body = root.find("w:body", _NS)
    if body is None:
        raise _bad("DOC_NOT_A_WORD_FILE", "the Word package has no document body")
    for element in body.iter(f"{{{_W_NS}}}p"):
        texts.append("".join(node.text or "" for node in element.iter(f"{{{_W_NS}}}t")))
    return texts


def verify_docx(data: bytes, paragraphs: list) -> dict:
    """Compare a finished Word file, read back, with what was approved.

    Inputs: the .docx bytes and the approved paragraph list.
    Outputs: {"status": "MATCH"} or {"status": "DIFFERENT", "expected", "found"}.
    Errors: DOC_NOT_A_WORD_FILE.
    """
    expected = [paragraph["text"].replace("\n", "") for paragraph in paragraphs]
    found = extract_docx_text(data)
    if found == expected:
        return {"status": "MATCH"}
    return {"status": "DIFFERENT", "expected": expected, "found": found}


# ---------------------------------------------------------------- save

def save_document(db_path: str, filled_id: int, at: str, draft: bool = False, approved: bool = False,
                  quotes=(), cases=(), lawyer_reviewed_by=None) -> dict:
    """Save one fill as a finished Word file, read back before it is handed over.

    Inputs: a database path, a fill id, a time with an offset, draft,
    approved (the person saw the finished paragraphs and approved them),
    quotes, cases and the reviewing lawyer or None.
    Outputs: {"file_name", "docx_bytes", "docx_sha256", "draft", "failed",
    "version"}; the receipt is recorded only after the read-back matches.
    Errors: FM_BAD_TIME; FM_UNKNOWN_FILL; DOC_NOT_APPROVED when approved is
    not True; DOC_SAVE_REFUSED listing every failed check when a check
    fails and draft is not True; DOC_READBACK_MISMATCH when the file read
    back differs from what was approved (then no file is handed over).
    """
    forms._check_time(at)
    checks = document_checks(db_path, filled_id, quotes, cases)
    failed = checks["failed"]
    if approved is not True:
        raise _bad("DOC_NOT_APPROVED", "the finished document must be approved before it is saved")
    if failed and not draft:
        listing = "; ".join(f"{item['check']}: {item['detail']}" for item in failed)
        raise _bad("DOC_SAVE_REFUSED", f"save refused while a check fails: {listing}")
    paragraphs = document_paragraphs(db_path, filled_id, draft_failed=failed if draft else None,
                                     lawyer_reviewed_by=lawyer_reviewed_by)
    data = build_docx(paragraphs)
    if verify_docx(data, paragraphs)["status"] != "MATCH":
        raise _bad("DOC_READBACK_MISMATCH", "the finished file read back differently from what was approved; no file")
    with closing(_open(db_path)) as conn:
        fill = forms._fill_row(conn, filled_id)
        digest = _sha_bytes(data)
        conn.execute("INSERT INTO doc_saved (filled_id, case_id, form_id, version, draft, docx_sha256, failed_json, at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (filled_id, fill["case_id"], fill["form_id"], fill["version"], 1 if draft else 0,
                      digest, forms._canonical(failed), at))
        conn.commit()
    name = re.sub(r"[^A-Za-z0-9._-]", "-",
                  f"{fill['case_id']}-{fill['form_id']}-v{fill['version']}" + ("-DRAFT" if draft else "") + ".docx")
    return {"file_name": name, "docx_bytes": data, "docx_sha256": digest, "draft": bool(draft),
            "failed": failed, "version": fill["version"], "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- versions

def list_document_versions(db_path: str, case_id: str, form_id: str) -> dict:
    """List a document's older versions. Opening the list changes nothing.

    Inputs: a database path, a matter id and a form id.
    Outputs: {"versions": [{"filled_id", "version", "complete", "missing"}...]} in version order.
    Errors: none.
    """
    with closing(_open(db_path)) as conn:
        rows = conn.execute("SELECT filled_id, version, answers_json FROM fm_filled "
                            "WHERE case_id = ? AND form_id = ? ORDER BY version", (case_id, form_id)).fetchall()
        versions = []
        for filled_id, version, answers_json in rows:
            fill = forms._fill_row(conn, filled_id)
            versions.append({"filled_id": filled_id, "version": version,
                             "complete": not _missing_answers(fill), "missing": _missing_answers(fill)})
    return {"versions": versions}


def open_document_version(db_path: str, filled_id: int, lawyer_reviewed_by=None) -> dict:
    """Open one older version as a Word file. Opening never changes it:
    nothing is written; the bytes are built from the stored fill alone.

    Inputs: a database path, a fill id and the reviewing lawyer or None.
    Outputs: {"file_name", "docx_bytes", "docx_sha256", "version"}.
    Errors: FM_UNKNOWN_FILL.
    """
    paragraphs = document_paragraphs(db_path, filled_id, lawyer_reviewed_by=lawyer_reviewed_by)
    data = build_docx(paragraphs)
    if verify_docx(data, paragraphs)["status"] != "MATCH":
        raise _bad("DOC_READBACK_MISMATCH", "the opened version read back differently; no file")
    with closing(_open(db_path)) as conn:
        fill = forms._fill_row(conn, filled_id)
    name = re.sub(r"[^A-Za-z0-9._-]", "-", f"{fill['case_id']}-{fill['form_id']}-v{fill['version']}.docx")
    return {"file_name": name, "docx_bytes": data, "docx_sha256": _sha_bytes(data), "version": fill["version"]}


def restore_document_version(db_path: str, filled_id: int, at: str) -> dict:
    """Bring an older version back: its answers are filled in again, which
    makes a new version. The older version itself is never changed.

    Inputs: a database path, a fill id and a time with an offset.
    Outputs: the new fill {"filled_id", "version", "complete", "missing"}.
    Errors: FM_BAD_TIME; FM_UNKNOWN_FILL; the errors of fill_form.
    """
    forms._check_time(at)
    with closing(_open(db_path)) as conn:
        fill = forms._fill_row(conn, filled_id)
    return forms.fill_form(db_path, fill["form_id"], fill["case_id"], fill["answers"], at)


# ---------------------------------------------------------------- print page (PDF via the phone's Print)

def build_print_document(db_path: str, filled_id: int, draft_failed=None, lawyer_reviewed_by=None) -> dict:
    """Lay out a print page from the same locked form, for the phone's Print.

    Inputs: a database path, a fill id, the failed checks for a draft and
    the reviewing lawyer or None.
    Outputs: {"html", "paper", "how_to", "text"}: a separate full-size
    Letter document. "how_to" says to use the phone's own Print to make a
    PDF of it. The phone screen is not this document and is never called
    its preview.
    Errors: FM_UNKNOWN_FILL.
    """
    paragraphs = document_paragraphs(db_path, filled_id, draft_failed=draft_failed,
                                     lawyer_reviewed_by=lawyer_reviewed_by)
    items, plain = [], []
    in_list = False
    for paragraph in paragraphs:
        text = html_lib.escape(paragraph["text"])
        plain.append(paragraph["text"])
        if paragraph["kind"] == "NUMBERED":
            if not in_list:
                items.append("<ol>")
                in_list = True
            items.append(f"<li>{text}</li>")
            continue
        if in_list:
            items.append("</ol>")
            in_list = False
        tag = {"TITLE": "h1", "HEADING": "h2"}.get(paragraph["kind"], "p")
        items.append(f"<{tag}>{text}</{tag}>")
    if in_list:
        items.append("</ol>")
    page = ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<title>Finished document</title><style>"
            "@page { size: Letter; margin: 2.54cm; }"
            "body { font-family: serif; font-size: 12pt; line-height: 1.5; }"
            "h1 { font-size: 16pt; } h2 { font-size: 13pt; }"
            "@media print { .howto { display: none; } }"
            "</style></head><body>\n" + "\n".join(items) + "\n</body></html>")
    return {"html": page, "paper": "Letter (8.5 x 11 in)", "text": "\n".join(plain),
            "how_to": "Open this full-size Letter page and use your phone's own Print to save it as a PDF. "
                      "The finished document is this separate page, not the phone screen."}
