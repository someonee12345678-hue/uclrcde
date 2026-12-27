"""Synthetic offline tests for the court route screen (Batch UI-4).

Made-up matters, maps, documents and notes only, in temporary folders. No network.
Run from code/ with python3 test_uclrcde_ui_route.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_procedure as procedure
import uclrcde_ui as ui
import uclrcde_ui_route as route

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
MATTER = "MATTER-SYNTH-0001"
MAP_ID = "MAP-SYNTH-ROUTE"
FEES_TEXT = "A party who appeals late may be ordered to pay costs of 100 dollars."
CLAIM_TEXT = "The claimant asks for payment of 500 dollars."
FEES_SENTENCE = "A party who appeals late may be ordered to pay costs of 100 dollars."
AT = "2026-11-20T09:00:00-08:00"
NEED = "Bring two copies of the reply."


def _map_json() -> str:
    """A made-up BC map. Inputs: none. Outputs: JSON text. Errors: none."""
    return json.dumps({
        "map_id": MAP_ID, "version": 1, "matter_type": "SYNTH-ROUTE", "jurisdiction": "BC",
        "title": "Made-up route", "written_by": "JD", "written_on": "2026-01-05",
        "reviewer": {"role": "lawyer", "signed_off_by": None, "signed_off_on": None},
        "steps": [
            {"step_id": "S1", "name": "Start of claim", "needs": [], "proof": "DOCUMENT"},
            {"step_id": "S2", "name": "Reply filed", "needs": ["step:S1", NEED], "proof": "NONE",
             "deadline": {"counted_from": "S1", "court_days": 7, "rule_ref": "Made-up Rule 1"}},
            {"step_id": "S3", "name": "Hearing", "needs": [], "proof": "NONE"},
        ],
        "decision_tables": [],
    })


def _step_note(step_id: str, phase: str, **changes) -> dict:
    """A made-up step note. Inputs: a step id, a phase and changes. Outputs: a dict. Errors: none."""
    built = {"step_id": step_id, "phase": phase, "explain": ["Short explanation.", "A longer explanation."],
             "file_what": "A made-up form.", "file_where": "The court registry.", "file_how": "Bring it in person.",
             "serve_methods": [], "costs_and_penalties": [], "if_unfair": []}
    built.update(changes)
    return built


def _notes(version: int = 1, **changes) -> dict:
    """Made-up route notes. Inputs: a version and changes. Outputs: a dict. Errors: none."""
    cost = {"text": "Late appeals can carry costs.", "doc_id": "SYNTH-FEES", "quote": FEES_SENTENCE}
    built = {
        "notes_id": "NOTES-SYNTH-1", "version": version, "map_id": MAP_ID, "written_by": "JD", "written_on": "2026-11-19",
        "reviewer": {"signed_off_by": None, "signed_off_on": None},
        "steps": [_step_note("S1", "BEGINNING", serve_methods=["personal service"]),
                  _step_note("S2", "MIDDLE", file_what="The made-up reply form."),
                  _step_note("S3", "END", costs_and_penalties=[cost], if_unfair=[{"text": "You may ask the registry about a review.", "next_map_id": None}])],
    }
    built.update(changes)
    return built


def _done(step_id: str, day: str, doc: str | None = None, quote: str | None = None) -> dict:
    """A DONE event. Inputs: a step, a date and optional proof. Outputs: a dict. Errors: none."""
    return {"kind": "DONE", "step_id": step_id, "done_on": day, "proof_doc_id": doc, "proof_quote": quote}


def _undone(step_id: str) -> dict:
    """An UNDONE event. Inputs: a step id. Outputs: a dict. Errors: none."""
    return {"kind": "UNDONE", "step_id": step_id, "done_on": None, "proof_doc_id": None, "proof_quote": None}


class UclrcdeBatchUI4Tests(unittest.TestCase):
    """Tests for instructions UI-4-01 to UI-4-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: ROUTE = SHOWN -> signpost")

    def setUp(self) -> None:
        """Make a temporary database with the made-up matter, map and documents. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ui4_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-FEES", "Made-up fees", FEES_TEXT, "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-CLAIM", "Made-up claim", CLAIM_TEXT, "MADE_UP")
        procedure.record_procedure_map(self.db, _map_json())

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _notes(self, **changes) -> dict:
        """Record the made-up notes. Inputs: changes. Outputs: the result. Errors: none."""
        return route.record_route_notes(self.db, json.dumps(_notes(**changes)))

    def _court_rows(self) -> None:
        """Record CD-1's carried court days. Inputs: none. Outputs: none. Errors: none."""
        court_days.record_court_days(self.db, "BC", copy.deepcopy(list(court_days.BC_COURT_DAY_ROWS)), dict(court_days.BC_COURT_DAY_CHECK))

    def _s1_done(self) -> dict:
        """Mark S1 done on 2026-12-17 with proof. Inputs: none. Outputs: the result. Errors: none."""
        return route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17", "SYNTH-CLAIM", CLAIM_TEXT), AT)

    def test_ui4_01_records_sourced_notes(self) -> None:
        """Sourced notes are recorded once. Inputs: none. Outputs: none. Errors: none."""
        first = self._notes()
        self.assertEqual((first["status"], first["review"], first["map_version"]), ("RECORDED", "NOT CHECKED", 1))
        self.assertEqual(first["review_line"], "Not checked by a lawyer: these route notes have no lawyer sign-off.")
        again = self._notes()
        self.assertEqual(again["status"], "ALREADY_RECORDED")
        signed = self._notes(version=2, reviewer={"signed_off_by": "AB", "signed_off_on": "2026-11-20"})
        self.assertEqual((signed["review"], signed["version"]), ("SIGNED", 2))
        self.assertEqual(signed["review_line"], "Signed off by lawyer AB on 2026-11-20.")

    def test_ui4_01_refuses_unsourced_or_advising_notes(self) -> None:
        """Bad notes are refused with their codes. Inputs: none. Outputs: none. Errors: none."""
        cost = {"text": "Late appeals can carry costs.", "doc_id": "SYNTH-FEES", "quote": "costs of 500 dollars"}
        with self.assertRaisesRegex(ValueError, "^RT_UNSOURCED"):
            self._notes(steps=[_step_note("S3", "END", costs_and_penalties=[cost])])
        with self.assertRaisesRegex(ValueError, "^RT_NOT_CLERK"):
            self._notes(steps=[_step_note("S1", "BEGINNING", explain=["You will win if you file early."])])
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_STEP"):
            self._notes(steps=[_step_note("S9", "END")])
        self._notes()
        with self.assertRaisesRegex(ValueError, "^RT_VERSION_GAP"):
            self._notes(version=3)
        with self.assertRaisesRegex(ValueError, "^RT_VERSION_TAKEN"):
            self._notes(steps=[_step_note("S1", "BEGINNING")])
        with self.assertRaisesRegex(ValueError, "^RT_BAD_NOTES"):
            self._notes(steps=[_step_note("S1", "SOMEWHERE")])
        with self.assertRaisesRegex(ValueError, "^RT_BAD_NOTES"):
            route.record_route_notes(self.db, "not json")
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            self._notes(notes_id="NOTES-SYNTH-2", map_id="MAP-SYNTH-NONE")
        with self.assertRaisesRegex(ValueError, "^RT_BAD_NOTES"):
            self._notes(notes_id="NOTES-SYNTH-3", reviewer={"signed_off_by": "AB", "signed_off_on": None})

    def test_ui4_02_shows_where_you_are_and_verifies(self) -> None:
        """The view shows state, flowchart, costs and Verify. Inputs: none. Outputs: none. Errors: none."""
        self._notes()
        self._s1_done()
        view = route.build_route_view(self.db, MATTER, MAP_ID)
        states = {step["step_id"]: step["state"] for step in view["steps"]}
        self.assertEqual(states, {"S1": "DONE", "S2": "NEXT", "S3": "LATER"})
        self.assertEqual(view["where_you_are"]["step_id"], "S2")
        flow = view["flowchart"]
        self.assertEqual(len(flow["boxes"]), 3)
        self.assertEqual(flow["arrows"], [{"from": "S1", "to": "S2"}, {"from": "S2", "to": "S3"}])
        self.assertEqual([(b["y"], b["w"], b["h"], b["x"]) for b in flow["boxes"]], [(16, 300, 48, 30), (96, 300, 48, 30), (176, 300, 48, 30)])
        self.assertEqual((flow["width"], flow["height"]), (360, 240))
        self.assertEqual(flow["boxes"][0]["label"], "Start of claim (DONE)")
        cost = next(step for step in view["steps"] if step["step_id"] == "S3")["costs_and_penalties"][0]
        self.assertEqual((cost["document_title"], cost["quote"]), ("Made-up fees", FEES_SENTENCE))
        first = next(step for step in view["steps"] if step["step_id"] == "S1")
        self.assertEqual(first["costs_and_penalties"], [{"line": route.NO_COST_LINE}])
        self.assertEqual(first["explain"][0], "Short explanation.")
        self.assertEqual(view["verify"]["lines"], ["S1: PROVEN"])
        self.assertFalse(view["verify"]["all_steps_checked"])
        self.assertIs(view["ai_used"], False)
        self.assertIn("no lawyer sign-off", view["notes_review_line"])
        route.record_done_step(self.db, MATTER, MAP_ID, _undone("S1"), AT)
        after = route.build_route_view(self.db, MATTER, MAP_ID)
        self.assertEqual({s["step_id"]: s["state"] for s in after["steps"]}["S1"], "NEXT")
        route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17"), AT)
        unproven = route.build_route_view(self.db, MATTER, MAP_ID)
        self.assertEqual({s["step_id"]: s["state"] for s in unproven["steps"]}["S1"], "UNPROVEN")
        self.assertTrue(unproven["verify"]["lines"][0].startswith("S1: NOT PROVEN"))

    def test_ui4_02_refuses_bad_events(self) -> None:
        """Bad events are refused and nothing is stored. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^RT_BAD_EVENT"):
            route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-02-30"), AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_EVENT"):
            route.record_done_step(self.db, MATTER, MAP_ID, _undone("S2"), AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_EVENT"):
            route.record_done_step(self.db, MATTER, MAP_ID, _done("S9", "2026-12-17"), AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_EVENT"):
            route.record_done_step(self.db, MATTER, MAP_ID, {"kind": "DONE", "step_id": "S1"}, AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_TIME"):
            route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17"), "2026-12-17")
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MATTER"):
            route.record_done_step(self.db, "MATTER-SYNTH-NONE", MAP_ID, _done("S1", "2026-12-17"), AT)
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            route.build_route_view(self.db, MATTER, "MAP-SYNTH-NONE")
        route.record_done_step(self.db, MATTER, MAP_ID, _done("S2", "2026-12-20"), AT)
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-19"), AT)
        done_after = route.build_route_view(self.db, MATTER, MAP_ID)["steps"]
        self.assertEqual({s["step_id"]: s["state"] for s in done_after}["S1"], "MISSING")

    def test_ui4_03_guides_the_next_filing(self) -> None:
        """The filing guide gives what, when, where and how, and its checklist works. Inputs: none. Outputs: none. Errors: none."""
        self._notes()
        self._court_rows()
        self._s1_done()
        guide = route.build_filing_guide(self.db, MATTER, MAP_ID)
        self.assertEqual((guide["status"], guide["step_id"]), ("OK", "S2"))
        self.assertEqual(guide["when"]["status"], "COUNTED")
        self.assertIn("2026-12-29", guide["when"]["line"])
        self.assertEqual(len(guide["when"]["uncertain_lines"]), 1)
        self.assertTrue(guide["when"]["uncertain_lines"][0].startswith("2026-12-28 was counted as a court day but may be closed"))
        self.assertEqual(guide["what"], "The made-up reply form.")
        self.assertEqual(guide["next_after"], {"step_id": "S3", "name": "Hearing"})
        self.assertEqual(guide["needs"], [NEED])
        self.assertEqual(guide["explore"], ["Short explanation.", "A longer explanation."])
        self.assertEqual(guide["checklist"]["items"], [{"item_id": "N1", "text": NEED, "done": False}])
        base = route._filing_base_items(self.db, MATTER, MAP_ID, "S2")
        state = ui.record_checklist_event(self.db, MATTER, "filing-S2", {"kind": "TICK", "item_id": "N1", "text": ""}, AT, base)
        self.assertEqual(state["done_count"], 1)
        again = route.build_filing_guide(self.db, MATTER, MAP_ID, "S2")
        self.assertIn("[x] " + NEED, again["checklist"]["print_text"])
        first = route.build_filing_guide(self.db, MATTER, MAP_ID, "S1")
        self.assertEqual(first["checklist"]["items"][-1]["item_id"], "SV")
        later = route.build_filing_guide(self.db, MATTER, MAP_ID, "S3")
        self.assertEqual((later["needs"], later["checklist"]["items"], later["when"]["status"]), ([], [], "NO_DEADLINE"))
        for step in ("S2", "S3"):
            route.record_done_step(self.db, MATTER, MAP_ID, _done(step, "2026-12-18"), AT)
        self.assertEqual(route.build_filing_guide(self.db, MATTER, MAP_ID), {"status": "ALL_DONE"})

    def test_ui4_03_never_shows_an_unchecked_date(self) -> None:
        """Without court-day rows no date is shown. Inputs: none. Outputs: none. Errors: none."""
        self._notes()
        self._s1_done()
        guide = route.build_filing_guide(self.db, MATTER, MAP_ID)
        self.assertEqual(guide["when"]["status"], "NOT_CHECKED")
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}", json.dumps(guide)))
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_STEP"):
            route.build_filing_guide(self.db, MATTER, MAP_ID, "S9")
        bare = route.build_filing_guide(self.db, MATTER, MAP_ID, "S1")
        self.assertEqual(bare["what"], "A made-up form.")

    def test_ui4_04_records_proof_once(self) -> None:
        """A proof is recorded once and listed. Inputs: none. Outputs: none. Errors: none."""
        self._notes()
        proof = {"step_id": "S1", "document_doc_id": "SYNTH-CLAIM", "method": "personal service", "served_on": "2026-12-18",
                 "served_by": "JD", "recipient_role": "respondent"}
        first = route.record_service_proof(self.db, MATTER, MAP_ID, proof, AT)
        self.assertEqual(first["status"], "RECORDED")
        self.assertIn("personal service", first["line"])
        self.assertIn("2026-12-18", first["line"])
        self.assertTrue(first["line"].startswith("You entered: Made-up claim was served by personal service on 2026-12-18 to the respondent, by JD."))
        self.assertTrue(first["line"].endswith("To count what follows, mark the step done in the court route."))
        again = route.record_service_proof(self.db, MATTER, MAP_ID, dict(proof), AT)
        self.assertEqual((again["status"], again["proof_id"]), ("ALREADY_RECORDED", first["proof_id"]))
        listed = route.list_service_proofs(self.db, MATTER)
        self.assertEqual(len(listed["proofs"]), 1)
        self.assertEqual(listed["proofs"][0]["proof"]["served_on"], "2026-12-18")

    def test_ui4_04_refuses_unlisted_method_or_unlocked_document(self) -> None:
        """Bad proofs are refused. Inputs: none. Outputs: none. Errors: none."""
        self._notes()
        good = {"step_id": "S1", "document_doc_id": "SYNTH-CLAIM", "method": "personal service", "served_on": "2026-12-18",
                "served_by": "JD", "recipient_role": "respondent"}
        with self.assertRaisesRegex(ValueError, "^RT_BAD_METHOD"):
            route.record_service_proof(self.db, MATTER, MAP_ID, dict(good, method="email"), AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_METHOD.*no service method"):
            route.record_service_proof(self.db, MATTER, MAP_ID, dict(good, step_id="S2"), AT)
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_DOC"):
            route.record_service_proof(self.db, MATTER, MAP_ID, dict(good, document_doc_id="NOT-LOCKED"), AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_PROOF"):
            route.record_service_proof(self.db, MATTER, MAP_ID, dict(good, served_on="18/12/2026"), AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_PROOF"):
            route.record_service_proof(self.db, MATTER, MAP_ID, {"step_id": "S1"}, AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_TIME"):
            route.record_service_proof(self.db, MATTER, MAP_ID, good, "now")
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_MATTER"):
            route.record_service_proof(self.db, "MATTER-SYNTH-NONE", MAP_ID, good, AT)
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_MATTER"):
            route.list_service_proofs(self.db, "MATTER-SYNTH-NONE")
        self.assertEqual(route.list_service_proofs(self.db, MATTER)["proofs"], [])

    def test_ui4_05_flags_urgent_signs_and_serves_the_screen(self) -> None:
        """Urgent signs and close deadlines are flagged and the screen plugs in. Inputs: none. Outputs: none. Errors: none."""
        self._court_rows()
        quiet = dict.fromkeys(route.URGENT_QUESTIONS, "NO")
        none = route.check_urgent_help(self.db, MATTER, MAP_ID, quiet, "2026-11-20", {})
        self.assertEqual((none["level"], none["flags"], none["line"]), ("NONE", [], route.URGENT_NONE_LINE))
        contempt = route.check_urgent_help(self.db, MATTER, MAP_ID, dict(quiet, contempt="YES"), "2026-11-20", {})
        self.assertEqual(contempt["level"], "URGENT")
        self.assertEqual([f["code"] for f in contempt["flags"]], ["contempt"])
        self.assertIn(route.URGENT_QUESTIONS["contempt"], contempt["flags"][0]["line"])
        self.assertEqual(contempt["line"], route.URGENT_YES_LINE)
        unsure = route.check_urgent_help(self.db, MATTER, MAP_ID, dict(quiet, strike="NOT_SURE"), "2026-11-20", {})
        self.assertEqual([f["code"] for f in unsure["flags"]], ["strike"])
        self._s1_done()
        near = route.check_urgent_help(self.db, MATTER, MAP_ID, quiet, "2026-12-22", {})
        self.assertEqual(near["level"], "URGENT")
        s2 = next(f for f in near["flags"] if "S2" in f["line"])
        self.assertEqual(s2["code"], "DEADLINE_NEAR")
        self.assertIn("3 court days", s2["line"])
        self.assertIn("2026-12-29", s2["line"])
        early = route.check_urgent_help(self.db, MATTER, MAP_ID, quiet, "2026-12-18", {"warn_court_days": 2})
        self.assertEqual(early["level"], "NONE")
        past = route.check_urgent_help(self.db, MATTER, MAP_ID, quiet, "2027-02-01", {})
        self.assertIn("DEADLINE_PASSED", [f["code"] for f in past["flags"]])
        handlers = ui.build_screen_handlers()
        self.assertIn("route", handlers)
        checked = ui.check_legal_ui_files(str(UI_FOLDER))
        self.assertEqual(checked["status"], "PASS", checked["problems"])
        self.assertIn("screen_route.js", checked["files_checked"])
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        request = {"method": "GET", "path": "/api/legal/screens", "headers": {"Host": "127.0.0.1:8530"}, "body": None, "client_ip": "127.0.0.1"}
        screens = json.loads(ui.handle_legal_request(config, request, handlers)["body"])["screens"]
        self.assertTrue(next(s for s in screens if s["screen_id"] == "route")["built"])
        view = ui.handle_legal_request(config, dict(request, path=f"/api/legal/route/view?case_id={MATTER}&map_id={MAP_ID}"), handlers)
        self.assertEqual(view["http_status"], 200)
        self.assertEqual(json.loads(view["body"])["where_you_are"]["step_id"], "S2")

    def test_ui4_05_refuses_bad_answers_and_paths(self) -> None:
        """Bad answers, settings, dates and paths are refused. Inputs: none. Outputs: none. Errors: none."""
        quiet = dict.fromkeys(route.URGENT_QUESTIONS, "NO")
        with self.assertRaisesRegex(ValueError, "^RT_BAD_ANSWERS"):
            route.check_urgent_help(self.db, MATTER, MAP_ID, dict(quiet, liberty="MAYBE"), "2026-11-20", {})
        with self.assertRaisesRegex(ValueError, "^RT_BAD_ANSWERS"):
            route.check_urgent_help(self.db, MATTER, MAP_ID, {k: v for k, v in quiet.items() if k != "strike"}, "2026-11-20", {})
        with self.assertRaisesRegex(ValueError, "^RT_BAD_SETTINGS"):
            route.check_urgent_help(self.db, MATTER, MAP_ID, quiet, "2026-11-20", {"warn_court_days": 0})
        with self.assertRaisesRegex(ValueError, "^RT_BAD_SETTINGS"):
            route.check_urgent_help(self.db, MATTER, MAP_ID, quiet, "2026-11-20", {"warn_court_days": True})
        with self.assertRaisesRegex(ValueError, "^RT_BAD_DATE"):
            route.check_urgent_help(self.db, MATTER, MAP_ID, quiet, "20/11/2026", {})
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MATTER"):
            route.check_urgent_help(self.db, "MATTER-SYNTH-NONE", MAP_ID, quiet, "2026-11-20", {})
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        nothing = route.handle_screen_request(config, {"method": "GET", "path": "/nothing", "query": {}, "body": None})
        self.assertEqual(nothing["http_status"], 404)
        wrong = route.handle_screen_request(config, {"method": "POST", "path": "/view", "query": {}, "body": {}})
        self.assertEqual(wrong["http_status"], 405)
        missing = route.handle_screen_request(config, {"method": "GET", "path": "/view", "query": {"case_id": MATTER}, "body": None})
        self.assertEqual(missing["http_status"], 400)
        extra = route.handle_screen_request(config, {"method": "POST", "path": "/notes", "query": {}, "body": {"notes_json": "{}", "x": 1}})
        self.assertEqual(extra["http_status"], 400)
        refused = route.handle_screen_request(config, {"method": "POST", "path": "/urgent", "query": {}, "body": {
            "case_id": MATTER, "map_id": MAP_ID, "answers": dict(quiet, strike="MAYBE"), "today": "2026-11-20", "settings": {}}})
        self.assertEqual(refused["http_status"], 400)
        self.assertIn("RT_BAD_ANSWERS", json.loads(refused["body"])["reason"])
        done = route.handle_screen_request(config, {"method": "POST", "path": "/done", "query": {}, "body": {
            "case_id": MATTER, "map_id": MAP_ID, "event": _done("S1", "2026-12-17"), "at": AT}})
        self.assertEqual(done["http_status"], 200)


class UclrcdeBatchB25UrgentTests(unittest.TestCase):
    """B25 job 1: the urgent-help check answers on a fresh install, before any court route exists."""

    QUIET = {"liberty": "NO", "children": "NO", "contempt": "NO", "strike": "NO"}

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: B25 urgent -> always answered")

    def setUp(self) -> None:
        """Make a fresh database with one made-up matter and no map. Inputs: none. Outputs: none. Errors: none."""
        temp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_")
        self.addCleanup(temp.cleanup)
        self.db = str(Path(temp.name) / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")

    def _screen(self, map_id: str, **answers) -> tuple:
        """Send the check through the screen. Inputs: a map id and changed answers. Outputs: status and body. Errors: none."""
        reply = route.handle_screen_request({"db_path": self.db}, {"method": "POST", "path": "/urgent", "query": {}, "body": {
            "case_id": MATTER, "map_id": map_id, "answers": {**self.QUIET, **answers}, "today": "2026-12-25", "settings": {}}})
        return reply["http_status"], json.loads(reply["body"])

    def test_b25_2a_every_urgent_sign_is_answered_without_a_route(self) -> None:
        """YES and NOT_SURE are both flagged. Inputs: none. Outputs: none. Errors: none."""
        for map_id in ("", "MAP-SYNTH-NONE"):
            for key in self.QUIET:
                for value in ("YES", "NOT_SURE"):
                    status, body = self._screen(map_id, **{key: value})
                    self.assertEqual((status, body["level"], body["deadlines_checked"]), (200, "URGENT", False))
                    self.assertTrue(body["line"].startswith(route.URGENT_YES_LINE))
                    self.assertIn("NOT CHECKED", body["line"])

    def test_b25_2b_no_sign_still_says_deadlines_were_not_checked(self) -> None:
        """Four times NO never sounds like an all-clear. Inputs: none. Outputs: none. Errors: none."""
        status, body = self._screen("")
        self.assertEqual((status, body["level"], body["flags"]), (200, "NONE", []))
        self.assertIn("NOT CHECKED", body["line"])

    def test_b25_2c_bad_input_is_still_refused(self) -> None:
        """A bad answer and an unknown matter are refused. Inputs: none. Outputs: none. Errors: none."""
        self.assertEqual(self._screen("", liberty="MAYBE")[0], 400)
        with self.assertRaisesRegex(ValueError, "RT_UNKNOWN_MATTER"):
            route.check_urgent_help(self.db, "MATTER-SYNTH-NONE", "", self.QUIET, "2026-12-25", {})

    def test_b25_2d_with_a_route_deadlines_are_still_checked(self) -> None:
        """The earlier check runs unchanged when a map exists. Inputs: none. Outputs: none. Errors: none."""
        procedure.record_procedure_map(self.db, _map_json())
        status, body = self._screen(MAP_ID, contempt="YES")
        self.assertEqual((status, body["level"], body["deadlines_checked"]), (200, "URGENT", True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
