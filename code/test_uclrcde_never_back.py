"""B31 (apccs #622): a fact the person takes out or corrects never comes back.

Five made-up cases. In each, a fact is added the way a person adds it on
the page (a Collect note, sorted as a fact), then corrected or taken out
the way a person does it on the page (a second note, sorted as a
correction naming the first fact). After the change, every place the old
version could come back is checked:

  1. the Prepare screen          4. the MCP tools (case_memory)
  2. the packet for the chatbot  5. the Word and PDF documents
  3. search results + the        6. an export (the lawyer triage brief)
     passage index

The old version must not appear in any of them as a current fact. The
history stays, marked SUPERSEDED -- that is the engine's own rule, and
case 5 checks the bad inputs: a correction naming a fact that is already
replaced, or another case's fact, is refused and changes nothing.

All data is made up. The page checks go through the real workspace
handler, the way test_uclrcde_ui.py drives it.
Run from the code/ folder: python3 test_uclrcde_never_back.py
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_document as document
import uclrcde_ui_forms as forms
import uclrcde_home as home
import uclrcde_mcp as mcp
import uclrcde_oracle_engine as oracle
import uclrcde_packet as packet
import uclrcde_passages as psg
import uclrcde_sources as sources
import uclrcde_ui as ui

CASE = "MATTER-B31-0001"
OTHER = "MATTER-B31-0002"
AT = "2099-01-01T00:00:00Z"
PORT = 8543
RULE = "RULE-B31"
NEED_DATE = "2099-09-10"
QUESTION = "What colour is the folder?"

FORM_TEMPLATE = {
    "form_id": "B31-FORM-1", "title": "Made-up notice", "court": "BC_SUPREME",
    "regulation_name": "B31 Court Rules", "form_number": "1", "regulation_doc_id": "B31-REG-1",
    "source_url": "https://www.bclaws.gov.bc.ca/civix/document/id/synth",
    "official_page_url": "https://www2.gov.bc.ca/synth-forms",
    "written_by": "CLAUDE", "written_on": "2026-11-20", "reviewed_by": None,
    "parts": [
        {"kind": "PRESCRIBED", "text": "State the facts relied on in numbered paragraphs."},
        {"kind": "FIELD", "field_id": "F1", "label": "Facts you rely on", "answer": "LIST", "required": True},
        {"kind": "FIELD", "field_id": "F2", "label": "Date of the main event", "answer": "DATE", "required": True},
        {"kind": "FIELD", "field_id": "F3", "label": "Order you ask for", "answer": "TEXT", "required": True},
    ],
}
REG_TEXT = ("B31 Court Rules, rule 1. State the facts relied on in numbered paragraphs. "
            "Rule 2. The party must say what order is asked for at the end of the form. "
            "Rule 3. Nothing else is prescribed.")


class NeverBackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: B31 -> a corrected fact never comes back", flush=True)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_b31_")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        folder = root / "ui"
        folder.mkdir()
        source_ui = Path(ui.__file__).resolve().parents[1] / "ui"
        for name in ui.PAGE_FILES:
            (folder / name).write_text((source_ui / name).read_text(encoding="utf-8"), encoding="utf-8")
        self.db = str(root / "state" / "b31.db")
        self.config = {"db_path": self.db, "ui_dir": str(folder), "port": PORT}
        for case_id in (CASE, OTHER):
            core.init_uclrcde_db_and_register_matter(
                self.db, case_id, "Made-up B31 case", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(
            self.db, CASE, "DOC-B31-1", "Synthetic source",
            "Section 1 The blue folder is closed.", "PUBLIC_LAW")
        # A registered rule, so the OP-1 packet can be built (fixture from
        # test_uclrcde_packet.py).
        core.ingest_and_lock_legal_source_document(
            self.db, CASE, "LAW-" + RULE, "Made-up rule",
            "The made-up form has a space for the deposit.", "PUBLIC_LAW")
        sources.record_law_section_dates(self.db, "LAW-" + RULE, "1", "2099-01-01", None,
                                         "https://law.example.invalid/b31", "Jane Roe")
        oracle.register_rule_version(self.db, RULE, "LAW-" + RULE, "1",
                                     "synthetic first version", "TIME_OF_NEED", "Jane Roe")
        core.ingest_and_lock_legal_source_document(
            self.db, CASE, "B31-REG-1", "B31 Court Rules", REG_TEXT, "MADE_UP")
        forms.record_form_template(self.db, json.dumps(FORM_TEMPLATE))

    # ------------------------------------------------------------ page hands
    def page(self, data, case=CASE):
        headers = {"Host": f"127.0.0.1:{PORT}", "Content-Type": "application/json",
                   "Origin": f"http://127.0.0.1:{PORT}"}
        request = {"method": "POST", "path": "/api/legal/app/workspace", "headers": headers,
                   "body": json.dumps({"case_id": case, **data}).encode("utf-8"),
                   "client_ip": "127.0.0.1"}
        reply = ui.handle_legal_request(self.config, request)
        return reply["http_status"], json.loads(reply["body"])

    def add_fact(self, text, case=CASE):
        ui.add_thread_note(self.db, case, "BURNER", text, AT)
        _status, collect = self.page({"op": "collect"}, case=case)
        note = next(i for i in collect["items"] if i["text"] == text)
        status, sorted_ = self.page({"op": "sort", "note": note["id"], "choice": "NEW_FACT"}, case=case)
        self.assertEqual(status, 200, sorted_)
        _s, collect = self.page({"op": "collect"}, case=case)
        return next(i["fact"] for i in collect["items"] if i["text"] == text)

    def correct_fact(self, text, target, case=CASE):
        ui.add_thread_note(self.db, case, "BURNER", text, AT)
        _status, collect = self.page({"op": "collect"}, case=case)
        note = next(i for i in collect["items"] if i["text"] == text)
        return self.page({"op": "sort", "note": note["id"], "choice": "CORRECTION",
                          "target": target}, case=case)

    # ------------------------------------------------------------ the places
    def prepare_facts(self):
        _status, prep = self.page({"op": "prepare"})
        return json.dumps(prep["sections"].get("Facts in time order", [])), prep

    def preview_text(self, prep):
        status, prev = self.page({"op": "preview", "revision": prep["revision"],
                                  "question": QUESTION, "phrases": ["blue folder"]})
        self.assertEqual(status, 200, prev)
        return prev["preview"]

    def op1_packet_facts(self):
        result = packet.build_case_packet(self.db, CASE, QUESTION, [RULE], NEED_DATE)
        self.assertEqual(result["status"], "READY", result)
        section = next(s for s in result["sections"] if s["heading"] == "Facts in time order")
        return result["packet_text"][section["start"]:section["end"]]

    def mcp_memory(self):
        response = mcp.handle_uclrcde_mcp_request(self.db, {
            "method": "POST", "path": "/mcp", "client_ip": "127.0.0.1",
            "body": {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {"name": "case_memory", "arguments": {"case_id": CASE}}},
            }, {}, "b31-test", rate_state={})
        body = response["body"]
        rpc = json.loads(body) if isinstance(body, str) else body
        # The tool's answer rides as JSON text inside the JSON-RPC result.
        return json.loads(rpc["result"]["content"][0]["text"])

    def check_all_places(self, old_token, new_token, *, doc_fact_text):
        """After a correction: the old token is a current fact NOWHERE;
        the new one is current where facts are shown. Returns nothing;
        asserts place by place so a failure names its place."""
        # 1. Prepare screen
        facts, prep = self.prepare_facts()
        self.assertNotIn(old_token, facts, "Prepare screen")
        if new_token:
            self.assertIn(new_token, facts, "Prepare screen")
        # 2. The packet for the chatbot (page preview + the OP-1 packet)
        self.assertNotIn(old_token, self.preview_text(prep), "packet (preview)")
        self.assertNotIn(old_token, self.op1_packet_facts(), "packet (OP-1 facts)")
        # 3. Search results, including the passage index
        status, found = self.page({"op": "passage_search", "query": old_token})
        self.assertEqual(status, 200, found)
        self.assertNotIn(old_token, json.dumps(found["results"]), "search results")
        direct = psg.search_passages(self.db, CASE, old_token)
        self.assertNotIn(old_token, json.dumps(direct["results"]), "passage index")
        # 4. MCP tools: the old fact may appear only marked SUPERSEDED
        #    (history); the current memory for a turn must not carry it.
        memory = self.mcp_memory()
        for item in memory["items"]:
            if old_token in json.dumps(item):
                self.assertEqual(item["status"], "SUPERSEDED",
                                 "MCP case_memory shows the old fact as current")
        turn = packet.case_memory_for_turn(self.db, CASE)
        self.assertNotIn(old_token, json.dumps(turn["items"]), "MCP memory for a turn")
        if new_token:
            self.assertIn(new_token, json.dumps(turn["items"]), "MCP memory for a turn")
        # 5. Word and PDF documents: the affidavit package is built from
        #    the person's confirmed prove sheet. Entered after the
        #    correction, it carries the new fact; the old fact text is
        #    refused (it is not on the sheet). A court form filled after
        #    the correction prints without the old fact too.
        sheet = home.start_prove_sheet(self.db, CASE, "A made-up order about the fence",
                                       "DOC-B31-1", "1", today="2099-01-20")
        home.record_prove_fact(self.db, CASE, sheet["sheet_id"], doc_fact_text)
        started = home.start_package(self.db, CASE, sheet["sheet_id"],
                                     {"name": "Jane Roe", "address": "123 Example Street",
                                      "occupation": "shopkeeper", "relationship": "applicant"},
                                     today="2099-01-20")
        package_id = started["package_id"]
        home.record_package_fact(self.db, CASE, package_id, doc_fact_text, "first-hand")
        built = home.build_package(self.db, CASE, package_id, 2, today="2099-01-20")
        self.assertEqual(built["status"], "BUILT", built)
        view = home.package_view(self.db, CASE, package_id)
        paragraphs = json.dumps([p["text"] for p in view["paragraphs"]])
        self.assertNotIn(old_token, paragraphs, "Word document (affidavit package)")
        filled = forms.fill_form(self.db, "B31-FORM-1", CASE,
                                 {"F1": [doc_fact_text], "F2": "2099-01-12",
                                  "F3": "An order that the fence be fixed."},
                                 "2099-01-20T00:00:00Z")
        print_page = document.build_print_document(self.db, filled["filled_id"])
        self.assertNotIn(old_token, print_page["text"], "PDF (print document)")
        # 6. An export: the lawyer triage brief
        brief = core.export_lawyer_triage_brief(self.db, CASE)
        self.assertNotIn(old_token, json.dumps(brief), "export (triage brief)")

    def run_case(self, old_text, correction_text, old_token, new_token):
        fact_id = self.add_fact(old_text)
        facts, prep = self.prepare_facts()
        self.assertIn(old_token, facts)                 # before: it IS current
        self.assertIn(old_token, self.preview_text(prep))
        status, sorted_ = self.correct_fact(correction_text, fact_id)
        self.assertEqual(status, 200, sorted_)
        self.check_all_places(old_token, new_token, doc_fact_text=correction_text)
        # History is kept, marked as replaced -- never silently deleted.
        memory = packet.consolidate_case_memory(self.db, CASE)
        history = [i for i in memory["history"] if old_token in json.dumps(i)]
        self.assertTrue(history, "the old fact must stay in history")
        self.assertTrue(all(i["status"] == "SUPERSEDED" for i in history))

    # ------------------------------------------------------------ the cases
    def test_case_1_a_corrected_date(self):
        self.run_case("The fence was fixed on 2099-01-05.",
                      "Actually, the fence was fixed on 2099-01-12.",
                      "2099-01-05", "2099-01-12")

    def test_case_2_a_corrected_name(self):
        self.run_case("Jonas Feld signed the note.",
                      "I meant Jonas Feldman signed the note.",
                      "Jonas Feld signed", "Jonas Feldman")

    def test_case_3_a_corrected_amount(self):
        self.run_case("The repair cost 500 dollars.",
                      "Actually, the repair cost 550 dollars.",
                      "500 dollars", "550 dollars")

    def test_case_4_a_fact_taken_out(self):
        self.run_case("The meeting happened on 2099-03-03.",
                      "That's wrong: the meeting never happened.",
                      "2099-03-03", None)

    def test_case_5_bad_inputs_change_nothing(self):
        fact_id = self.add_fact("The gate was locked on 2099-04-04.")
        other_id = self.add_fact("The other case fact is 2099-05-05.", case=OTHER)
        status, sorted_ = self.correct_fact("Actually, the gate was locked on 2099-04-06.", fact_id)
        self.assertEqual(status, 200, sorted_)
        # A second correction naming the already-replaced fact: refused.
        ui.add_thread_note(self.db, CASE, "BURNER", "Actually, the gate was locked on 2099-04-07.", AT)
        _s, collect = self.page({"op": "collect"})
        note = next(i for i in collect["items"] if i["text"].endswith("2099-04-07."))
        status, refused = self.page({"op": "sort", "note": note["id"], "choice": "CORRECTION",
                                     "target": fact_id})
        self.assertEqual(status, 200, refused)
        self.assertEqual(refused["status"], "REFUSED", refused)
        # A correction naming another case's fact: refused.
        ui.add_thread_note(self.db, CASE, "BURNER", "Actually, the gate was locked on 2099-04-08.", AT)
        _s, collect = self.page({"op": "collect"})
        note = next(i for i in collect["items"] if i["text"].endswith("2099-04-08."))
        status, refused = self.page({"op": "sort", "note": note["id"], "choice": "CORRECTION",
                                     "target": other_id})
        self.assertEqual(status, 200, refused)
        self.assertEqual(refused["status"], "REFUSED", refused)
        # The current fact is still the first correction, untouched.
        facts, _prep = self.prepare_facts()
        self.assertIn("2099-04-06", facts)
        self.assertNotIn("2099-04-07", facts)
        self.assertNotIn("2099-04-08", facts)
        # Bad inputs at the other places refuse cleanly, leaking nothing.
        status, _bad = self.page({"op": "passage_search", "query": "   "})
        self.assertEqual(status, 400)
        with self.assertRaises(ValueError):
            core.export_lawyer_triage_brief(self.db, "MATTER-B31-UNKNOWN")
        with self.assertRaises(ValueError):
            home.record_package_fact(self.db, CASE, 999999,
                                     "The gate was locked on 2099-04-04.", "first-hand")


if __name__ == "__main__":
    unittest.main()
