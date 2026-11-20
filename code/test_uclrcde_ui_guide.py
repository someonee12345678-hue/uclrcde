"""Synthetic offline tests for the guide screen (Batch UI-3).

Made-up matters, maps, documents and paragraphs only, in temporary folders. No network.
Run from code/ with python3 test_uclrcde_ui_guide.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_answer_gate as answer_gate
import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_procedure as procedure
import uclrcde_ui as ui
import uclrcde_ui_creator as creator
import uclrcde_ui_guide as guide
import uclrcde_ui_route as route

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
MATTER = "MATTER-SYNTH-0001"
MAP_ID = "MAP-SYNTH-GUIDE"
AT = "2026-11-20T09:00:00-08:00"
CLAIM_TEXT = "The claimant asks for payment of 500 dollars."
NOTICE_TEXT = "The claimant served a notice of application on the respondent."
PARAGRAPH = ("On 2026-03-02 the claimant served a notice of application asking for $1,250.00. "
             "A reply is due within 14 days. See paragraph 7.")


def _map_json() -> str:
    """A made-up BC map. Inputs: none. Outputs: JSON text. Errors: none."""
    return json.dumps({
        "map_id": MAP_ID, "version": 1, "matter_type": "SYNTH-GUIDE", "jurisdiction": "BC",
        "title": "Made-up route", "written_by": "JD", "written_on": "2026-01-05",
        "reviewer": {"role": "lawyer", "signed_off_by": None, "signed_off_on": None},
        "steps": [
            {"step_id": "S1", "name": "Start of claim", "needs": [], "proof": "DOCUMENT"},
            {"step_id": "S2", "name": "Reply filed", "needs": ["step:S1"], "proof": "NONE",
             "deadline": {"counted_from": "S1", "court_days": 7, "rule_ref": "Made-up Rule 1"}},
            {"step_id": "S3", "name": "Hearing", "needs": [], "proof": "NONE"},
        ],
        "decision_tables": [],
    })


def _step_note(step_id: str, phase: str, **changes) -> dict:
    """A made-up step note. Inputs: a step id, a phase and changes. Outputs: a dict. Errors: none."""
    built = {"step_id": step_id, "phase": phase, "explain": ["Short explanation."], "file_what": "A made-up form.",
             "file_where": "The court registry.", "file_how": "Bring it in person.", "serve_methods": [],
             "costs_and_penalties": [], "if_unfair": []}
    built.update(changes)
    return built


def _notes_json() -> str:
    """Made-up route notes where S1 lists a service method. Inputs: none. Outputs: JSON text. Errors: none."""
    return json.dumps({
        "notes_id": "NOTES-SYNTH-GUIDE", "version": 1, "map_id": MAP_ID, "written_by": "JD", "written_on": "2026-11-19",
        "reviewer": {"signed_off_by": None, "signed_off_on": None},
        "steps": [_step_note("S1", "BEGINNING", serve_methods=["personal service"]), _step_note("S2", "MIDDLE"),
                  _step_note("S3", "END")]})


def _done(step_id: str, day: str, doc: str | None = None, quote: str | None = None) -> dict:
    """A DONE event. Inputs: a step, a date and optional proof. Outputs: a dict. Errors: none."""
    return {"kind": "DONE", "step_id": step_id, "done_on": day, "proof_doc_id": doc, "proof_quote": quote}


def _request(method: str, path: str, query: dict | None = None, body: dict | None = None) -> dict:
    """A screen request. Inputs: a method, a path, a query and a body. Outputs: a dict. Errors: none."""
    return {"method": method, "path": path, "query": query or {}, "body": body}


class UclrcdeBatchUI3Tests(unittest.TestCase):
    """Tests for instructions UI-3-01 to UI-3-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: QUESTIONS = TEN -> prism")

    def setUp(self) -> None:
        """Make a temporary database with the made-up matter, documents and map. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ui3_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-CLAIM", "Made-up claim", CLAIM_TEXT, "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-NOTICE", "Made-up notice", NOTICE_TEXT, "MADE_UP")
        procedure.record_procedure_map(self.db, _map_json())
        self.config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _s1_done(self) -> None:
        """Mark S1 done with proof, and record the route notes. Inputs: none. Outputs: none. Errors: none."""
        route.record_route_notes(self.db, _notes_json())
        route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17", "SYNTH-CLAIM", CLAIM_TEXT), AT)

    def _court_rows(self) -> None:
        """Record CD-1's carried court days. Inputs: none. Outputs: none. Errors: none."""
        court_days.record_court_days(self.db, "BC", copy.deepcopy(list(court_days.BC_COURT_DAY_ROWS)), dict(court_days.BC_COURT_DAY_CHECK))

    def _check(self, result: dict, item_id: str) -> dict:
        """Find one item of a check result. Inputs: a result and an item id. Outputs: the item. Errors: none."""
        return next(item for item in result["items"] if item["item_id"] == item_id)

    # ------------------------------------------------------------ UI-3-01

    def test_ui3_01_generates_ten_or_fewer_from_a_paragraph(self) -> None:
        """A pasted paragraph gives its questions in order, at most ten. Inputs: none. Outputs: none. Errors: none."""
        result = guide.generate_questions(PARAGRAPH, "CURRENT_NOTICE")
        self.assertEqual([q["text"] for q in result["questions"]], [
            "What happened on 2026-03-02, and which document shows it? (current notice)",
            "What does the claimant say happened, and what do you say? (current notice)",
            "Do you have a copy of the notice of application, and is it locked in the engine? (current notice)",
            "What is the $1,250.00 for, and which document proves it? (current notice)",
            "Do you have a copy of the reply, and is it locked in the engine? (current notice)",
            "From which day do the 14 days count, and what is the last day? "
            "Count it with the court-day table, never by guess. (current notice)",
            "What does paragraph 7 say, and do you agree, disagree or not know? (current notice)"])
        self.assertEqual([q["id"] for q in result["questions"]], ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7"])
        self.assertEqual(result["questions"][2]["why"], "notice of application")
        self.assertFalse(result["found_nothing"])
        self.assertIs(result["ai_used"], False)
        forty = " ".join(f"2026-01-{day:02d} 2026-02-{day:02d}" for day in range(1, 21))
        self.assertEqual(len(guide.generate_questions(forty, "WHOLE_PROCEEDING")["questions"]), 10)
        other = guide.generate_questions("Served on March 4, 2026.", "OTHER", "the appeal only")
        self.assertEqual(other["questions"][0]["text"], "What happened on March 4, 2026, and which document shows it? (the appeal only)")
        repeated = guide.generate_questions("The claimant and the claimant and the Claimant.", "WHOLE_PROCEEDING")
        self.assertEqual(len(repeated["questions"]), 1)

    def test_ui3_01_falls_back_and_refuses(self) -> None:
        """A paragraph with nothing in it gives two general questions, and bad input is refused. Inputs: none. Outputs: none. Errors: none."""
        result = guide.generate_questions("Thank you.", "CURRENT_NOTICE")
        self.assertTrue(result["found_nothing"])
        self.assertEqual([q["text"] for q in result["questions"]], [
            "What is this paragraph asking you to do? (current notice)", "Which document is this paragraph from? (current notice)"])
        with self.assertRaisesRegex(ValueError, "^GD_BAD_SCOPE"):
            guide.generate_questions("Thank you.", "OTHER")
        with self.assertRaisesRegex(ValueError, "^GD_BAD_SCOPE"):
            guide.generate_questions("Thank you.", "OTHER", "x" * 61)
        with self.assertRaisesRegex(ValueError, "^GD_BAD_SCOPE"):
            guide.generate_questions("Thank you.", "SOME")
        with self.assertRaisesRegex(ValueError, "^GD_BAD_PARAGRAPH"):
            guide.generate_questions("", "CURRENT_NOTICE")
        with self.assertRaisesRegex(ValueError, "^GD_BAD_PARAGRAPH"):
            guide.generate_questions("x" * 6001, "CURRENT_NOTICE")
        with self.assertRaisesRegex(ValueError, "^GD_BAD_PARAGRAPH"):
            guide.generate_questions(None, "CURRENT_NOTICE")  # type: ignore[arg-type]

    # ------------------------------------------------------------ UI-3-02

    def test_ui3_02_research_questions_feed_br1(self) -> None:
        """Research questions carry BR-1 requests and a run comes back with one label. Inputs: none. Outputs: none. Errors: none."""
        result = guide.generate_research_questions(PARAGRAPH, "CURRENT_NOTICE")
        self.assertEqual([q["category"] for q in result["questions"]][:4], ["LEGISLATION", "PROCEDURE", "CASE_LAW", "DEEPER"])
        first = result["questions"][0]
        self.assertEqual(first["text"], "Which rule or section sets out the notice of application? (current notice)")
        self.assertEqual(first["request"], {"question": first["text"], "phrases": ["notice of application"]})
        self.assertEqual(len(result["questions"]), 8)
        self.assertEqual(result["questions"][4]["term"], "reply")
        quoted = guide.generate_research_questions('The "show cause" hearing is under the Small Claims Rules.', "WHOLE_PROCEEDING")
        self.assertEqual([q["term"] for q in quoted["questions"]][::4], ["show cause", "Small Claims Rules"][:len(quoted["questions"][::4])])
        ran = guide.run_research_question(self.db, MATTER, first["request"], {})
        self.assertIn(ran["label"], answer_gate.ANSWER_LABELS)
        self.assertTrue(ran["reasons"])
        self.assertTrue(ran["hits"])
        self.assertEqual(ran["web_step"]["step"], "web")
        self.assertNotEqual(ran["web_step"]["status"], "OK")
        self.assertEqual(ran["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertIs(ran["ai_used"], False)

    def test_ui3_02_refuses_bad_requests(self) -> None:
        """Bad research requests and scopes are refused. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^BR_BAD_REQUEST"):
            guide.run_research_question(self.db, MATTER, {"question": "Which rule applies?"}, {})
        with self.assertRaisesRegex(ValueError, "^GD_BAD_SCOPE"):
            guide.generate_research_questions(PARAGRAPH, "SOME")
        with self.assertRaisesRegex(ValueError, "^GD_BAD_PARAGRAPH"):
            guide.generate_research_questions("   ", "CURRENT_NOTICE")
        with self.assertRaisesRegex(ValueError, "^GD_BAD_SCOPE"):
            guide.generate_research_questions(PARAGRAPH, "OTHER", "you will win this")
        self.assertTrue(guide.generate_research_questions("Thank you.", "CURRENT_NOTICE")["found_nothing"])

    # ------------------------------------------------------------ UI-3-03

    def test_ui3_03_guide_has_the_owners_four_parts(self) -> None:
        """The help guide has five sections, the first with the four parts, and lists a route's steps. Inputs: none. Outputs: none. Errors: none."""
        plain = guide.build_help_guide(self.db)
        self.assertEqual(len(plain["sections"]), 5)
        self.assertEqual([line.split(":")[0] for line in plain["sections"][0]["lines"]], ["History", "Context", "Remedy", "Supporting documents"])
        self.assertEqual(plain["sections"][3]["lines"], ["Open the court route to see the steps for your case."])
        self.assertEqual(plain["sections"][4]["lines"], ['Run the "did we check everything" list below and print it.'])
        self.assertEqual(plain["notice"], core.LEGAL_INFORMATION_NOTICE)
        routed = guide.build_help_guide(self.db, MATTER, MAP_ID)
        lines = routed["sections"][3]["lines"]
        self.assertEqual(lines[:3], ["Start of claim", "Reply filed", "Hearing"])
        self.assertEqual(lines[3], "Not checked by a lawyer: this procedure map has no lawyer sign-off.")

    def test_ui3_03_passes_route_errors(self) -> None:
        """A route error passes through unchanged. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            guide.build_help_guide(self.db, MATTER, "MAP-SYNTH-NONE")
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MATTER"):
            guide.build_help_guide(self.db, "MATTER-SYNTH-9999", MAP_ID)

    # ------------------------------------------------------------ UI-3-04

    def test_ui3_04_shows_code_evidence_beside_ticks(self) -> None:
        """Code checks sit beside the person's ticks and never change them. Inputs: none. Outputs: none. Errors: none."""
        self._s1_done()
        result = guide.build_check_everything(self.db, MATTER, MAP_ID)
        self.assertEqual([item["item_id"] for item in result["items"]], ["E1", "E2", "E3", "E4", "E5", "E6", "E7"])
        self.assertEqual(self._check(result, "E2")["code_check"], "NO")
        self.assertEqual(self._check(result, "E3")["code_check"], "NO")
        self.assertEqual(self._check(result, "E5")["code_check"], "NO")
        self.assertEqual(self._check(result, "E6")["code_check"], "NOT CHECKED")
        self.assertIsNone(self._check(result, "E1")["code_check"])
        self.assertEqual(result["code_checks_yes"], 0)
        self.assertEqual((result["done_count"], result["total"]), (0, 7))
        ticked = ui.record_checklist_event(self.db, MATTER, guide.CHECKLIST_ID, {"kind": "TICK", "item_id": "E1", "text": ""}, AT, guide.CHECK_ITEMS)
        self.assertEqual(ticked["done_count"], 1)
        ticked = ui.record_checklist_event(self.db, MATTER, guide.CHECKLIST_ID, {"kind": "TICK", "item_id": "E2", "text": ""}, AT, guide.CHECK_ITEMS)
        again = guide.build_check_everything(self.db, MATTER, MAP_ID)
        self.assertEqual(again["done_count"], 2)
        self.assertTrue(self._check(again, "E2")["done"])
        self.assertEqual(self._check(again, "E2")["code_check"], "NO")
        self.assertIn("[x] We reviewed every document from beginning to end.", again["print_text"])
        self.assertIn("    Code check: NO.", again["print_text"])
        self.assertTrue(again["print_text"].endswith(core.LEGAL_INFORMATION_NOTICE))

    def test_ui3_04_checks_deadlines_service_and_quotes(self) -> None:
        """Deadlines, service and quotes turn YES when the evidence is there. Inputs: none. Outputs: none. Errors: none."""
        self._s1_done()
        self._court_rows()
        proof = {"step_id": "S1", "document_doc_id": "SYNTH-CLAIM", "method": "personal service", "served_on": "2026-12-18",
                 "served_by": "JD", "recipient_role": "respondent"}
        route.record_service_proof(self.db, MATTER, MAP_ID, proof, AT)
        loaded = creator.load_question_set(json.dumps(creator.DEFAULT_QUESTION_SET))
        picked = creator.pick_questions(loaded, ["H1", "S1"], [])
        draft = creator.record_creator_draft(self.db, MATTER, picked, {"H1": ["The made-up notice was sent."], "S1": ["SYNTH-CLAIM: payment of 500 dollars"]}, AT)
        result = guide.build_check_everything(self.db, MATTER, MAP_ID)
        self.assertEqual(self._check(result, "E3")["code_check"], "YES")
        self.assertEqual(self._check(result, "E5")["code_check"], "YES")
        self.assertEqual(self._check(result, "E6")["code_check"], "YES")
        self.assertEqual(self._check(result, "E2")["code_check"], "NO")
        self.assertEqual(result["code_checks_yes"], 3)
        creator.record_creator_draft(self.db, MATTER, picked, {"H1": ["The made-up notice was sent."], "S1": ["SYNTH-CLAIM: payment of 900 dollars"]}, AT)
        worse = guide.build_check_everything(self.db, MATTER, MAP_ID)
        self.assertEqual(self._check(worse, "E6")["code_check"], "NO")
        self.assertGreater(draft["draft_id"], 0)

    def test_ui3_04_without_a_map_three_checks_are_not_checked(self) -> None:
        """Without a map, E2, E3 and E5 are NOT CHECKED. Inputs: none. Outputs: none. Errors: none."""
        result = guide.build_check_everything(self.db, MATTER)
        for item_id in ("E2", "E3", "E5", "E6"):
            self.assertEqual(self._check(result, item_id)["code_check"], "NOT CHECKED")
        self.assertEqual(sorted(item["item_id"] for item in result["items"] if item["code_check"] is None), ["E1", "E4", "E7"])

    def test_ui3_04_refuses_unknown_matter(self) -> None:
        """An unknown matter and unknown map are refused. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^GD_UNKNOWN_MATTER"):
            guide.build_check_everything(self.db, "MATTER-SYNTH-9999")
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            guide.build_check_everything(self.db, MATTER, "MAP-SYNTH-NONE")

    # ------------------------------------------------------------ UI-3-05

    def test_ui3_05_guide_screen_plugs_in(self) -> None:
        """The screen shows as built, the files pass and each address answers. Inputs: none. Outputs: none. Errors: none."""
        self.assertIn("guide", ui.build_screen_handlers())
        self.assertEqual(guide.SCREEN_ID, "guide")
        self.assertEqual(ui.check_legal_ui_files(str(UI_FOLDER))["status"], "PASS")
        self.assertTrue((UI_FOLDER / "screen_guide.js").is_file())

        def call(method: str, path: str, body: dict | None = None) -> dict:
            """Send one request through the legal server's own handler. Inputs: a method, a path and a body. Outputs: the reply. Errors: none."""
            headers = {"Host": "127.0.0.1:8530"}
            data = b""
            if body is not None:
                headers.update({"Origin": "http://127.0.0.1:8530", "Content-Type": "application/json"})
                data = json.dumps(body).encode("utf-8")
            return ui.handle_legal_request(self.config, {"method": method, "path": path, "headers": headers, "body": data,
                                                         "client_ip": "127.0.0.1"}, ui.build_screen_handlers())

        screens = json.loads(call("GET", "/api/legal/screens")["body"])["screens"]
        self.assertTrue(next(s for s in screens if s["screen_id"] == "guide")["built"])

        made = call("POST", "/api/legal/guide/questions", {"paragraph": PARAGRAPH, "scope": "CURRENT_NOTICE", "scope_note": None})
        self.assertEqual(made["http_status"], 200)
        self.assertEqual(len(json.loads(made["body"])["questions"]), 7)
        research = call("POST", "/api/legal/guide/research", {"paragraph": PARAGRAPH, "scope": "CURRENT_NOTICE", "scope_note": None})
        request = json.loads(research["body"])["questions"][0]["request"]
        ran = call("POST", "/api/legal/guide/run_research", {"case_id": MATTER, "request": request, "settings": {}})
        self.assertEqual(ran["http_status"], 200)
        self.assertIn(json.loads(ran["body"])["label"], answer_gate.ANSWER_LABELS)
        shown = call("GET", f"/api/legal/guide/guide?case_id={MATTER}&map_id={MAP_ID}")
        self.assertEqual(json.loads(shown["body"])["sections"][3]["lines"][0], "Start of claim")
        checked = call("GET", f"/api/legal/guide/check?case_id={MATTER}&map_id=")
        self.assertEqual(checked["http_status"], 200)
        event = {"kind": "TICK", "item_id": "E4", "text": ""}
        ticked = call("POST", "/api/legal/guide/checklist", {"case_id": MATTER, "map_id": None, "event": event, "at": AT})
        self.assertEqual(ticked["http_status"], 200)
        self.assertEqual(json.loads(ticked["body"])["done_count"], 1)
        with sqlite3.connect(self.db) as conn:
            rows = conn.execute("SELECT scope, checklist_id, kind, item_id FROM ui_checklist_events").fetchall()
        self.assertEqual(rows, [(MATTER, "check-everything", "TICK", "E4")])

    def test_ui3_05_refuses_bad_requests(self) -> None:
        """Bad bodies, queries, paths and methods are refused. Inputs: none. Outputs: none. Errors: none."""
        missing = guide.handle_screen_request(self.config, _request("POST", "/questions", body={"scope": "CURRENT_NOTICE", "scope_note": None}))
        self.assertEqual(missing["http_status"], 400)
        extra = guide.handle_screen_request(self.config, _request("POST", "/questions", body={
            "paragraph": "x", "scope": "CURRENT_NOTICE", "scope_note": None, "db_path": "other.db"}))
        self.assertEqual(extra["http_status"], 400)
        unknown = guide.handle_screen_request(self.config, _request("GET", "/nothing"))
        self.assertEqual(unknown["http_status"], 404)
        wrong = guide.handle_screen_request(self.config, _request("GET", "/questions"))
        self.assertEqual(wrong["http_status"], 405)
        bad_scope = guide.handle_screen_request(self.config, _request("POST", "/questions", body={
            "paragraph": "x", "scope": "SOME", "scope_note": None}))
        self.assertEqual(bad_scope["http_status"], 400)
        self.assertIn("GD_BAD_SCOPE", json.loads(bad_scope["body"])["reason"])
        no_query = guide.handle_screen_request(self.config, _request("GET", "/check", query={"case_id": MATTER}))
        self.assertEqual(no_query["http_status"], 400)
        unknown_matter = guide.handle_screen_request(self.config, _request("GET", "/check", query={"case_id": "MATTER-SYNTH-9999", "map_id": ""}))
        self.assertEqual(unknown_matter["http_status"], 400)
        self.assertEqual(unknown_matter["headers"]["Cache-Control"], "no-store")
        bad_run = guide.handle_screen_request(self.config, _request("POST", "/run_research", body={
            "case_id": MATTER, "request": {"question": "x"}, "settings": {}}))
        self.assertEqual(bad_run["http_status"], 400)
        self.assertIn("BR_BAD_REQUEST", json.loads(bad_run["body"])["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
