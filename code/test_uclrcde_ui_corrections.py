"""Synthetic offline tests for the corrected creator, guide and review screens (Batch UAF-3).

Made-up matters, documents, maps and drafts only, in temporary folders. No network except 127.0.0.1.
Run from code/ with python3 test_uclrcde_ui_corrections.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_procedure as procedure
import uclrcde_ui as ui
import uclrcde_ui_corrections as corrections
import uclrcde_ui_creator as creator
import uclrcde_ui_folder_check as folder_check
import uclrcde_ui_guide as guide
import uclrcde_ui_review as review
import uclrcde_ui_route as route

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
MATTER = "MATTER-SYNTH-0001"
OTHER_MATTER = "MATTER-SYNTH-0002"
REVIEW_MATTER = "MATTER-SYNTH-0003"
MAP_ID = "MAP-SYNTH-SERVE"
AT = "2026-11-20T09:00:00-08:00"
AT_SERVE = "2026-11-25T09:00:00-08:00"
CLAIM_TEXT = "The claimant asks for payment of 500 dollars."
REPLY_TEXT = "The respondent replies that 500 dollars was paid."
LETTER_TEXT = "The tenant must pay 500 dollars on the first day."
H1_LINES = ["The made-up notice was sent on 2026-01-05.", "A reply was due on 12 January 2026."]
RETURN_TEXT = ("1. The made-up notice was sent on 2026-05-01.\nReason: Clearer.\n"
               "2. A reply was due on 12 January 2026, a week later.\nReason: Smoother.")


def _request(method: str, path: str, query: dict | None = None, body: dict | None = None) -> dict:
    """A screen request. Inputs: a method, a path, a query and a body. Outputs: a dict. Errors: none."""
    return {"method": method, "path": path, "query": query or {}, "body": body}


def _json_of(reply: dict) -> dict:
    """Read a reply body. Inputs: a reply. Outputs: the parsed body. Errors: none."""
    return json.loads(reply["body"].decode("utf-8"))


def _map_json() -> str:
    """A made-up BC map with three steps. Inputs: none. Outputs: JSON text. Errors: none."""
    return json.dumps({
        "map_id": MAP_ID, "version": 1, "matter_type": "SYNTH-SERVE", "jurisdiction": "BC",
        "title": "Made-up route", "written_by": "JD", "written_on": "2026-01-05",
        "reviewer": {"role": "lawyer", "signed_off_by": None, "signed_off_on": None},
        "steps": [
            {"step_id": "S1", "name": "Start of claim", "needs": [], "proof": "DOCUMENT"},
            {"step_id": "S2", "name": "Reply filed", "needs": ["step:S1"], "proof": "NONE"},
            {"step_id": "S3", "name": "Hearing", "needs": [], "proof": "NONE"},
        ],
        "decision_tables": [],
    })


def _step_note(step_id: str, phase: str, methods: list) -> dict:
    """A made-up step note. Inputs: a step id, a phase and service methods. Outputs: a dict. Errors: none."""
    return {"step_id": step_id, "phase": phase, "explain": ["Short explanation."], "file_what": "A made-up form.",
            "file_where": "The court registry.", "file_how": "Bring it in person.", "serve_methods": methods,
            "costs_and_penalties": [], "if_unfair": []}


def _notes_json() -> str:
    """Made-up route notes: S1 and S2 list a service method. Inputs: none. Outputs: JSON text. Errors: none."""
    return json.dumps({
        "notes_id": "NOTES-SYNTH-SERVE", "version": 1, "map_id": MAP_ID, "written_by": "JD", "written_on": "2026-11-19",
        "reviewer": {"signed_off_by": None, "signed_off_on": None},
        "steps": [_step_note("S1", "BEGINNING", ["personal service"]), _step_note("S2", "MIDDLE", ["registered mail"]),
                  _step_note("S3", "END", [])]})


def _done(step_id: str, day: str, doc: str | None = None, quote: str | None = None) -> dict:
    """A DONE event. Inputs: a step, a date and optional proof. Outputs: a dict. Errors: none."""
    return {"kind": "DONE", "step_id": step_id, "done_on": day, "proof_doc_id": doc, "proof_quote": quote}


def _mark(importance: str = "NORMAL", finished: bool = False, refers_to: list | None = None, passage: dict | None = None) -> dict:
    """A made-up importance mark. Inputs: the mark fields. Outputs: a dict. Errors: none."""
    return {"importance": importance, "finished": finished, "refers_to": refers_to or [], "passage": passage}


class UclrcdeBatchUAF3Tests(unittest.TestCase):
    """Tests for instructions UAF-3-01 to UAF-3-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: SCREENS = CORRECTED -> served")

    def setUp(self) -> None:
        """Make a temporary database with two made-up matters, documents and a map. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_uaf3_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        for matter in (MATTER, OTHER_MATTER):
            core.init_uclrcde_db_and_register_matter(self.db, matter, "Made-up matter", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-CLAIM", "Made-up claim", CLAIM_TEXT, "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, OTHER_MATTER, "SYNTH-REPLY", "Made-up reply", REPLY_TEXT, "MADE_UP")
        self.config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _count(self, table: str) -> int:
        """Count the rows of a table, 0 when it does not exist. Inputs: a table name. Outputs: a number. Errors: none."""
        with sqlite3.connect(self.db) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is None:
                return 0
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def _draft(self) -> int:
        """Record a complete made-up draft with the H1 lines. Inputs: none. Outputs: the draft id. Errors: none."""
        picked = creator.pick_questions(creator.load_question_set(json.dumps(creator.DEFAULT_QUESTION_SET)), ["H1"], [])
        return creator.record_creator_draft(self.db, MATTER, picked, {"H1": list(H1_LINES)}, AT)["draft_id"]

    def _creator(self, method: str, path: str, body: dict | None = None) -> dict:
        """Send a request through the creator wrapper. Inputs: a method, a path and a body. Outputs: the reply. Errors: none."""
        return corrections.handle_creator_request(self.config, _request(method, path, None, body))

    def _route_setup(self) -> None:
        """Record the made-up map and route notes. Inputs: none. Outputs: none. Errors: none."""
        procedure.record_procedure_map(self.db, _map_json())
        route.record_route_notes(self.db, _notes_json())

    def _proof(self, matter: str, step: str, doc: str, method: str, day: str) -> None:
        """Record one made-up service proof. Inputs: a matter, step, document, method and date. Outputs: none. Errors: none."""
        route.record_service_proof(self.db, matter, MAP_ID, {
            "step_id": step, "document_doc_id": doc, "method": method, "served_on": day,
            "served_by": "JD", "recipient_role": "respondent"}, AT_SERVE)

    def _check(self, matter: str = MATTER, map_id: str = MAP_ID) -> dict:
        """GET /check through the guide wrapper. Inputs: a matter and a map id. Outputs: the reply. Errors: none."""
        return corrections.handle_guide_request(self.config, _request("GET", "/check", {"case_id": matter, "map_id": map_id}))

    def _plain_check(self, matter: str = MATTER, map_id: str = MAP_ID) -> dict:
        """GET /check through the unwrapped guide screen. Inputs: a matter and a map id. Outputs: the reply. Errors: none."""
        return guide.handle_screen_request(self.config, _request("GET", "/check", {"case_id": matter, "map_id": map_id}))

    @staticmethod
    def _item(reply: dict, item_id: str) -> dict:
        """Find one item of a check reply. Inputs: a reply and an item id. Outputs: the item. Errors: none."""
        return next(item for item in _json_of(reply)["items"] if item["item_id"] == item_id)

    # ------------------------------------------------------------ UAF-3-01

    def test_uaf3_01_flags_changed_dates_and_refuses_their_accept(self) -> None:
        """A changed date is flagged and can never be accepted. Inputs: none. Outputs: none. Errors: none."""
        same = corrections.find_changed_dates("Sent 2026-01-05, received 2026-01-09.", "Received 2026-01-09; sent 2026-01-05.")
        self.assertEqual((same["status"], same["new_dates"]), ("SAME", []))
        pairs = [("Sent on 2026-01-05.", "Sent on 2026-05-01.", ["2026-05-01"]),
                 ("Due 5/1/2026.", "Due 1/5/2026.", ["1/5/2026"]),
                 ("Due on 12 January 2026.", "Due on January 12, 2026.", ["January 12, 2026"]),
                 ("Between 9 January and 1 February 2026.", "Between 1 January and 9 February 2026.", ["1 January", "9 February 2026"]),
                 ("Ended 9 January.", "Ended 9 January and 9th of Jan.", ["9th of Jan"])]
        for original, suggested, new_dates in pairs:
            found = corrections.find_changed_dates(original, suggested)
            self.assertEqual((found["status"], found["new_dates"]), ("CHANGED", new_dates), original)
        draft_id = self._draft()
        reply = self._creator("POST", "/return", {"draft_id": draft_id, "returned_text": RETURN_TEXT})
        self.assertEqual(reply["http_status"], 200)
        result = _json_of(reply)
        self.assertEqual({p["number"]: p["flags"] for p in result["paragraphs"]}, {1: ["NEW_FACT"], 2: []})
        self.assertEqual((result["ready_to_accept"], result["dates_flagged"]), ([2], [1]))
        with sqlite3.connect(self.db) as conn:
            stored = json.loads(conn.execute("SELECT result_json FROM dc_rewording_checks ORDER BY check_id DESC LIMIT 1").fetchone()[0])
        self.assertEqual(stored["ready_to_accept"], [1, 2])
        refused = self._creator("POST", "/accept", {"draft_id": draft_id, "accepted": [1], "at": AT})
        self.assertEqual(refused["http_status"], 400)
        self.assertTrue(_json_of(refused)["reason"].startswith("UF_DATE_CHANGED"))
        self.assertEqual(self._count("dc_drafts"), 1)
        accepted = self._creator("POST", "/accept", {"draft_id": draft_id, "accepted": [2], "at": AT})
        self.assertEqual(accepted["http_status"], 200)
        self.assertEqual(_json_of(accepted)["version"], 2)
        sets = _request("GET", "/sets")
        self.assertEqual(corrections.handle_creator_request(self.config, sets), creator.handle_screen_request(self.config, sets))

    def test_uaf3_01_refuses_bad_text_and_unwrapped_checks(self) -> None:
        """Bad text is refused and an unwrapped stored check cannot be accepted. Inputs: none. Outputs: none. Errors: none."""
        for original, suggested in ((5, "x"), ("x", None)):
            with self.assertRaises(ValueError) as caught:
                corrections.find_changed_dates(original, suggested)  # type: ignore[arg-type]
            self.assertTrue(str(caught.exception).startswith("UF_BAD_TEXT"))
        draft_id = self._draft()
        early = {"draft_id": draft_id, "accepted": [1], "at": AT}
        reply = self._creator("POST", "/accept", early)
        self.assertEqual(reply, creator.handle_screen_request(self.config, _request("POST", "/accept", None, early)))
        self.assertEqual((reply["http_status"], _json_of(reply)["reason"][:12]), (400, "DC_NOT_READY"))
        creator.check_returned_rewording(self.db, draft_id, RETURN_TEXT)
        refused = self._creator("POST", "/accept", {"draft_id": draft_id, "accepted": [2, 1], "at": AT})
        self.assertEqual((refused["http_status"], _json_of(refused)["paragraphs"]), (400, [1]))
        self.assertEqual(self._count("dc_drafts"), 1)
        others = [("POST", "/return", {"draft_id": draft_id, "returned_text": "Looks good to me"}),
                  ("POST", "/accept", {"draft_id": draft_id, "accepted": [2]}),
                  ("POST", "/accept", {"draft_id": "1", "accepted": [2], "at": AT}),
                  ("GET", "/nothing", None)]
        for method, path, body in others:
            request = _request(method, path, None, body)
            self.assertEqual(corrections.handle_creator_request(self.config, request),
                             creator.handle_screen_request(self.config, request), path)
        self.assertEqual(self._count("dc_drafts"), 1)

    # ------------------------------------------------------------ UAF-3-02

    def test_uaf3_02_counts_every_done_step_for_service(self) -> None:
        """The check-everything list counts done steps that are unproven or out of order. Inputs: none. Outputs: none. Errors: none."""
        self._route_setup()
        route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17"), AT)
        found = corrections.check_service_recorded(self.db, MATTER, MAP_ID)
        self.assertEqual((found["code_check"], found["evidence"]), ("NO", "No service proof is recorded for: S1."))
        self.assertEqual((found["done_steps"], found["needs_service"], found["missing"]), (["S1"], ["S1"], ["S1"]))
        plain, wrapped = self._plain_check(), self._check()
        self.assertEqual(self._item(plain, "E5")["code_check"], "YES")
        self.assertEqual(self._item(wrapped, "E5")["code_check"], "NO")
        self.assertEqual(_json_of(wrapped)["code_checks_yes"], _json_of(plain)["code_checks_yes"] - 1)
        self.assertEqual(wrapped["headers"], plain["headers"])
        old_line, new_line = "    Code check: YES. No done step needs a service proof.", "    Code check: NO. No service proof is recorded for: S1."
        self.assertEqual(_json_of(wrapped)["print_text"], _json_of(plain)["print_text"].replace(old_line, new_line))
        self._proof(MATTER, "S1", "SYNTH-CLAIM", "personal service", "2026-12-18")
        self.assertEqual(self._item(self._check(), "E5")["evidence"], "Every done step that needs service has a service proof.")
        route.record_done_step(self.db, MATTER, MAP_ID, _done("S1", "2026-12-17", "SYNTH-CLAIM", CLAIM_TEXT), AT)
        view = route.build_route_view(self.db, MATTER, MAP_ID)
        self.assertEqual(next(s["state"] for s in view["steps"] if s["step_id"] == "S1"), "DONE")
        self.assertEqual(self._check()["body"], self._plain_check()["body"])
        route.record_done_step(self.db, OTHER_MATTER, MAP_ID, _done("S2", "2026-12-18"), AT)
        route.record_done_step(self.db, OTHER_MATTER, MAP_ID, _done("S1", "2026-12-20", "SYNTH-REPLY", REPLY_TEXT), AT)
        states = {s["step_id"]: s["state"] for s in route.build_route_view(self.db, OTHER_MATTER, MAP_ID)["steps"]}
        self.assertEqual((states["S1"], states["S2"]), ("DONE", "OUT_OF_ORDER"))
        found = corrections.check_service_recorded(self.db, OTHER_MATTER, MAP_ID)
        self.assertEqual((found["code_check"], found["missing"]), ("NO", ["S1", "S2"]))
        self._proof(OTHER_MATTER, "S1", "SYNTH-REPLY", "personal service", "2026-12-21")
        self.assertEqual(self._item(self._plain_check(OTHER_MATTER), "E5")["code_check"], "YES")
        found = corrections.check_service_recorded(self.db, OTHER_MATTER, MAP_ID)
        self.assertEqual((found["code_check"], found["evidence"]), ("NO", "No service proof is recorded for: S2."))
        tick = {"case_id": OTHER_MATTER, "map_id": MAP_ID, "event": {"kind": "TICK", "item_id": "E5", "text": ""}, "at": AT_SERVE}
        ticked = corrections.handle_guide_request(self.config, _request("POST", "/checklist", None, tick))
        self.assertEqual(ticked["http_status"], 200)
        self.assertEqual((self._item(ticked, "E5")["done"], self._item(ticked, "E5")["code_check"]), (True, "NO"))
        self.assertEqual(self._count("ui_checklist_events"), 1)
        self._proof(OTHER_MATTER, "S2", "SYNTH-REPLY", "registered mail", "2026-12-21")
        self.assertEqual(self._item(self._check(OTHER_MATTER), "E5")["evidence"], "Every done step that needs service has a service proof.")
        passed = [_request("GET", "/check", {"case_id": MATTER, "map_id": ""}),
                  _request("POST", "/questions", None, {"paragraph": "A reply is due within 14 days.", "scope": "CURRENT_NOTICE", "scope_note": None})]
        for request in passed:
            self.assertEqual(corrections.handle_guide_request(self.config, request), guide.handle_screen_request(self.config, request))

    def test_uaf3_02_refuses_bad_input(self) -> None:
        """Bad ids are refused and every guide refusal passes through unchanged. Inputs: none. Outputs: none. Errors: none."""
        self._route_setup()
        for case_id, map_id, code in ((MATTER, "MAP-SYNTH-NONE", "PE_UNKNOWN_MAP"), ("MATTER-SYNTH-9999", MAP_ID, "PE_UNKNOWN_MATTER"),
                                      (5, MAP_ID, "UF_BAD_ID"), (MATTER, "", "UF_BAD_ID"), (MATTER, None, "UF_BAD_ID")):
            with self.assertRaises(ValueError) as caught:
                corrections.check_service_recorded(self.db, case_id, map_id)  # type: ignore[arg-type]
            self.assertTrue(str(caught.exception).startswith(code), code)
        requests = [_request("GET", "/check", {"case_id": "MATTER-SYNTH-9999", "map_id": MAP_ID}),
                    _request("GET", "/check", {"case_id": MATTER, "map_id": "MAP-SYNTH-NONE"}),
                    _request("GET", "/check", {"case_id": MATTER}),
                    _request("GET", "/nothing"), _request("GET", "/checklist"),
                    _request("POST", "/checklist", None, {"case_id": MATTER, "map_id": MAP_ID, "event": {"kind": "TICK", "item_id": "E1", "text": ""},
                                                          "at": AT, "extra": 1})]
        for request in requests:
            self.assertEqual(corrections.handle_guide_request(self.config, request), guide.handle_screen_request(self.config, request))
        self.assertEqual([corrections.handle_guide_request(self.config, r)["http_status"] for r in (requests[0], requests[3], requests[4])],
                         [400, 404, 405])
        self.assertEqual(self._count("ui_checklist_events"), 0)

    # ------------------------------------------------------------ UAF-3-03

    def _review_setup(self) -> None:
        """Register a review matter and lock four made-up documents in it. Inputs: none. Outputs: none. Errors: none."""
        core.init_uclrcde_db_and_register_matter(self.db, REVIEW_MATTER, "Made-up review matter", "BC", "Small Claims", "APPLICANT")
        for doc_id, title, text in (("D1", "Made-up letter", LETTER_TEXT), ("D2", "Made-up affidavit of Jane Roe", "Made-up affidavit text."),
                                    ("D3", "Made-up photo note", "A made-up photograph description."),
                                    ("D4", "Made-up exhibit " + "x" * 100, "Made-up exhibit text.")):
            core.ingest_and_lock_legal_source_document(self.db, REVIEW_MATTER, doc_id, title, text, "MADE_UP")

    def _titles(self, matter: str = REVIEW_MATTER) -> list:
        """List the document titles through the review wrapper. Inputs: a matter. Outputs: the titles. Errors: none."""
        reply = corrections.handle_review_request(self.config, _request("GET", "/documents", {"case_id": matter}))
        self.assertEqual(reply["http_status"], 200)
        return [item["title"] for item in _json_of(reply)["documents"]]

    def test_uaf3_03_documents_show_their_marks(self) -> None:
        """Each document in the linker list shows its current mark. Inputs: none. Outputs: none. Errors: none."""
        self._review_setup()
        high = _mark("HIGH", True, ["D1", "D3"], {"doc_id": "D1", "quote": "must pay 500 dollars"})
        review.record_importance(self.db, REVIEW_MATTER, "D2", high, AT)
        sub = _request("GET", "/documents", {"case_id": REVIEW_MATTER})
        long_title = "Made-up exhibit " + "x" * 63 + "… — no mark yet"
        self.assertEqual(self._titles(), ["Made-up letter — no mark yet",
                                          "Made-up affidavit of Jane Roe — HIGH, finished, refers to D1, D3; passage from D1",
                                          "Made-up photo note — no mark yet", long_title])
        plain = review.list_review_documents(self.db, REVIEW_MATTER)["documents"]
        wrapped = _json_of(corrections.handle_review_request(self.config, sub))["documents"]
        self.assertEqual([(d["doc_id"], d["mark"]) for d in wrapped], [(d["doc_id"], d["mark"]) for d in plain])
        served = ui.handle_legal_request(self.config, {"method": "GET", "path": "/api/legal/review/documents?case_id=" + REVIEW_MATTER,
                                                       "headers": {"Host": "127.0.0.1:8530"}, "body": b"", "client_ip": "127.0.0.1"},
                                         {"review": corrections.handle_review_request})
        self.assertEqual((served["http_status"], _json_of(served)["documents"]), (200, wrapped))
        review.record_importance(self.db, REVIEW_MATTER, "D2", _mark("LOW"), AT)
        self.assertIn("Made-up affidavit of Jane Roe — LOW, not finished, refers to none; no passage", self._titles())
        self.assertEqual(corrections.build_mark_label(_mark(refers_to=["D1", "D2", "D3", "D4", "D5"])),
                         "NORMAL, not finished, refers to D1, D2, D3 and 2 more; no passage")
        self.assertEqual(corrections.build_mark_label(_mark(refers_to=["MADE-UP-EXHIBIT-0000000000001"])),
                         "NORMAL, not finished, refers to MADE-UP-EXHIBIT-0000000…; no passage")
        self.assertEqual(corrections.build_mark_label(None), "no mark yet")
        scope = _request("POST", "/scope", None, {"case_id": REVIEW_MATTER, "focus_doc_ids": ["D1"], "settings": {}})
        self.assertEqual(corrections.handle_review_request(self.config, scope), review.handle_screen_request(self.config, scope))
        script = (UI_FOLDER / "screen_review.js").read_text(encoding="utf-8")
        self.assertEqual(script.count("result.documents"), 1)
        self.assertEqual(script.count('make("option", item.title + " (" + item.doc_id + ")"'), 1)
        self.assertIn("node.textContent = text;", script)

    def test_uaf3_03_refuses_bad_marks_and_passes_errors_through(self) -> None:
        """Bad marks are refused and review errors pass through unchanged. Inputs: none. Outputs: none. Errors: none."""
        self._review_setup()
        bad_marks = ["HIGH", {"importance": "HIGH"}, _mark("URGENT"), _mark(finished="yes"),  # type: ignore[arg-type]
                     _mark(refers_to=[f"D{n}" for n in range(11)]), _mark(passage={"doc_id": "D1"})]
        for mark in bad_marks:
            with self.assertRaises(ValueError) as caught:
                corrections.build_mark_label(mark)  # type: ignore[arg-type]
            self.assertTrue(str(caught.exception).startswith("UF_BAD_MARK"), mark)
        requests = [_request("GET", "/documents", {"case_id": "MATTER-SYNTH-9999"}), _request("GET", "/documents", {}),
                    _request("POST", "/documents"), _request("GET", "/nothing")]
        for request in requests:
            self.assertEqual(corrections.handle_review_request(self.config, request), review.handle_screen_request(self.config, request))
        first = corrections.handle_review_request(self.config, requests[0])
        self.assertEqual(first["http_status"], 400)
        self.assertTrue(_json_of(first)["reason"].startswith("RV_UNKNOWN_MATTER"))
        review.record_importance(self.db, REVIEW_MATTER, "D2", _mark("HIGH"), AT)
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE rv_importance SET mark_json = ? WHERE row_id = (SELECT MAX(row_id) FROM rv_importance WHERE case_id = ? AND doc_id = ?)",
                         ('{"importance": "URGENT"}', REVIEW_MATTER, "D2"))
        reply = corrections.handle_review_request(self.config, _request("GET", "/documents", {"case_id": REVIEW_MATTER}))
        self.assertEqual(reply["http_status"], 200)
        entry = next(item for item in _json_of(reply)["documents"] if item["doc_id"] == "D2")
        self.assertEqual(entry["title"], "Made-up affidavit of Jane Roe — mark could not be read; keep a new mark to replace it")
        self.assertEqual(entry["mark"], {"importance": "URGENT"})

    # ------------------------------------------------------------ UAF-3-04

    def test_uaf3_04_swaps_only_the_three_corrected_screens(self) -> None:
        """Only the creator, guide and review handlers change. Inputs: none. Outputs: none. Errors: none."""
        original, swapped = ui.build_screen_handlers(), corrections.build_corrected_screen_handlers()
        self.assertEqual(list(swapped), list(original))
        wrappers = {"creator": corrections.handle_creator_request, "guide": corrections.handle_guide_request,
                    "review": corrections.handle_review_request}
        self.assertEqual(set(corrections.CORRECTED_SCREENS), set(wrappers))
        for key, handler in swapped.items():
            self.assertIs(handler, wrappers[key] if key in wrappers else original[key], key)
        self.assertEqual(folder_check.check_ui_folder_against_plan(str(UI_FOLDER), swapped)["status"], "PASS")

        def f(config: dict, request: dict) -> dict:
            """A private test handler. Inputs: a config and a request. Outputs: an empty reply. Errors: none."""
            return {}

        self.assertEqual(corrections._swap_handlers({}), {})
        self.assertEqual(corrections._swap_handlers({"route": f}), {"route": f})
        self.assertEqual(corrections._swap_handlers({"creator": f, "forms": f}), {"creator": corrections.handle_creator_request, "forms": f})

    def test_uaf3_04_refuses_broken_handler_sets(self) -> None:
        """Broken handler sets are refused and the original set is never changed. Inputs: none. Outputs: none. Errors: none."""
        def f(config: dict, request: dict) -> dict:
            """A private test handler. Inputs: a config and a request. Outputs: an empty reply. Errors: none."""
            return {}

        for broken in ([], {"creator": "not a function"}, {5: f}):
            with self.assertRaises(ValueError) as caught:
                corrections._swap_handlers(broken)  # type: ignore[arg-type]
            self.assertTrue(str(caught.exception).startswith("UF_BAD_HANDLERS"))
        original = ui.build_screen_handlers()
        corrections._swap_handlers(original)
        self.assertIs(original["creator"], creator.handle_screen_request)

    # ------------------------------------------------------------ UAF-3-05

    def test_uaf3_05_serves_the_page_with_corrected_screens(self) -> None:
        """The real server answers with the corrected screens behind UI-1's checks. Inputs: none. Outputs: none. Errors: none."""
        self._review_setup()
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER)}
        ready = threading.Event()
        thread = threading.Thread(target=corrections.run_corrected_legal_server, args=(config, "127.0.0.1", 0, ready), daemon=True)
        thread.start()
        self.assertTrue(ready.wait(10))
        port = ready.server_port  # type: ignore[attr-defined]
        self.assertEqual(config["port"], port)

        def get(path: str) -> tuple:
            """One GET on a new connection. Inputs: a path. Outputs: (status, headers, body bytes). Errors: none."""
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                connection.request("GET", path)
                answer = connection.getresponse()
                return answer.status, dict(answer.getheaders()), answer.read()
            finally:
                connection.close()

        try:
            status, headers, body = get("/")
            self.assertEqual(status, 200)
            self.assertIn("Legal workspace", body.decode("utf-8"))
            self.assertTrue(headers["Content-Security-Policy"].startswith("default-src 'self'"))
            status, _, body = get("/api/legal/screens")
            screens = json.loads(body)["screens"]
            self.assertEqual([s["screen_id"] for s in screens], ["route", "creator", "forms", "guide", "review"])
            self.assertTrue(all(s["built"] for s in screens))
            status, _, body = get("/api/legal/review/documents?case_id=" + REVIEW_MATTER)
            self.assertEqual(status, 200)
            titles = {d["doc_id"]: d["title"] for d in json.loads(body)["documents"]}
            self.assertEqual(titles["D1"], "Made-up letter — no mark yet")
            status, _, body = get("/api/legal/creator/sets")
            expected = creator.handle_screen_request(config, _request("GET", "/sets"))["body"]
            self.assertEqual((status, body), (200, expected))
        finally:
            ready.server.shutdown()  # type: ignore[attr-defined]
            thread.join(10)

    def test_uaf3_05_refuses_unsafe_hosts_ports_and_requests(self) -> None:
        """Unsafe hosts, ports and requests are refused before or by UI-1's own checks. Inputs: none. Outputs: none. Errors: none."""
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        attempts = [(config, "0.0.0.0", 0, "UF_HOST_REFUSED"), (config, "127.0.0.1", 70000, "UF_BAD_PORT"),
                    (config, "127.0.0.1", True, "UF_BAD_PORT"), ({"db_path": self.db}, "127.0.0.1", 0, "UF_BAD_CONFIG")]
        for given, host, port, code in attempts:
            with self.assertRaises(ValueError) as caught:
                corrections.run_corrected_legal_server(given, host, port)  # type: ignore[arg-type]
            self.assertTrue(str(caught.exception).startswith(code), code)
        base = {"method": "GET", "path": "/", "headers": {"Host": "127.0.0.1:8530"}, "body": b"", "client_ip": "127.0.0.1"}
        requests = [dict(base, headers={"Host": "evil.example:8530"}), dict(base, client_ip="10.0.0.1"),
                    dict(base, method="DELETE"), dict(base, path="/api/legal/creator/../sets")]
        for request, status in zip(requests, (403, 403, 405, 400)):
            reply = corrections.handle_corrected_request(config, request)
            self.assertEqual(reply, ui.handle_legal_request(config, request, ui.build_screen_handlers()))
            self.assertEqual(reply["http_status"], status)
            self.assertNotIn("Access-Control-Allow-Origin", reply["headers"])


if __name__ == "__main__":
    unittest.main()
