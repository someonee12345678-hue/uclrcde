"""Synthetic offline tests for the court forms screen (Batch LS-J).

Made-up matters, a made-up regulation and made-up forms only, in temporary folders. No network.
Run from code/ with python3 test_uclrcde_ui_forms.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_evidence as evidence
import uclrcde_oracle as oracle
import uclrcde_ui as ui
import uclrcde_ui_forms as forms

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
MATTER = "MATTER-SYNTH-0001"
AT = "2026-11-20T09:00:00-08:00"
FIRST_TEXT = "The party starting the claim must state the facts relied on in numbered paragraphs."
SECOND_TEXT = "The party must say what order is asked for at the end of the form."
REGULATION_TEXT = f"SYNTH Court Rules, rule 1. {FIRST_TEXT} Rule 2. {SECOND_TEXT} Rule 3. Nothing else is prescribed."
TEMPLATE = {
    "form_id": "SYNTH-FORM-99", "title": "Made-up notice of claim", "court": "BC_SUPREME",
    "regulation_name": "SYNTH Court Rules", "form_number": "99", "regulation_doc_id": "SYNTH-REG-1",
    "source_url": "https://www.bclaws.gov.bc.ca/civix/document/id/synth", "official_page_url": "https://www2.gov.bc.ca/synth-forms",
    "written_by": "CLAUDE", "written_on": "2026-11-20", "reviewed_by": None,
    "parts": [
        {"kind": "PRESCRIBED", "text": FIRST_TEXT},
        {"kind": "FIELD", "field_id": "F1", "label": "Facts you rely on", "answer": "LIST", "required": True},
        {"kind": "FIELD", "field_id": "F2", "label": "Date of the main event", "answer": "DATE", "required": True},
        {"kind": "PRESCRIBED", "text": SECOND_TEXT},
        {"kind": "FIELD", "field_id": "F3", "label": "Order you ask for", "answer": "TEXT", "required": True},
    ],
}


def _template_json(**changes) -> str:
    """The made-up template as JSON text. Inputs: changes. Outputs: JSON text. Errors: none."""
    built = copy.deepcopy(TEMPLATE)
    built.update(changes)
    return json.dumps(built)


def _answers(**changes) -> dict:
    """Made-up answers to every field. Inputs: changes. Outputs: a dict. Errors: none."""
    built = {"F1": ["The made-up notice was sent on 2026-01-05."], "F2": "2026-01-12", "F3": "An order that the made-up notice is set aside."}
    built.update(changes)
    return built


class UclrcdeBatchLSJTests(unittest.TestCase):
    """Tests for instructions LS-J-01 to LS-J-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: FORM = PRESCRIBED -> stencil")

    def setUp(self) -> None:
        """Make a temporary database with the made-up matter and locked regulation. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsj_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Supreme Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-REG-1", "SYNTH Court Rules", REGULATION_TEXT, "MADE_UP")

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _record(self, **changes) -> dict:
        """Record a template. Inputs: template changes. Outputs: the result. Errors: none."""
        return forms.record_form_template(self.db, _template_json(**changes))

    def _fill(self, answers: dict | None = None, **changes) -> dict:
        """Record the template and fill it. Inputs: answers and template changes. Outputs: the fill. Errors: none."""
        self._record(**changes)
        return forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, answers if answers is not None else _answers(), AT)

    # ------------------------------------------------------------ LS-J-01

    def test_lsj_01_loads_a_made_up_template(self) -> None:
        """A made-up template loads with its field ids in order. Inputs: none. Outputs: none. Errors: none."""
        loaded = forms.load_form_template(_template_json())
        self.assertEqual(loaded["status"], "OK")
        self.assertEqual(loaded["field_ids"], ["F1", "F2", "F3"])
        self.assertEqual(sum(1 for p in loaded["template"]["parts"] if p["kind"] == "PRESCRIBED"), 2)
        self.assertEqual(len(loaded["template_sha256"]), 64)
        self.assertEqual(loaded["template_sha256"], forms.load_form_template(_template_json())["template_sha256"])
        provincial = forms.load_form_template(_template_json(court="OTHER", official_page_url=None, reviewed_by="REVIEWER"))
        self.assertIsNone(provincial["template"]["official_page_url"])

    def test_lsj_01_refuses_official_claims_and_bad_hosts(self) -> None:
        """Official claims, other hosts and repeated ids are refused. Inputs: none. Outputs: none. Errors: none."""
        claim = copy.deepcopy(TEMPLATE)
        claim["parts"][0]["text"] = "This is the Official Form."
        with self.assertRaisesRegex(ValueError, "^FM_CLAIMS_OFFICIAL"):
            forms.load_form_template(json.dumps(claim))
        with self.assertRaisesRegex(ValueError, "^FM_BAD_TEMPLATE"):
            forms.load_form_template(_template_json(source_url="https://example.com/rules"))
        with self.assertRaisesRegex(ValueError, "^FM_BAD_TEMPLATE"):
            forms.load_form_template(_template_json(source_url="http://www.bclaws.gov.bc.ca/rules"))
        with self.assertRaisesRegex(ValueError, "^FM_BAD_TEMPLATE"):
            forms.load_form_template(_template_json(official_page_url="https://www.bclaws.gov.bc.ca/rules"))
        twice = copy.deepcopy(TEMPLATE)
        twice["parts"][2]["field_id"] = "F1"
        with self.assertRaisesRegex(ValueError, "^FM_BAD_TEMPLATE"):
            forms.load_form_template(json.dumps(twice))
        with self.assertRaisesRegex(ValueError, "^FM_BAD_TEMPLATE"):
            forms.load_form_template("not json")
        with self.assertRaisesRegex(ValueError, "^FM_BAD_TEMPLATE"):
            forms.load_form_template(_template_json(extra_key="x"))
        advice = copy.deepcopy(TEMPLATE)
        advice["parts"][1]["label"] = "You will win this case, so say why"
        with self.assertRaisesRegex(ValueError, "^FM_NOT_CLERK"):
            forms.load_form_template(json.dumps(advice))

    # ------------------------------------------------------------ LS-J-02

    def test_lsj_02_records_only_prescribed_wording(self) -> None:
        """A template whose wording is in the regulation is recorded with its licence lines. Inputs: none. Outputs: none. Errors: none."""
        first = self._record()
        self.assertEqual(first["status"], "RECORDED")
        self.assertEqual(len(first["licence_lines"]), 2)
        self.assertEqual(first["licence_lines"][0], "Built from the prescribed wording in SYNTH Court Rules, 99, under the "
                         "King's Printer Licence – British Columbia. This is not an official version.")
        self.assertTrue(first["licence_lines"][1].startswith('NOT CHECKED: the BC Laws "Important Information" page'))
        self.assertEqual(first["review_line"], "NOT CHECKED: no person has reviewed this form template.")
        self.assertEqual(self._record()["status"], "ALREADY_RECORDED")
        provincial = self._record(form_id="SYNTH-FORM-98", court="BC_PROVINCIAL", reviewed_by="REVIEWER")
        self.assertEqual(len(provincial["licence_lines"]), 3)
        self.assertTrue(provincial["licence_lines"][1].startswith("NOT CHECKED: whether this Provincial Court form"))
        self.assertEqual(provincial["review_line"], "Reviewed by REVIEWER.")
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fm_templates").fetchone()[0], 2)

    def test_lsj_02_refuses_wording_not_in_the_regulation(self) -> None:
        """Changed wording and an unlocked regulation are refused. Inputs: none. Outputs: none. Errors: none."""
        changed = copy.deepcopy(TEMPLATE)
        changed["parts"][3]["text"] = SECOND_TEXT.replace("must say", "should say")
        with self.assertRaisesRegex(ValueError, "^FM_NOT_PRESCRIBED: part 4"):
            forms.record_form_template(self.db, json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "^FM_UNKNOWN_REGULATION"):
            self._record(regulation_doc_id="SYNTH-REG-404")
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fm_templates").fetchone()[0], 0)

    # ------------------------------------------------------------ LS-J-03

    def test_lsj_03_fills_fields_and_keeps_prescribed_text(self) -> None:
        """Fields take answers, prescribed text stays exact and versions count up. Inputs: none. Outputs: none. Errors: none."""
        partial = self._fill({"F1": "First fact\nSecond fact", "F2": "2026-01-12"})
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["missing"], ["F3"])
        self.assertEqual(partial["version"], 1)
        blocks = partial["blocks"]
        self.assertEqual(blocks[0], {"kind": "HEADING", "text": "Style of proceeding (as you entered it): Made-up matter"})
        self.assertEqual([b["text"] for b in blocks if b["kind"] == "PRESCRIBED"], [FIRST_TEXT, SECOND_TEXT])
        fields = [b["text"] for b in blocks if b["kind"] == "FIELD"]
        self.assertEqual(fields, ["Facts you rely on: First fact\nSecond fact", "Date of the main event: 2026-01-12", "Order you ask for: ________"])
        second = forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, _answers(F3="A made-up order."), AT)
        self.assertEqual((second["version"], second["complete"], second["missing"]), (2, True, []))
        self.assertEqual(second["filled_id"], partial["filled_id"] + 1)
        warned = forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, _answers(F3="You will win this case."), AT)
        self.assertEqual(len(warned["warnings"]), 1)
        self.assertIn("Field F3", warned["warnings"][0])
        self.assertEqual(warned["version"], 3)

    def test_lsj_03_refuses_bad_answers(self) -> None:
        """Unknown fields, bad dates and unknown matters or forms are refused. Inputs: none. Outputs: none. Errors: none."""
        self._record()
        with self.assertRaisesRegex(ValueError, "^FM_BAD_ANSWERS"):
            forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, {"F9": "x"}, AT)
        with self.assertRaisesRegex(ValueError, "^FM_BAD_ANSWERS"):
            forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, {"F2": "soon"}, AT)
        with self.assertRaisesRegex(ValueError, "^FM_BAD_ANSWERS"):
            forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, {"F1": []}, AT)
        with self.assertRaisesRegex(ValueError, "^FM_UNKNOWN_MATTER"):
            forms.fill_form(self.db, "SYNTH-FORM-99", "MATTER-SYNTH-9999", _answers(), AT)
        with self.assertRaisesRegex(ValueError, "^FM_UNKNOWN_FORM"):
            forms.fill_form(self.db, "NO-SUCH-FORM", MATTER, _answers(), AT)
        with self.assertRaisesRegex(ValueError, "^FM_BAD_TIME"):
            forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, _answers(), "2026-11-20T09:00:00")
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fm_filled").fetchone()[0], 0)

    # ------------------------------------------------------------ LS-J-04

    def test_lsj_04_prints_with_the_statement_once(self) -> None:
        """A Supreme Court print has the 5 cm area and the licence statement once. Inputs: none. Outputs: none. Errors: none."""
        filled = self._fill()
        printed = forms.build_form_print(self.db, filled["filled_id"])
        self.assertEqual(printed["print"], {"paper": "8.5 x 11 in", "paper_colour": "white or off-white",
                                            "first_page_blank_cm": 5, "margins_cm": None})
        statement = [b for b in printed["blocks"] if b["kind"] == "STATEMENT"]
        self.assertEqual(len(statement), 1)
        self.assertEqual(evidence.check_kpl_statement(statement[0]["text"])["status"], "VERBATIM_OK")
        self.assertEqual(printed["text"].count(oracle.BC_KPL_STATEMENT), 1)
        for block in printed["blocks"]:
            if block["kind"] in ("HEADING", "PRESCRIBED", "FIELD"):
                self.assertNotIn("official", block["text"].lower())
        self.assertEqual(printed["blocks"][-1]["text"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(printed["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertIn(forms.MARGINS_LINE, printed["licence_lines"])
        self.assertEqual(printed["text_sha256"], hashlib.sha256(printed["text"].encode("utf-8")).hexdigest())
        self.assertEqual(printed["official_page_line"], "The government's own fillable file is on its court forms page: "
                         "https://www2.gov.bc.ca/synth-forms. Open it there yourself if you want the official file.")
        self.assertFalse(any(word in printed["text"].lower() for word in ("<img", "logo", "crest")))

    def test_lsj_04_marks_unchecked_courts(self) -> None:
        """Another court's print says its rules were not checked. Inputs: none. Outputs: none. Errors: none."""
        filled = self._fill(court="OTHER", official_page_url=None)
        printed = forms.build_form_print(self.db, filled["filled_id"])
        self.assertIsNone(printed["print"]["first_page_blank_cm"])
        self.assertIsNone(printed["print"]["paper_colour"])
        self.assertIn("NOT CHECKED: this court's paper and margin rules.", printed["licence_lines"])
        self.assertIsNone(printed["official_page_line"])
        with self.assertRaisesRegex(ValueError, "^FM_UNKNOWN_FILL"):
            forms.build_form_print(self.db, 999)
        with self.assertRaisesRegex(ValueError, "^FM_UNKNOWN_FILL"):
            forms.build_form_print(self.db, "1")

    # ------------------------------------------------------------ LS-J-05

    def test_lsj_05_forms_screen_plugs_in(self) -> None:
        """The screen shows as built and fills and prints through the page's own server function. Inputs: none. Outputs: none. Errors: none."""
        self.assertIn("forms", ui.build_screen_handlers())
        checked = ui.check_legal_ui_files(str(UI_FOLDER))
        self.assertEqual(checked["status"], "PASS", checked["problems"])
        self.assertIn("screen_forms.js", checked["files_checked"])
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        handlers = ui.build_screen_handlers()
        headers = {"Host": "127.0.0.1:8530", "Content-Type": "application/json"}

        def call(method: str, path: str, body: object = None) -> dict:
            """Send one request through the page's server function. Inputs: method, path, body. Outputs: the reply. Errors: none."""
            raw = None if body is None else json.dumps(body).encode("utf-8")
            return ui.handle_legal_request(config, {"method": method, "path": path, "headers": headers, "body": raw, "client_ip": "127.0.0.1"}, handlers)

        screens = json.loads(call("GET", "/api/legal/screens")["body"])["screens"]
        self.assertTrue(next(s for s in screens if s["screen_id"] == "forms")["built"])
        recorded = call("POST", "/api/legal/forms/template", {"template_json": _template_json()})
        self.assertEqual(recorded["http_status"], 200)
        listed = json.loads(call("GET", "/api/legal/forms/templates")["body"])["templates"]
        self.assertEqual([t["form_id"] for t in listed], ["SYNTH-FORM-99"])
        filled = call("POST", "/api/legal/forms/fill", {"form_id": "SYNTH-FORM-99", "case_id": MATTER, "answers": _answers(), "at": AT})
        self.assertEqual(filled["http_status"], 200)
        filled_id = json.loads(filled["body"])["filled_id"]
        printed = call("GET", f"/api/legal/forms/print?filled_id={filled_id}")
        self.assertEqual(printed["http_status"], 200)
        self.assertEqual(printed["headers"]["Cache-Control"], "no-store")
        self.assertEqual(json.loads(printed["body"])["text"].count(oracle.BC_KPL_STATEMENT), 1)
        copy_reply = call("POST", "/api/legal/forms/save", {"filled_id": filled_id, "at": AT})
        self.assertEqual(copy_reply["http_status"], 200)
        saved = json.loads(copy_reply["body"])
        self.assertEqual(saved["file_name"], f"{MATTER}-SYNTH-FORM-99-v1.txt")
        with sqlite3.connect(self.db) as conn:
            receipts = conn.execute("SELECT filled_id, text_sha256 FROM fm_saved_copies").fetchall()
        self.assertEqual(receipts, [(filled_id, saved["text_sha256"])])

    def test_lsj_05_refuses_bad_requests(self) -> None:
        """Bad ids, unknown paths and wrong request shapes are refused. Inputs: none. Outputs: none. Errors: none."""
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        bad_id = forms.handle_screen_request(config, {"method": "GET", "path": "/print", "query": {"filled_id": "abc"}, "body": None})
        self.assertEqual(bad_id["http_status"], 400)
        unknown = forms.handle_screen_request(config, {"method": "GET", "path": "/nothing", "query": {}, "body": None})
        self.assertEqual(unknown["http_status"], 404)
        wrong = forms.handle_screen_request(config, {"method": "POST", "path": "/templates", "query": {}, "body": {}})
        self.assertEqual(wrong["http_status"], 405)
        extra = forms.handle_screen_request(config, {"method": "POST", "path": "/save", "query": {}, "body": {"filled_id": 1, "at": AT, "db_path": "x"}})
        self.assertEqual(extra["http_status"], 400)
        missing = forms.handle_screen_request(config, {"method": "POST", "path": "/fill", "query": {}, "body": {"form_id": "x"}})
        self.assertEqual(missing["http_status"], 400)
        unrecorded = forms.handle_screen_request(config, {"method": "POST", "path": "/save", "query": {}, "body": {"filled_id": 999, "at": AT}})
        self.assertEqual(unrecorded["http_status"], 400)
        self.assertIn("FM_UNKNOWN_FILL", json.loads(unrecorded["body"])["reason"])


class UclrcdeBatchB25DocumentTests(unittest.TestCase):
    """B25 job 4: finished documents in Word and PDF, read back before they are handed over."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: B25 document -> read back before hand-over")

    def setUp(self) -> None:
        """Make a temporary database with the made-up matter, locked regulation and recorded form. Inputs: none. Outputs: none. Errors: none."""
        import uclrcde_document as document

        self.document = document
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_b25doc_")
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Supreme Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-REG-1", "SYNTH Court Rules", REGULATION_TEXT, "MADE_UP")
        forms.record_form_template(self.db, _template_json())

    def _fill(self, answers: dict | None = None) -> dict:
        """Fill the made-up form. Inputs: answers. Outputs: the fill. Errors: none."""
        return forms.fill_form(self.db, "SYNTH-FORM-99", MATTER, answers if answers is not None else _answers(), AT)

    def _save(self, filled_id: int, **changes) -> dict:
        """Save a finished Word file. Inputs: a fill id and save changes. Outputs: the saved document. Errors: none."""
        options = {"draft": False, "approved": True}
        options.update(changes)
        return self.document.save_document(self.db, filled_id, AT, **options)

    # ------------------------------------------------------------ Word package, determinism, read-back

    def test_b25doc_1_valid_word_package_and_identical_bytes(self) -> None:
        """The file is a valid Word package, Letter size, locked fixed words, named blanks, page numbers; two runs match byte for byte."""
        import io
        import zipfile

        filled = self._fill()
        first, second = self._save(filled["filled_id"]), self._save(filled["filled_id"])
        self.assertEqual(first["docx_bytes"], second["docx_bytes"])
        self.assertEqual(first["docx_sha256"], second["docx_sha256"])
        self.assertEqual(len(first["docx_sha256"]), 64)
        self.assertTrue(first["file_name"].endswith(".docx"))
        with zipfile.ZipFile(io.BytesIO(first["docx_bytes"])) as package:
            self.assertIsNone(package.testzip())
            names = package.namelist()
            self.assertEqual(names, ["[Content_Types].xml", "_rels/.rels", "word/document.xml",
                                     "word/_rels/document.xml.rels", "word/styles.xml", "word/numbering.xml",
                                     "word/footer1.xml", "docProps/core.xml"])
            xml = package.read("word/document.xml").decode("utf-8")
            footer = package.read("word/footer1.xml").decode("utf-8")
            infos = {info.filename: info.date_time for info in package.infolist()}
        self.assertIn('w:w="12240" w:h="15840"', xml)
        self.assertIn("sdtContentLocked", xml)
        self.assertIn('<w:tag w:val="fixed-1"/>', xml)
        for field_id in ("F1", "F2", "F3", "signature", "printed_name", "date_signed"):
            self.assertIn(f'<w:tag w:val="{field_id}"/>', xml)
        self.assertIn(" PAGE ", footer)
        self.assertTrue(all(stamp == (1980, 1, 1, 0, 0, 0) for stamp in infos.values()))
        paragraphs = self.document.document_paragraphs(self.db, filled["filled_id"])
        self.assertEqual(self.document.verify_docx(first["docx_bytes"], paragraphs)["status"], "MATCH")
        texts = self.document.extract_docx_text(first["docx_bytes"])
        self.assertIn(FIRST_TEXT, texts)
        self.assertIn(self.document.NO_LAWYER_LINE, texts)
        self.assertIn(core.LEGAL_INFORMATION_NOTICE, texts)

    def test_b25doc_2_one_changed_fixed_word_is_caught_by_the_read_back(self) -> None:
        """Changing one fixed word inside the finished file makes the read-back DIFFERENT, and a mismatch hands over no file."""
        import io
        import zipfile

        filled = self._fill()
        saved = self._save(filled["filled_id"])
        paragraphs = self.document.document_paragraphs(self.db, filled["filled_id"])
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(saved["docx_bytes"])) as package:
            entries = [(info.filename, package.read(info.filename)) for info in package.infolist()]
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
            for name, data in entries:
                if name == "word/document.xml":
                    data = data.replace(b"must state the facts", b"must state the tales")
                package.writestr(name, data)
        changed = buffer.getvalue()
        self.assertNotEqual(changed, saved["docx_bytes"])
        self.assertEqual(self.document.verify_docx(changed, paragraphs)["status"], "DIFFERENT")
        with self.assertRaisesRegex(ValueError, "^DOC_NOT_A_WORD_FILE"):
            self.document.extract_docx_text(b"this is not a word file")

    def test_b25doc_3_unapproved_save_is_refused(self) -> None:
        """Without approval there is no file. Inputs: none. Outputs: none. Errors: none."""
        filled = self._fill()
        with self.assertRaisesRegex(ValueError, "^DOC_NOT_APPROVED"):
            self.document.save_document(self.db, filled["filled_id"], AT, approved=False)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM doc_saved").fetchone()[0], 0)

    # ------------------------------------------------------------ save refuses while a check fails; the draft route

    def test_b25doc_4_missing_answer_stops_save_and_draft_says_so_first(self) -> None:
        """A missing answer stops Save; the draft's first lines say DRAFT and name the missing answer."""
        filled = self._fill({"F1": ["A made-up fact."], "F2": "2026-01-12"})
        self.assertEqual(filled["missing"], ["F3"])
        with self.assertRaisesRegex(ValueError, "^DOC_SAVE_REFUSED"):
            self._save(filled["filled_id"])
        draft = self._save(filled["filled_id"], draft=True)
        self.assertTrue(draft["draft"])
        self.assertTrue(draft["file_name"].endswith("-DRAFT.docx"))
        texts = self.document.extract_docx_text(draft["docx_bytes"])
        self.assertEqual(texts[0], self.document.DRAFT_FIRST_LINE)
        self.assertTrue(texts[1].startswith("Not checked: "))
        self.assertIn("missing answer", texts[1])
        self.assertIn("F3", texts[1])
        self.assertIn(self.document.NO_LAWYER_LINE, texts)

    def test_b25doc_5_quote_not_found_stops_save(self) -> None:
        """A quote that is not in its locked document stops Save; the same quote found word for word does not."""
        filled = self._fill()
        bad = [{"doc_id": "SYNTH-REG-1", "quote": "A made-up quote that is nowhere in the regulation."}]
        with self.assertRaisesRegex(ValueError, "^DOC_SAVE_REFUSED"):
            self._save(filled["filled_id"], quotes=bad)
        draft = self._save(filled["filled_id"], draft=True, quotes=bad)
        texts = self.document.extract_docx_text(draft["docx_bytes"])
        self.assertEqual(texts[0], self.document.DRAFT_FIRST_LINE)
        self.assertIn("quote not found", texts[1])
        good = [{"doc_id": "SYNTH-REG-1", "quote": FIRST_TEXT}]
        self.assertFalse(self._save(filled["filled_id"], quotes=good)["draft"])

    def test_b25doc_6_case_not_in_the_library_stops_save(self) -> None:
        """A made-up case, named in the save or written in an answer, stops Save."""
        filled = self._fill()
        with self.assertRaisesRegex(ValueError, "^DOC_SAVE_REFUSED"):
            self._save(filled["filled_id"], cases=["2099 BCSC 1234"])
        with self.assertRaisesRegex(ValueError, "^DOC_SAVE_REFUSED"):
            self._save(filled["filled_id"], cases=["Roe v Doe"])
        draft = self._save(filled["filled_id"], draft=True, cases=["2099 BCSC 1234"])
        self.assertIn("case not in the library", self.document.extract_docx_text(draft["docx_bytes"])[1])
        cited = self._fill(_answers(F3="An order, as in 2099 BCSC 1234, that the made-up notice is set aside."))
        with self.assertRaisesRegex(ValueError, "^DOC_SAVE_REFUSED"):
            self._save(cited["filled_id"])

    def test_b25doc_7_lawyer_review_line_replaces_the_no_lawyer_line(self) -> None:
        """Every saved file says no lawyer reviewed it, until one has. Inputs: none. Outputs: none. Errors: none."""
        filled = self._fill()
        plain = self.document.extract_docx_text(self._save(filled["filled_id"])["docx_bytes"])
        self.assertIn(self.document.NO_LAWYER_LINE, plain)
        reviewed = self.document.extract_docx_text(
            self._save(filled["filled_id"], lawyer_reviewed_by="J Roe")["docx_bytes"])
        self.assertIn("Reviewed by a lawyer: J Roe.", reviewed)
        self.assertNotIn(self.document.NO_LAWYER_LINE, reviewed)

    # ------------------------------------------------------------ versions

    def test_b25doc_8_version_1_survives_version_3_and_restore_makes_a_new_version(self) -> None:
        """Version 1 is still there after version 3; opening changes nothing; bringing it back makes version 4."""
        first = self._fill(_answers(F3="The first made-up order."))
        self._fill(_answers(F3="The second made-up order."))
        third = self._fill(_answers(F3="The third made-up order."))
        self.assertEqual(third["version"], 3)
        versions = self.document.list_document_versions(self.db, MATTER, "SYNTH-FORM-99")["versions"]
        self.assertEqual([v["version"] for v in versions], [1, 2, 3])
        opened = self.document.open_document_version(self.db, first["filled_id"])
        self.assertIn("The first made-up order.", "\n".join(self.document.extract_docx_text(opened["docx_bytes"])))
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fm_filled").fetchone()[0], 3)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM doc_saved").fetchone()[0], 0)
        restored = self.document.restore_document_version(self.db, first["filled_id"], AT)
        self.assertEqual(restored["version"], 4)
        versions = self.document.list_document_versions(self.db, MATTER, "SYNTH-FORM-99")["versions"]
        self.assertEqual([v["version"] for v in versions], [1, 2, 3, 4])
        again = self.document.open_document_version(self.db, first["filled_id"])
        self.assertEqual(again["docx_sha256"], opened["docx_sha256"])
        self.assertEqual(again["docx_bytes"], opened["docx_bytes"])

    # ------------------------------------------------------------ print page for PDF

    def test_b25doc_9_print_page_is_a_separate_full_size_document(self) -> None:
        """The print page is Letter, numbered, signed, and never calls the phone screen its preview."""
        filled = self._fill()
        page = self.document.build_print_document(self.db, filled["filled_id"])
        self.assertEqual(page["paper"], "Letter (8.5 x 11 in)")
        self.assertIn("@page { size: Letter;", page["html"])
        self.assertIn("<ol>", page["html"])
        self.assertIn(FIRST_TEXT, page["html"])
        self.assertIn("Signed:", page["html"])
        self.assertIn(self.document.NO_LAWYER_LINE, page["html"])
        self.assertNotIn("preview", page["html"].lower())
        self.assertIn("Print", page["how_to"])
        self.assertIn("separate page", page["how_to"])

    # ------------------------------------------------------------ through the page

    def test_b25doc_10_through_the_page_answer_approve_save(self) -> None:
        """Through the real page routes: fill, approve and save a Word file; a failing save is refused; a draft carries its warning."""
        import base64

        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        headers = {"Host": "127.0.0.1:8530", "Content-Type": "application/json"}

        def call(method: str, path: str, body: object = None) -> dict:
            """Send one request through the page's server function. Inputs: method, path, body. Outputs: the reply. Errors: none."""
            raw = None if body is None else json.dumps(body).encode("utf-8")
            return ui.handle_legal_request(config, {"method": method, "path": path, "headers": headers,
                                                    "body": raw, "client_ip": "127.0.0.1"}, ui.build_screen_handlers())

        filled = call("POST", "/api/legal/forms/fill", {"form_id": "SYNTH-FORM-99", "case_id": MATTER,
                                                        "answers": _answers(), "at": AT})
        self.assertEqual(filled["http_status"], 200)
        filled_id = json.loads(filled["body"])["filled_id"]
        body = {"filled_id": filled_id, "at": AT, "approved": True, "draft": False,
                "quotes": [], "cases": [], "lawyer_reviewed_by": None}
        saved = call("POST", "/api/legal/forms/save_docx", body)
        self.assertEqual(saved["http_status"], 200, saved["body"])
        payload = json.loads(saved["body"])
        data = base64.b64decode(payload["docx_base64"])
        self.assertEqual(hashlib.sha256(data).hexdigest(), payload["docx_sha256"])
        self.assertIn(FIRST_TEXT, self.document.extract_docx_text(data))
        partial = call("POST", "/api/legal/forms/fill", {"form_id": "SYNTH-FORM-99", "case_id": MATTER,
                                                         "answers": {"F1": ["A made-up fact."], "F2": "2026-01-12"}, "at": AT})
        partial_id = json.loads(partial["body"])["filled_id"]
        refused = call("POST", "/api/legal/forms/save_docx", {**body, "filled_id": partial_id})
        self.assertEqual(refused["http_status"], 400)
        self.assertIn("DOC_SAVE_REFUSED", json.loads(refused["body"])["reason"])
        drafted = call("POST", "/api/legal/forms/save_docx", {**body, "filled_id": partial_id, "draft": True})
        self.assertEqual(drafted["http_status"], 200, drafted["body"])
        draft_texts = self.document.extract_docx_text(base64.b64decode(json.loads(drafted["body"])["docx_base64"]))
        self.assertEqual(draft_texts[0], self.document.DRAFT_FIRST_LINE)
        self.assertIn("missing answer", draft_texts[1])
        printed = call("GET", f"/api/legal/forms/print_document?filled_id={filled_id}")
        self.assertEqual(printed["http_status"], 200)
        self.assertIn("@page { size: Letter;", json.loads(printed["body"])["html"])
        versions = call("GET", f"/api/legal/forms/versions?case_id={MATTER}&form_id=SYNTH-FORM-99")
        self.assertEqual([v["version"] for v in json.loads(versions["body"])["versions"]], [1, 2])
        restored = call("POST", "/api/legal/forms/restore", {"filled_id": filled_id, "at": AT})
        self.assertEqual(json.loads(restored["body"])["version"], 3)
        checked = ui.check_legal_ui_files(str(UI_FOLDER))
        self.assertEqual(checked["status"], "PASS", checked["problems"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
