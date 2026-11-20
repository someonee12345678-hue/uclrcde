"""Synthetic offline tests for the court route screen (Batch UI-4).

Made-up matters only, in temporary folders. No network. Run from code/ with
python3 test_uclrcde_ui_route.py.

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

MATTER = "MATTER-SYNTH-0001"
MAP_ID = "MAP-SYNTH-ROUTE"
CLAIM_DOC = "SYNTH-CLAIM"
FEES_DOC = "SYNTH-FEES"
CLAIM_TEXT = "Jane Roe makes a made-up claim against John Doe about a made-up loan."
FEES_TEXT = "A party who appeals late may be ordered to pay costs of 100 dollars."
FEES_QUOTE = "A party who appeals late may be ordered to pay costs of 100 dollars."
AT = "2026-12-17T09:00:00-08:00"
UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
PORT = 8530


def _map_json() -> str:
    """A made-up BC map with three steps. Inputs: none. Outputs: JSON text. Errors: none."""
    return json.dumps({
        "map_id": MAP_ID, "version": 1, "matter_type": "SYNTH-ROUTE", "jurisdiction": "BC",
        "title": "Made-up court route", "written_by": "JD", "written_on": "2026-01-05",
        "reviewer": {"role": "lawyer", "signed_off_by": None, "signed_off_on": None},
        "steps": [
            {"step_id": "S1", "name": "Start of claim", "needs": [], "proof": "DOCUMENT"},
            {"step_id": "S2", "name": "Reply filed", "needs": ["step:S1", "Two copies of the reply are made"], "proof": "NONE",
             "deadline": {"counted_from": "S1", "court_days": 7, "rule_ref": "Made-up Rule 1"}},
            {"step_id": "S3", "name": "Hearing", "needs": ["step:S2"], "proof": "NONE"},
        ],
        "decision_tables": [],
    })


def _notes(**changes) -> dict:
    """Made-up route notes for the three steps. Inputs: field changes. Outputs: a dict. Errors: none."""
    built = {
        "notes_id": "NOTES-SYNTH-1", "version": 1, "map_id": MAP_ID, "written_by": "JD", "written_on": "2026-12-01",
        "reviewer": {"signed_off_by": None, "signed_off_on": None},
        "steps": [
            {"step_id": "S1", "phase": "BEGINNING", "explain": ["The claim starts the court action.", "A claim is filed at the registry."],
             "file_what": "The made-up claim form", "file_where": "The made-up registry", "file_how": "In person",
             "serve_methods": ["personal service"], "costs_and_penalties": [], "if_unfair": []},
            {"step_id": "S2", "phase": "MIDDLE", "explain": ["The reply answers the claim."],
             "file_what": "The made-up reply form", "file_where": "The made-up registry", "file_how": "Online or in person",
             "serve_methods": [], "costs_and_penalties": [], "if_unfair": []},
            {"step_id": "S3", "phase": "END", "explain": ["The hearing is where the court listens."],
             "file_what": None, "file_where": None, "file_how": None, "serve_methods": [],
             "costs_and_penalties": [{"text": "Costs of 100 dollars may be ordered after a late appeal.", "doc_id": FEES_DOC, "quote": FEES_QUOTE}],
             "if_unfair": [{"text": "A person who thinks a step was unfair can ask a lawyer about an appeal.", "next_map_id": None}]},
        ],
    }
    built.update(changes)
    return built


def _done(step_id: str, done_on: str, doc_id=None, quote=None) -> dict:
    """A DONE event. Inputs: its fields. Outputs: a dict. Errors: none."""
    return {"kind": "DONE", "step_id": step_id, "done_on": done_on, "proof_doc_id": doc_id, "proof_quote": quote}


def _request(method: str = "GET", path: str = "/", body: object = None) -> dict:
    """A made-up request that passes the safety checks. Inputs: parts. Outputs: a dict. Errors: none."""
    headers = {"Host": f"127.0.0.1:{PORT}"}
    if method == "POST":
        headers["Content-Type"] = "application/json"
        headers["Origin"] = f"http://127.0.0.1:{PORT}"
    if isinstance(body, dict):
        body = json.dumps(body).encode("utf-8")
    return {"method": method, "path": path, "headers": headers, "body": body, "client_ip": "127.0.0.1"}


class UclrcdeBatchUI4Tests(unittest.TestCase):
    """Tests for instructions UI-4-01 to UI-4-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print(route.CANARY_LINE)

    def setUp(self) -> None:
        """Make a temporary database with a made-up matter, map and two locked documents. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ui4_")
        self.addCleanup(self.temp.cleanup)
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, CLAIM_DOC, "Made-up claim", CLAIM_TEXT, "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, FEES_DOC, "Made-up fee notice", FEES_TEXT, "MADE_UP")
        procedure.record_procedure_map(self.db, _map_json())

    def _notes_text(self, **changes) -> str:
        """Made-up notes as JSON text. Inputs: field changes. Outputs: text. Errors: none."""
        return json.dumps(_notes(**changes))

    def _record_notes(self) -> dict:
        """Record the made-up notes. Inputs: none. Outputs: the result. Errors: none."""
        return route.record_route_notes(self.db, self._notes_text())

    def _record_court_days(self) -> None:
        """Record the carried court-day rows. Inputs: none. Outputs: none. Errors: none."""
        court_days.record_court_days(self.db, "BC", copy.deepcopy(list(court_days.BC_COURT_DAY_ROWS)), dict(court_days.BC_COURT_DAY_CHECK))

    def _mark_s1_done(self) -> dict:
        """Mark S1 done on 2026-12-17 with a quote from the claim. Inputs: none. Outputs: the result. Errors: none."""
        return route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17", CLAIM_DOC, "made-up claim against John Doe"), AT)

    def test_ui4_01_records_sourced_notes(self) -> None:
        """Notes with a sourced cost are recorded once. Inputs: none. Outputs: none. Errors: none."""
        first = self._record_notes()
        self.assertEqual(first["status"], "RECORDED")
        self.assertEqual((first["version"], first["map_version"], first["review"]), (1, 1, "NOT CHECKED"))
        self.assertEqual(first["review_line"], "Not checked by a lawyer: these route notes have no lawyer sign-off.")
        self.assertEqual(self._record_notes()["status"], "ALREADY_RECORDED")
        signed = self._notes_text(version=2, reviewer={"signed_off_by": "LR", "signed_off_on": "2026-12-02"})
        second = route.record_route_notes(self.db, signed)
        self.assertEqual((second["review"], second["review_line"]), ("SIGNED", "Signed off by lawyer LR on 2026-12-02."))

    def test_ui4_01_refuses_unsourced_or_advising_notes(self) -> None:
        """Unsourced costs, advice, unknown steps and version gaps are refused. Inputs: none. Outputs: none. Errors: none."""
        unsourced = _notes()
        unsourced["steps"][2]["costs_and_penalties"][0]["quote"] = "costs of 500 dollars"
        advising = _notes()
        advising["steps"][0]["explain"] = ["You will win if you file early."]
        unknown = _notes()
        unknown["steps"][1]["step_id"] = "S9"
        for notes, code in ((unsourced, "RT_UNSOURCED"), (advising, "RT_NOT_CLERK"), (unknown, "RT_UNKNOWN_STEP"),
                            (_notes(version=3), "RT_VERSION_GAP"), (_notes(extra=1), "RT_BAD_NOTES")):
            with self.assertRaisesRegex(ValueError, "^" + code):
                route.record_route_notes(self.db, json.dumps(notes))
        with self.assertRaisesRegex(ValueError, "^RT_BAD_NOTES"):
            route.record_route_notes(self.db, "not json")
        self._record_notes()
        with self.assertRaisesRegex(ValueError, "^RT_VERSION_TAKEN"):
            route.record_route_notes(self.db, self._notes_text(written_by="XY"))
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            route.record_route_notes(self.db, self._notes_text(map_id="NO-SUCH-MAP"))

    def test_ui4_02_shows_where_you_are_and_verifies(self) -> None:
        """The view shows state, flowchart, costs with sources and the Verify list. Inputs: none. Outputs: none. Errors: none."""
        self._record_notes()
        self._mark_s1_done()
        view = route.build_route_view(self.db, MATTER, MAP_ID)
        self.assertEqual({step["step_id"]: step["state"] for step in view["steps"]}, {"S1": "DONE", "S2": "NEXT", "S3": "LATER"})
        self.assertEqual(view["where_you_are"]["step_id"], "S2")
        chart = view["flowchart"]
        self.assertEqual([(box["step_id"], box["y"]) for box in chart["boxes"]], [("S1", 16), ("S2", 96), ("S3", 176)])
        self.assertEqual((chart["width"], chart["height"]), (360, 240))
        self.assertEqual(chart["arrows"], [{"from": "S1", "to": "S2"}, {"from": "S2", "to": "S3"}])
        self.assertTrue(chart["boxes"][0]["label"].endswith("DONE"))
        cost = view["steps"][2]["costs_and_penalties"][0]
        self.assertEqual((cost["document_title"], cost["quote"]), ("Made-up fee notice", FEES_QUOTE))
        self.assertEqual(view["steps"][0]["costs_and_penalties"][0]["text"], route.NO_COST_LINE)
        self.assertEqual(view["verify"]["lines"][0]["status"], "PROVEN")
        self.assertFalse(view["verify"]["all_steps_checked"])
        self.assertFalse(view["ai_used"])
        undone = {"kind": "UNDONE", "step_id": "S1", "done_on": None, "proof_doc_id": None, "proof_quote": None}
        route.record_done_step(self.db, MATTER, MAP_ID, undone, AT)
        again = route.build_route_view(self.db, MATTER, MAP_ID)
        self.assertEqual(again["steps"][0]["state"], "NEXT")
        self.assertEqual(again["verify"]["lines"], [])

    def test_ui4_02_refuses_bad_events(self) -> None:
        """Bad dates, undoing a step never done, unknown steps and unknown matters are refused. Inputs: none. Outputs: none. Errors: none."""
        for event in (_done("S1", "2026-02-30"), {"kind": "UNDONE", "step_id": "S2", "done_on": None, "proof_doc_id": None, "proof_quote": None},
                      _done("S9", "2026-12-17"), {"kind": "DONE"}):
            with self.assertRaisesRegex(ValueError, "^RT_BAD_EVENT"):
                route.record_done_step(self.db, MATTER, MAP_ID, event, AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_TIME"):
            route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17"), "2026-12-17")
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MATTER"):
            route.record_done_step(self.db, "NO-SUCH-MATTER", MAP_ID, _done("S1", "2026-12-17"), AT)
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MATTER"):
            route.build_route_view(self.db, "NO-SUCH-MATTER", MAP_ID)
        route.record_done_step(self.db, MATTER, MAP_ID, _done("S2", "2026-12-20"), AT)
        with self.assertRaisesRegex(ValueError, "^PE_BAD_STEPS"):
            route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-10"), AT)
        self.assertEqual([item["step_id"] for item in route.record_done_step(self.db, MATTER, MAP_ID, _done("S2", "2026-12-21"), AT)["done_steps"]], ["S2"])

    def test_ui4_03_guides_the_next_filing(self) -> None:
        """The guide for the next step counts from the checked table and keeps a checklist. Inputs: none. Outputs: none. Errors: none."""
        self._record_notes()
        self._record_court_days()
        self._mark_s1_done()
        guide = route.build_filing_guide(self.db, MATTER, MAP_ID)
        self.assertEqual((guide["status"], guide["step_id"], guide["what"]), ("OK", "S2", "The made-up reply form"))
        self.assertEqual(guide["when"]["status"], "COUNTED")
        self.assertIn("2026-12-29", guide["when"]["line"])
        self.assertIn("2026-12-28", guide["when"]["uncertain_lines"][0])
        self.assertEqual(guide["next_after"]["step_id"], "S3")
        self.assertEqual(guide["needs"], ["Two copies of the reply are made"])
        base = (("N1", "Two copies of the reply are made"),)
        ticked = ui.record_checklist_event(self.db, MATTER, "filing-S2", {"kind": "TICK", "item_id": "N1", "text": ""}, AT, base)
        self.assertEqual(ticked["done_count"], 1)
        self.assertIn("[x] Two copies of the reply are made", ticked["print_text"])
        self.assertEqual(route.build_filing_guide(self.db, MATTER, MAP_ID, "S2")["checklist"]["done_count"], 1)
        later = route.build_filing_guide(self.db, MATTER, MAP_ID, "S3")
        self.assertEqual((later["needs"], later["what"], later["when"]["status"]), ([], route.NOT_IN_NOTES_LINE, "NO_DEADLINE"))
        first = route.build_filing_guide(self.db, MATTER, MAP_ID, "S1")
        self.assertEqual([item["item_id"] for item in first["checklist"]["items"]], ["SV"])

    def test_ui4_03_never_shows_an_unchecked_date(self) -> None:
        """Without court-day rows no date is shown and an unknown step is refused. Inputs: none. Outputs: none. Errors: none."""
        self._record_notes()
        self._mark_s1_done()
        guide = route.build_filing_guide(self.db, MATTER, MAP_ID)
        self.assertEqual(guide["when"]["status"], "NOT_CHECKED")
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}", json.dumps(guide)))
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_STEP"):
            route.build_filing_guide(self.db, MATTER, MAP_ID, "S9")
        for step_id in ("S1", "S2", "S3"):
            if step_id != "S1":
                route.record_done_step(self.db, MATTER, MAP_ID, _done(step_id, "2026-12-18"), AT)
        self.assertEqual(route.build_filing_guide(self.db, MATTER, MAP_ID), {"status": "ALL_DONE"})

    def test_ui4_04_records_proof_once(self) -> None:
        """A proof of service is kept as entered and a repeat gives the same id. Inputs: none. Outputs: none. Errors: none."""
        self._record_notes()
        proof = {"step_id": "S1", "document_doc_id": CLAIM_DOC, "method": "personal service", "served_on": "2026-12-18",
                 "served_by": "JD", "recipient_role": "respondent"}
        first = route.record_service_proof(self.db, MATTER, MAP_ID, proof, AT)
        self.assertEqual(first["status"], "RECORDED")
        self.assertIn("personal service", first["line"])
        self.assertIn("2026-12-18", first["line"])
        self.assertIn("Made-up claim was served by personal service on 2026-12-18 to the respondent, by JD.", first["line"])
        self.assertIn("mark the step done in the court route", first["line"])
        again = route.record_service_proof(self.db, MATTER, MAP_ID, dict(proof), AT)
        self.assertEqual((again["status"], again["proof_id"]), ("ALREADY_RECORDED", first["proof_id"]))
        listing = route.list_service_proofs(self.db, MATTER)
        self.assertEqual((listing["count"], listing["proofs"][0]["proof"]["served_on"]), (1, "2026-12-18"))

    def test_ui4_04_refuses_unlisted_method_or_unlocked_document(self) -> None:
        """An unlisted method, an unlocked document and a bad date are refused. Inputs: none. Outputs: none. Errors: none."""
        self._record_notes()
        proof = {"step_id": "S1", "document_doc_id": CLAIM_DOC, "method": "personal service", "served_on": "2026-12-18",
                 "served_by": "JD", "recipient_role": "respondent"}
        for changes, code in (({"method": "email"}, "RT_BAD_METHOD"), ({"document_doc_id": "NOT-LOCKED"}, "RT_UNKNOWN_DOC"),
                              ({"served_on": "18/12/2026"}, "RT_BAD_PROOF"), ({"step_id": "S2"}, "RT_BAD_METHOD"),
                              ({"extra": 1}, "RT_BAD_PROOF")):
            with self.assertRaisesRegex(ValueError, "^" + code):
                route.record_service_proof(self.db, MATTER, MAP_ID, dict(proof, **changes), AT)
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_MATTER"):
            route.record_service_proof(self.db, "NO-SUCH-MATTER", MAP_ID, proof, AT)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_TIME"):
            route.record_service_proof(self.db, MATTER, MAP_ID, proof, "yesterday")
        with self.assertRaisesRegex(ValueError, "^RT_UNKNOWN_MATTER"):
            route.list_service_proofs(self.db, "NO-SUCH-MATTER")

    def test_ui4_05_flags_urgent_signs_and_serves_the_screen(self) -> None:
        """Urgent answers and close deadlines are flagged and the route screen answers requests. Inputs: none. Outputs: none. Errors: none."""
        self._record_notes()
        self._record_court_days()
        calm = {key: "NO" for key in route.URGENT_QUESTIONS}
        quiet = route.check_urgent_help(self.db, MATTER, MAP_ID, calm, "2026-11-20", {})
        self.assertEqual((quiet["level"], quiet["flags"], quiet["line"]), ("NONE", [], route.NOT_URGENT_LINE))
        contempt = route.check_urgent_help(self.db, MATTER, MAP_ID, dict(calm, contempt="YES"), "2026-11-20", {})
        self.assertEqual(contempt["level"], "URGENT")
        self.assertEqual([flag["code"] for flag in contempt["flags"]], ["contempt"])
        self.assertIn(route.URGENT_QUESTIONS["contempt"], contempt["flags"][0]["line"])
        unsure = route.check_urgent_help(self.db, MATTER, MAP_ID, dict(calm, liberty="NOT_SURE"), "2026-11-20", {})
        self.assertEqual(unsure["level"], "URGENT")
        self._mark_s1_done()
        close = route.check_urgent_help(self.db, MATTER, MAP_ID, calm, "2026-12-22", {})
        self.assertEqual(close["level"], "URGENT")
        self.assertEqual(close["flags"][0]["code"], "deadline:S2")
        self.assertIn("2026-12-29", close["flags"][0]["line"])
        self.assertIn("3 court days", close["flags"][0]["line"])
        far = route.check_urgent_help(self.db, MATTER, MAP_ID, calm, "2026-11-20", {})
        self.assertEqual(far["level"], "NONE")
        late = route.check_urgent_help(self.db, MATTER, MAP_ID, calm, "2027-01-05", {})
        self.assertIn("has passed", late["flags"][0]["line"])
        no_table = str(Path(self.temp.name) / "state" / "other.db")
        core.init_uclrcde_db_and_register_matter(no_table, MATTER, "Made-up", "BC", "Small Claims", "APPLICANT")
        procedure.record_procedure_map(no_table, _map_json())
        route.record_done_step(no_table, MATTER, MAP_ID, _done("S1", "2026-12-17"), AT)
        unknown = route.check_urgent_help(no_table, MATTER, MAP_ID, calm, "2026-12-22", {})
        self.assertEqual(unknown["level"], "NONE")
        self.assertEqual(ui.build_screen_handlers()["route"], route.handle_screen_request)
        checked = ui.check_legal_ui_files(str(UI_FOLDER))
        self.assertEqual(checked["status"], "PASS", checked["problems"])
        self.assertIn("screen_route.js", checked["files_checked"])
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": PORT}
        handlers = ui.build_screen_handlers()
        listing = json.loads(ui.handle_legal_request(config, _request(path="/api/legal/screens"), handlers)["body"])
        self.assertTrue(next(item for item in listing["screens"] if item["screen_id"] == "route")["built"])
        view = ui.handle_legal_request(config, _request(path=f"/api/legal/route/view?case_id={MATTER}&map_id={MAP_ID}"), handlers)
        self.assertEqual(view["http_status"], 200)
        self.assertEqual(json.loads(view["body"])["steps"][0]["state"], "DONE")
        posted = ui.handle_legal_request(config, _request("POST", "/api/legal/route/urgent", {
            "case_id": MATTER, "map_id": MAP_ID, "answers": calm, "settings": {}}), handlers)
        self.assertEqual(posted["http_status"], 200)
        tick = ui.handle_legal_request(config, _request("POST", "/api/legal/route/checklist", {
            "case_id": MATTER, "map_id": MAP_ID, "step_id": "S2", "event": {"kind": "TICK", "item_id": "N1", "text": ""}, "at": AT}), handlers)
        self.assertEqual(json.loads(tick["body"])["done_count"], 1)

    def test_ui4_05_refuses_bad_answers_and_paths(self) -> None:
        """Bad answers, bad settings, bad dates and unknown paths are refused. Inputs: none. Outputs: none. Errors: none."""
        calm = {key: "NO" for key in route.URGENT_QUESTIONS}
        missing = dict(calm)
        del missing["strike"]
        for answers in (dict(calm, liberty="MAYBE"), missing, dict(calm, extra="NO")):
            with self.assertRaisesRegex(ValueError, "^RT_BAD_ANSWERS"):
                route.check_urgent_help(self.db, MATTER, MAP_ID, answers, "2026-11-20", {})
        for settings in ({"warn_court_days": 0}, {"warn_court_days": 31}, {"warn_court_days": True}, {"other": 1}):
            with self.assertRaisesRegex(ValueError, "^RT_BAD_SETTINGS"):
                route.check_urgent_help(self.db, MATTER, MAP_ID, calm, "2026-11-20", settings)
        with self.assertRaisesRegex(ValueError, "^RT_BAD_DATE"):
            route.check_urgent_help(self.db, MATTER, MAP_ID, calm, "20/11/2026", {})
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": PORT}
        handlers = ui.build_screen_handlers()
        self.assertEqual(ui.handle_legal_request(config, _request(path="/api/legal/route/nothing"), handlers)["http_status"], 404)
        self.assertEqual(route.handle_screen_request(config, {"method": "GET", "path": "/nothing", "query": {}, "body": None})["http_status"], 404)
        self.assertEqual(route.handle_screen_request(config, {"method": "POST", "path": "/view", "query": {}, "body": {}})["http_status"], 405)
        self.assertEqual(route.handle_screen_request(config, {"method": "GET", "path": "/view", "query": {"case_id": MATTER}, "body": None})["http_status"], 400)
        extra = {"case_id": MATTER, "map_id": MAP_ID, "answers": calm, "settings": {}, "today": "2026-11-20"}
        self.assertEqual(route.handle_screen_request(config, {"method": "POST", "path": "/urgent", "query": {}, "body": extra})["http_status"], 400)
        bad = ui.handle_legal_request(config, _request("POST", "/api/legal/route/urgent", {
            "case_id": MATTER, "map_id": MAP_ID, "answers": dict(calm, liberty="MAYBE"), "settings": {}}), handlers)
        self.assertEqual(bad["http_status"], 400)
        self.assertIn("RT_BAD_ANSWERS", json.loads(bad["body"])["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
