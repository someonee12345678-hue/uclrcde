"""Synthetic offline tests for the one-page legal workspace (Batch UI-1).

Made-up matters only, in temporary folders. The only network use is 127.0.0.1.
Run from code/ with python3 test_uclrcde_ui.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_ui as ui

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
PORT = 8530


def _page_texts() -> dict:
    """The six page files as text. Inputs: none. Outputs: a dict of name to text. Errors: none."""
    return {name: (UI_FOLDER / name).read_text(encoding="utf-8") for name in ui.PAGE_FILES}


def _config(temp: str, **changes) -> dict:
    """A made-up config. Inputs: a temp folder and changes. Outputs: a dict. Errors: none."""
    built = {"db_path": str(Path(temp) / "state" / "synthetic.db"), "ui_dir": str(Path(temp) / "ui"), "port": PORT}
    built.update(changes)
    return built


def _copy_page(temp: str) -> None:
    """Copy the six page files into temp/ui. Inputs: a temp folder. Outputs: none. Errors: none."""
    folder = Path(temp) / "ui"
    folder.mkdir()
    for name, text in _page_texts().items():
        (folder / name).write_text(text, encoding="utf-8")


def _request(method: str = "GET", path: str = "/", body: object = None, **header_changes) -> dict:
    """A made-up request that passes the safety checks. Inputs: parts and header changes. Outputs: a dict. Errors: none."""
    headers = {"Host": f"127.0.0.1:{PORT}"}
    if method == "POST":
        headers["Content-Type"] = "application/json"
        headers["Origin"] = f"http://127.0.0.1:{PORT}"
    headers.update(header_changes)
    if isinstance(body, dict):
        body = json.dumps(body).encode("utf-8")
    return {"method": method, "path": path, "headers": headers, "body": body, "client_ip": "127.0.0.1"}


def _register(db: str, matter_id: str, title: str = "Made-up matter") -> None:
    """Register a made-up matter. Inputs: a db path, an id and a title. Outputs: none. Errors: none."""
    core.init_uclrcde_db_and_register_matter(db, matter_id, title, "BC", "Small Claims", "APPLICANT")


def _event(kind: str, item_id: str = "", text: str = "") -> dict:
    """A checklist event. Inputs: kind, item id and text. Outputs: a dict. Errors: none."""
    return {"kind": kind, "item_id": item_id, "text": text}


AT = "2026-11-20T09:00:00-08:00"


class UclrcdeBatchUI1Tests(unittest.TestCase):
    """Tests for instructions UI-1-01 to UI-1-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: PAGE = ONE -> welcome")

    def setUp(self) -> None:
        """Make a temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ui1_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def test_ui1_01_page_files_pass_the_checker(self) -> None:
        """The repository's own ui folder passes. Inputs: none. Outputs: none. Errors: none."""
        result = ui.check_legal_ui_files(str(UI_FOLDER))
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["status"], "PASS")
        self.assertTrue(set(ui.PAGE_FILES) <= set(result["files_checked"]))
        missing = ui.check_legal_ui_files(str(Path(self.temp.name) / "none"))
        self.assertEqual(missing["status"], "FAIL")
        self.assertEqual(missing["problems"], ["ui_dir: folder not found"])

    def test_ui1_01_checker_catches_unsafe_or_missing_parts(self) -> None:
        """Four broken copies each fail with the right line. Inputs: none. Outputs: none. Errors: none."""
        good = _page_texts()
        self.assertEqual(ui._check_texts(good)["status"], "PASS")
        unsafe = dict(good, **{"app.js": good["app.js"] + '\nnode.innerHTML = "x";\n'})
        result = ui._check_texts(unsafe)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("app.js: innerHTML is not allowed", result["problems"])
        remote = dict(good, **{"app.js": good["app.js"] + '\nfetch("https://example.com");\n'})
        lines = ui._check_texts(remote)["problems"]
        self.assertTrue(any(line.startswith("app.js:") and "fetch" in line for line in lines))
        self.assertTrue(any("http:" in line for line in lines))
        no_burner = dict(good, **{"index.html": good["index.html"].replace(">Burner</button>", ">Side</button>")})
        lines = ui._check_texts(no_burner)["problems"]
        self.assertTrue(any(line.startswith("index.html:") and "Burner" in line for line in lines))
        small = dict(good, **{"style.css": good["style.css"] + "\nsmall { font-size: 12px; }\n"})
        self.assertIn("style.css: font size 12px is under 14px", ui._check_texts(small)["problems"])
        wide = dict(good, **{"style.css": good["style.css"] + "\nbox { width: 500px; }\n"})
        self.assertTrue(any("500px" in line for line in ui._check_texts(wide)["problems"]))
        worker = dict(good, **{"sw.js": good["sw.js"] + '\nfetch("/api/x");\n'})
        self.assertTrue(any(line.startswith("sw.js:") for line in ui._check_texts(worker)["problems"]))
        partial = {name: text for name, text in good.items() if name != "icon.svg"}
        self.assertIn("icon.svg: file is missing", ui._check_texts(partial)["problems"])

    def test_ui1_02_serves_page_screens_and_dispatches(self) -> None:
        """The handler serves the page, lists screens and dispatches. Inputs: none. Outputs: none. Errors: none."""
        _copy_page(self.temp.name)
        config = _config(self.temp.name)
        calls = []

        def fake_creator(config_seen: dict, sub: dict) -> dict:
            """A made-up screen handler. Inputs: config and request. Outputs: a reply. Errors: none."""
            calls.append(sub)
            return {"http_status": 200, "headers": {"Content-Type": "application/json"}, "body": b"{}"}

        page = ui.handle_legal_request(config, _request(), {"creator": fake_creator})
        self.assertEqual(page["http_status"], 200)
        self.assertIn("default-src 'self'", page["headers"]["Content-Security-Policy"])
        self.assertEqual(page["headers"]["X-Content-Type-Options"], "nosniff")
        self.assertEqual(page["headers"]["Cache-Control"], "no-store")
        self.assertNotIn("Access-Control-Allow-Origin", page["headers"])
        css = ui.handle_legal_request(config, _request(path="/style.css"))
        self.assertEqual(css["headers"]["Content-Type"], "text/css; charset=utf-8")
        listing = json.loads(ui.handle_legal_request(config, _request(path="/api/legal/screens"), {"creator": fake_creator})["body"])
        self.assertEqual([s["screen_id"] for s in listing["screens"]], ["route", "creator", "forms", "guide", "review"])
        self.assertFalse(any(s["built"] for s in listing["screens"]))
        missing = ui.handle_legal_request(config, _request(path="/api/legal/creator/ping"), {"creator": fake_creator})
        self.assertEqual(missing["http_status"], 404)
        self.assertEqual(json.loads(missing["body"])["status"], "NOT_BUILT")
        self.assertEqual(calls, [])
        (Path(self.temp.name) / "ui" / "screen_creator.js").write_text("// made-up screen\n", encoding="utf-8")
        listing = json.loads(ui.handle_legal_request(config, _request(path="/api/legal/screens"), {"creator": fake_creator})["body"])
        self.assertEqual([s["screen_id"] for s in listing["screens"] if s["built"]], ["creator"])
        ping = ui.handle_legal_request(config, _request(path="/api/legal/creator/ping?x=1"), {"creator": fake_creator})
        self.assertEqual(ping["http_status"], 200)
        self.assertEqual(calls, [{"method": "GET", "path": "/ping", "query": {"x": "1"}, "body": None}])
        self.assertEqual(ui.handle_legal_request(config, _request(path="/api/legal/nothing/x"))["http_status"], 404)
        welcome = ui.handle_legal_request(config, _request(path="/api/legal/app/welcome"))
        self.assertEqual(welcome["http_status"], 200)
        self.assertEqual(len(json.loads(welcome["body"])["instruction_set"]), 7)
        self.assertEqual(ui.handle_legal_request(config, _request(path="/AGENTS.md"))["http_status"], 404)

    def test_ui1_02_refuses_unsafe_requests(self) -> None:
        """Each unsafe request gets its rule 14 status and calls no handler. Inputs: none. Outputs: none. Errors: none."""
        _copy_page(self.temp.name)
        config = _config(self.temp.name)
        calls = []

        def fake_handler(config_seen: dict, sub: dict) -> dict:
            """A made-up handler that records calls. Inputs: config and request. Outputs: a reply. Errors: none."""
            calls.append(sub)
            return {"http_status": 200, "headers": {}, "body": b"{}"}

        handlers = {name: fake_handler for name in ("route", "creator", "forms", "guide", "review")}
        notes = "/api/legal/app/notes"
        good_body = {"case_id": "X", "thread": "MAIN", "text": "t", "at": AT}
        cases = [
            (_request(Host="evil.example:8530"), 403),
            (_request(Host=f"127.0.0.1:{PORT + 1}"), 403),
            (_request("POST", notes, good_body, Origin="https://evil.example"), 403),
            (_request("POST", notes, good_body, **{"Content-Type": "text/plain"}), 415),
            (_request("POST", notes, b"x" * 70000), 413),
            (_request("POST", notes, b"[1, 2]"), 400),
            (_request("POST", notes, b"not json"), 400),
            (_request(path="/../AGENTS.md"), 400),
            (_request(path="/a//b"), 400),
            (_request(path="/a%2e"), 400),
            (_request(path="/a\\b"), 400),
            (_request(path="/a\x07b"), 400),
            (_request("DELETE", "/"), 405),
            (_request("PUT", notes), 405),
        ]
        for request, status in cases:
            reply = ui.handle_legal_request(config, request, handlers)
            self.assertEqual(reply["http_status"], status, request["path"])
            self.assertNotIn("Access-Control-Allow-Origin", reply["headers"])
        foreign = dict(_request(), client_ip="10.0.0.5")
        self.assertEqual(ui.handle_legal_request(config, foreign, handlers)["http_status"], 403)
        self.assertEqual(ui.handle_legal_request(config, _request("POST", "/api/legal/creator/x", {"a": 1}, Origin="http://localhost:8530"), handlers)["http_status"], 404)
        self.assertEqual(calls, [])
        extra = ui.handle_legal_request(config, _request("POST", notes, {"case_id": "X", "thread": "MAIN", "text": "t", "at": AT, "more": 1}))
        self.assertEqual(extra["http_status"], 400)

    def test_ui1_03_welcome_and_checklist_replay(self) -> None:
        """The welcome and the add-only checklist replay. Inputs: none. Outputs: none. Errors: none."""
        welcome = ui.build_welcome(self.db)
        self.assertEqual(len(welcome["instruction_set"]), 7)
        self.assertEqual(len(welcome["walkthrough"]), 6)
        self.assertTrue(all(step["why"] for step in welcome["walkthrough"]))
        principal = welcome["principal_checklist"]
        self.assertEqual((principal["total"], principal["done_count"]), (10, 0))
        self.assertEqual(welcome["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(len(welcome["slash_commands"]), 8)
        steps = [_event("TICK", "P3"), _event("ADD", "X1", "Bring two copies."), _event("EDIT", "X1", "Bring three copies."),
                 _event("UNTICK", "P3"), _event("TICK", "P5")]
        for event in steps:
            state = ui.record_checklist_event(self.db, "APP", "principal", event, AT)
        self.assertEqual((state["total"], state["done_count"]), (11, 1))
        self.assertIn("[x] Answer every question", state["print_text"])
        self.assertIn("[ ] Bring three copies.", state["print_text"])
        state = ui.record_checklist_event(self.db, "APP", "principal", _event("RESET"), AT)
        self.assertEqual((state["total"], state["done_count"]), (11, 0))
        self.assertTrue(all(line.startswith("[ ] ") for line in state["print_text"].splitlines()[1:12]))
        self.assertTrue(state["print_text"].endswith(core.LEGAL_INFORMATION_NOTICE))
        state = ui.record_checklist_event(self.db, "APP", "principal", _event("REMOVE", "X1"), AT)
        self.assertEqual(state["total"], 10)
        self.assertFalse(state["retired"])
        state = ui.record_checklist_event(self.db, "APP", "principal", _event("RETIRE"), AT)
        self.assertTrue(state["retired"])
        again = ui.build_checklist_state(self.db, "APP", "principal", ui.PRINCIPAL_CHECKLIST)
        self.assertTrue(again["retired"])
        self.assertEqual(ui.run_slash_command(self.db, "/route")["open_tab"], "prep")
        self.assertEqual(ui.run_slash_command(self.db, "/review")["open_tab"], "side")
        self.assertEqual(ui.run_slash_command(self.db, "/creator")["open_screen"], "creator")
        self.assertIn("Court route and filing", ui.run_slash_command(self.db, "/features")["text"])
        self.assertIn("APCCS app", ui.run_slash_command(self.db, "/control   panel")["text"])
        _register(self.db, "MATTER-SYNTH-0001")
        own = ui.record_checklist_event(self.db, "MATTER-SYNTH-0001", "mine", _event("ADD", "A1", "Call the registry."), AT)
        self.assertEqual(own["total"], 1)

    def test_ui1_03_refuses_bad_events_and_commands(self) -> None:
        """Bad events and commands are refused. Inputs: none. Outputs: none. Errors: none."""
        record = ui.record_checklist_event
        record(self.db, "APP", "principal", _event("ADD", "X1", "Bring two copies."), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_EVENT"):
            record(self.db, "APP", "principal", _event("ADD", "X1", "Another."), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_EVENT"):
            record(self.db, "APP", "principal", _event("TICK", "P99"), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_EVENT"):
            record(self.db, "APP", "principal", _event("DANCE", "P1"), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_EVENT"):
            record(self.db, "APP", "principal", {"kind": "TICK", "item_id": "P1"}, AT)
        with self.assertRaisesRegex(ValueError, "^UI_NOT_CLERK"):
            record(self.db, "APP", "principal", _event("ADD", "X2", "You will win at trial."), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_SCOPE"):
            record(self.db, "MATTER-SYNTH-NONE", "principal", _event("RESET"), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_CHECKLIST"):
            record(self.db, "APP", "bad id!", _event("RESET"), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_TIME"):
            record(self.db, "APP", "principal", _event("RESET"), "2026-11-20T09:00:00")
        record(self.db, "APP", "principal", _event("RETIRE"), AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_EVENT"):
            record(self.db, "APP", "principal", _event("TICK", "P1"), AT)
        with self.assertRaisesRegex(ValueError, "^UI_UNKNOWN_COMMAND"):
            ui.run_slash_command(self.db, "/teleport")
        with self.assertRaisesRegex(ValueError, "^UI_UNKNOWN_COMMAND"):
            ui.run_slash_command(self.db, 5)

    def test_ui1_04_keeps_threads_apart_and_groups_cases(self) -> None:
        """Burner hand-off leaves out main notes and cases group by type. Inputs: none. Outputs: none. Errors: none."""
        _register(self.db, "MATTER-SYNTH-0001", "First made-up matter")
        _register(self.db, "MATTER-SYNTH-0002", "Second made-up matter")
        first = ui.add_thread_note(self.db, "MATTER-SYNTH-0001", "BURNER", "Burner side question one.", AT)
        ui.add_thread_note(self.db, "MATTER-SYNTH-0001", "BURNER", "Burner side question two.", AT)
        main = ui.add_thread_note(self.db, "MATTER-SYNTH-0001", "MAIN", "Main thread private note.", AT)
        self.assertEqual((first["count_in_thread"], main["count_in_thread"]), (1, 1))
        handoff = ui.build_burner_handoff(self.db, "MATTER-SYNTH-0001", {})
        self.assertEqual(handoff["status"], "READY")
        self.assertIs(handoff["ai_used"], False)
        self.assertIn("Burner side question one.", handoff["text"])
        self.assertIn("Burner side question two.", handoff["text"])
        self.assertNotIn("Main thread private note.", handoff["text"])
        self.assertIn("Main-thread notes are left out on purpose.", handoff["text"])
        self.assertEqual(handoff["tokens_estimate"], -(-len(handoff["text"]) // 4))
        self.assertEqual(handoff["left_out"], [])
        old = ui.add_thread_note(self.db, "MATTER-SYNTH-0002", "BURNER", "Older note. " + "x" * 2400, AT)
        new = ui.add_thread_note(self.db, "MATTER-SYNTH-0002", "BURNER", "Newer note. " + "y" * 100, AT)
        small = ui.build_burner_handoff(self.db, "MATTER-SYNTH-0002", {"max_tokens": 500})
        self.assertEqual(small["left_out"], [old["note_id"]])
        self.assertIn("Newer note.", small["text"])
        self.assertNotIn("Older note.", small["text"])
        self.assertLessEqual(small["tokens_estimate"], 500)
        self.assertGreater(new["note_id"], old["note_id"])
        ui.record_case_type(self.db, "MATTER-SYNTH-0001", "Small claims", AT)
        ui.record_case_type(self.db, "MATTER-SYNTH-0001", "Family", AT)
        ui.record_case_type(self.db, "MATTER-SYNTH-0002", "Small claims", AT)
        listing = ui.list_cases_by_type(self.db)
        shown = {group["case_type"]: [c["case_id"] for c in group["cases"]] for group in listing["types"]}
        self.assertEqual(shown, {"Family": ["MATTER-SYNTH-0001"], "Small claims": ["MATTER-SYNTH-0002"]})
        self.assertEqual([g["case_type"] for g in listing["types"]], ["Family", "Small claims"])
        self.assertEqual(listing["untyped"], [])
        _register(self.db, "MATTER-SYNTH-0003")
        self.assertEqual([c["case_id"] for c in ui.list_cases_by_type(self.db)["untyped"]], ["MATTER-SYNTH-0003"])

    def test_ui1_04_refuses_bad_notes_and_types(self) -> None:
        """Bad threads, notes, matters, types and settings are refused. Inputs: none. Outputs: none. Errors: none."""
        _register(self.db, "MATTER-SYNTH-0001")
        with self.assertRaisesRegex(ValueError, "^UI_BAD_THREAD"):
            ui.add_thread_note(self.db, "MATTER-SYNTH-0001", "SIDE", "text", AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_NOTE"):
            ui.add_thread_note(self.db, "MATTER-SYNTH-0001", "MAIN", "x" * 4001, AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_NOTE"):
            ui.add_thread_note(self.db, "MATTER-SYNTH-0001", "MAIN", "  ", AT)
        with self.assertRaisesRegex(ValueError, "^UI_UNKNOWN_MATTER"):
            ui.add_thread_note(self.db, "MATTER-SYNTH-NONE", "MAIN", "text", AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_TIME"):
            ui.add_thread_note(self.db, "MATTER-SYNTH-0001", "MAIN", "text", "yesterday")
        with self.assertRaisesRegex(ValueError, "^UI_BAD_SETTINGS"):
            ui.build_burner_handoff(self.db, "MATTER-SYNTH-0001", {"max_tokens": 10})
        with self.assertRaisesRegex(ValueError, "^UI_BAD_SETTINGS"):
            ui.build_burner_handoff(self.db, "MATTER-SYNTH-0001", {"max_tokens": True})
        with self.assertRaisesRegex(ValueError, "^UI_BAD_SETTINGS"):
            ui.build_burner_handoff(self.db, "MATTER-SYNTH-0001", {"colour": 1})
        with self.assertRaisesRegex(ValueError, "^UI_UNKNOWN_MATTER"):
            ui.build_burner_handoff(self.db, "MATTER-SYNTH-NONE", {})
        with self.assertRaisesRegex(ValueError, "^UI_BAD_TYPE"):
            ui.record_case_type(self.db, "MATTER-SYNTH-0001", "", AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_TYPE"):
            ui.record_case_type(self.db, "MATTER-SYNTH-0001", "t" * 41, AT)
        for number in range(1, 12):
            _register(self.db, f"MATTER-SYNTH-{number + 10:04d}")
        for number in range(1, 11):
            ui.record_case_type(self.db, f"MATTER-SYNTH-{number + 10:04d}", f"Type {number}", AT)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_TYPE"):
            ui.record_case_type(self.db, "MATTER-SYNTH-0021", "Type 11", AT)
        ui.record_case_type(self.db, "MATTER-SYNTH-0021", "Type 1", AT)

    def test_ui1_05_server_answers_on_loopback(self) -> None:
        """The real server answers on 127.0.0.1. Inputs: none. Outputs: none. Errors: none."""
        _copy_page(self.temp.name)
        _register(self.db, "MATTER-SYNTH-0001")
        config = _config(self.temp.name, port=0)
        ready = threading.Event()
        thread = threading.Thread(target=ui.run_legal_server, args=(config, "127.0.0.1", 0, ready), daemon=True)
        thread.start()
        self.assertTrue(ready.wait(10))
        port = ready.server_port
        try:
            self.assertEqual(config["port"], port)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/")
            reply = conn.getresponse()
            page = reply.read().decode("utf-8")
            self.assertEqual(reply.status, 200)
            self.assertIn("Legal workspace", page)
            self.assertIn("default-src 'self'", reply.getheader("Content-Security-Policy"))
            conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/legal/screens")
            screens = json.loads(conn.getresponse().read())["screens"]
            self.assertEqual([s["screen_id"] for s in screens], ["route", "creator", "forms", "guide", "review"])
            conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            body = json.dumps({"case_id": "MATTER-SYNTH-0001", "thread": "MAIN", "text": "A made-up note.", "at": AT})
            conn.request("POST", "/api/legal/app/notes", body, {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
            reply = conn.getresponse()
            self.assertEqual(reply.status, 200)
            self.assertEqual(json.loads(reply.read())["count_in_thread"], 1)
            conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("POST", "/api/legal/app/notes", body, {"Content-Type": "application/json", "Origin": "https://evil.example"})
            self.assertEqual(conn.getresponse().status, 403)
            conn.close()
        finally:
            ready.server.shutdown()
            thread.join(10)

    def test_ui1_05_refuses_public_host_and_bad_config(self) -> None:
        """Public hosts, bad ports and bad configs are refused before any socket opens. Inputs: none. Outputs: none. Errors: none."""
        config = _config(self.temp.name)
        with self.assertRaisesRegex(ValueError, "^UI_HOST_REFUSED"):
            ui.run_legal_server(config, "0.0.0.0", 0)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_PORT"):
            ui.run_legal_server(config, "127.0.0.1", 70000)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_PORT"):
            ui.run_legal_server(config, "127.0.0.1", True)
        with self.assertRaisesRegex(ValueError, "^UI_BAD_CONFIG"):
            ui.run_legal_server({"db_path": config["db_path"]}, "127.0.0.1", 0)
        handlers = ui.build_screen_handlers()
        plan_ids = {screen["screen_id"] for screen in ui.SCREEN_PLAN}
        self.assertTrue(set(handlers) <= plan_ids)
        self.assertTrue(all(callable(handler) for handler in handlers.values()))


class UclrcdeBatchUI2DraftTests(unittest.TestCase):
    """Synthetic checks for the five-tab entry point."""

    @classmethod
    def setUpClass(cls) -> None:
        """Inputs: class. Outputs: canary. Errors: none."""
        print("Canary check: COLLECT -> Prepare -> Ask -> Steps -> Tools")

    def setUp(self) -> None:
        """Inputs: none. Outputs: temporary matter. Errors: setup failure."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = _config(temp.name, ui_dir=str(UI_FOLDER))
        self.case = "MATTER-SYNTH-0001"
        self.db = self.config["db_path"]
        _register(self.db, self.case)

    def _call(self, op: str, status: int = 200, **fields) -> dict:
        data = {"case_id": self.case, "op": op, **fields}
        reply = ui.handle_legal_request(self.config, _request("POST", "/api/legal/app/workspace", data))
        self.assertEqual(reply["http_status"], status, reply)
        result = json.loads(reply["body"])
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)
        return result

    def test_1_collect_first_and_manifest_scope(self) -> None:
        """Inputs: page URLs. Outputs: order and scope checks. Errors: assertion failure."""
        import re
        from urllib.parse import urljoin
        page = ui.handle_legal_request(self.config, _request(path="/app2.html"))["body"].decode()
        self.assertEqual(re.findall(r'<section id="(\w+)"', page), ["Collect", "Prepare", "Ask", "Steps", "Tools"])
        self.assertIn('<section id="Collect">', page)
        self.assertIn('<button aria-current="page">Collect</button>', page)
        self.assertIn(core.LEGAL_INFORMATION_NOTICE, page)
        manifest = json.loads(ui.handle_legal_request(self.config, _request(path="/manifest.webmanifest"))["body"])
        base = "http://127.0.0.1/manifest.webmanifest"
        self.assertTrue(urljoin(base, manifest["start_url"]).startswith(urljoin(base, manifest["scope"])))
        self.assertEqual(ui.handle_legal_request(self.config, _request(path="/app2.py"))["http_status"], 404)

    def test_2_sort_prepare_preview_and_stale_refusal(self) -> None:
        """Inputs: notes and locked text. Outputs: readiness and exact quotes. Errors: assertion failure."""
        at = "2026-12-19T00:00:00Z"
        core.ingest_and_lock_legal_source_document(self.db, self.case, "DOC-SYNTH-1", "Synthetic source",
                                                   "The blue folder is closed.", "PUBLIC_LAW")
        for text in ("The box is green.", "Where is the box?"):
            ui.add_thread_note(self.db, self.case, "BURNER", text, at)
        notes = self._call("collect")["items"]
        self._call("sort", 400, note=notes[0]["id"], choice="INVALID")
        self._call("sort", note=notes[0]["id"], choice="NEW_FACT")
        self.assertFalse(self._call("prepare")["ready"])
        self._call("preview", 400)
        self._call("sort", note=notes[1]["id"], choice="QUESTION")
        prepared = self._call("prepare")
        self.assertTrue(prepared["ready"])
        args = dict(revision=prepared["revision"], question="What colour is the folder?", phrases=["blue folder"])
        result = self._call("preview", **args)
        self.assertTrue(result["preview"].endswith(args["question"]))
        self.assertIn("The box is green.", result["preview"])
        self.assertNotIn("Where is the box?", result["preview"])
        self.assertIn("blue folder", result["passages"][0]["snippet"])
        self._call("check", 400, **args, preview="changed", reply="{}")
        self.assertNotEqual(self._call("check", **args, preview=result["preview"], reply="{}")["status"], "READY")
        ui.add_thread_note(self.db, self.case, "BURNER", "More coming.", at)
        self._call("preview", 400, **args)

    def test_3_deadlines_and_registration(self) -> None:
        """Inputs: assets and malformed commands. Outputs: safety checks. Errors: assertion failure."""
        script = _page_texts()["app2.js"]
        self.assertIn('if (op === "days" || op === "deadline") form.append(node("p", "You are responsible for your own dates"))', script)
        self.assertIn('el("ready").disabled = !result.ready', script)
        self.assertIn("window.uclrcdeScreens", script)
        for screen in ui.SCREEN_PLAN:
            source = (UI_FOLDER / screen["script"]).read_text(encoding="utf-8")
            self.assertIn('register("' + screen["screen_id"] + '"', source)
        self.assertEqual(ui._check_script("app2.js", script), [])
        self.assertTrue(ui._check_script("app2.js", script + "\nnode.innerHTML = '';"))
        self._call("unknown", 400)
        self.assertEqual(self._call("cite", text="A blue folder")["citations"], [])
        self._call("law", 400)


    def test_4_clean_copy_includes_only_regular_guide(self) -> None:
        """Inputs: temporary program. Outputs: guide inclusion checks. Errors: assertion failure."""
        import shutil
        import uclrcde_source_registry as registry

        repo = Path(self.db).parents[1] / "program"
        for member in registry._clean_copy_members(UI_FOLDER.parent):
            target = repo / member.relative_to(UI_FOLDER.parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(member, target)
        guide = repo / "code" / "local-review" / "SKILL.md"
        self.assertIn(guide, registry._clean_copy_members(repo))
        guide.unlink()
        with self.assertRaises(ValueError):
            registry._clean_copy_members(repo)


class UclrcdeBatchB25IntakeTests(unittest.TestCase):
    """B25 job 2 (apccs #598): add a law as a lesson, and add a paper. Made-up data only."""

    CASE = "MATTER-SYNTH-0001"
    RULE_TEXT = "Synthetic Orchard Charter\n1\nStore a lantern beside the synthetic orchard."
    BC_URL = "https://www.bclaws.gov.bc.ca/civix/document/id/complete/synthetic-index/synthetic-doc-0"
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    @classmethod
    def setUpClass(cls):
        print("Canary check: B25 intake -> originals first, paste checked word by word", flush=True)

    def setUp(self):
        import uclrcde_intake as intake

        self.intake = intake
        scratch = tempfile.TemporaryDirectory(prefix="uclrcde_b25_intake_")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = str(self.root / "synthetic.db")
        self.workspace = self.root / "workspace"
        core.init_uclrcde_db_and_register_matter(self.db, self.CASE, "Jane Roe made-up matter", "BC", "Small Claims", "APPLICANT")

    # -- helpers ---------------------------------------------------------
    def lock_bc(self, text=None):
        import uclrcde_sources as sources

        core.ingest_and_lock_legal_source_document(self.db, self.CASE, "BC-SYNTH-1", "Made-Up Orchard Act",
                                                   text or self.RULE_TEXT, "PUBLIC_LAW")
        sources._ensure_tables(self.db)
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license, "
                    "license_layers, noncommercial, label, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("BC-SYNTH-1", "[RSBC 2099] c. 999", "LEGISLATION-BC", self.BC_URL, "Made-up terms",
                     "{}", 0, "Unofficial copy (made-up)", "2026-12-25T00:00:00+00:00"))
        finally:
            conn.close()
        return "BC-SYNTH-1"

    def finish(self, doc_id, **changes):
        args = dict(rule_name="Made-Up Orchard Act", rule_number="1", source_url=self.BC_URL,
                    paste_text=self.RULE_TEXT, paste_date_line="2026-11-29",
                    official_date_line="2026-11-29", fetched_on="2026-12-25", today="2026-12-25")
        args.update(changes)
        return self.intake.finish_law_lesson(self.db, self.CASE, doc_id, **args)

    def docx_bytes(self, document_xml, extra=None):
        import io as _io
        import zipfile as _zip

        buffer = _io.BytesIO()
        with _zip.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", document_xml)
            for name, payload in (extra or {}).items():
                archive.writestr(name, payload)
        return buffer.getvalue()

    # -- Part A: the lesson ----------------------------------------------
    def test_598_lesson_plan_frames_bc_laws_and_opens_refusers_beside(self):
        plan = self.intake.lesson_for_url(self.BC_URL)
        self.assertTrue(plan["framed"])
        self.assertFalse(plan["open_beside"])
        self.assertEqual(len(plan["steps"]), 6)
        for url in ("https://laws-lois.justice.gc.ca/eng/acts/x", "https://www.canlii.org/en/bc/",
                    "https://www2.gov.bc.ca/gov/content/x"):
            plan = self.intake.lesson_for_url(url)
            self.assertFalse(plan["framed"], url)
            self.assertTrue(plan["open_beside"], url)
        with self.assertRaises(ValueError):
            self.intake.lesson_for_url("http://www.bclaws.gov.bc.ca/x")

    def test_598_exact_paste_passes_through_bc_laws_lookup(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import urlsplit
        from unittest import mock

        import uclrcde_source_registry as registry

        responses = {"/civix/document/id/complete/synthetic-index/synthetic-doc-0/xml": (200, b"""
          <act:act xmlns:act="http://www.gov.bc.ca/2013/legislation/act"
                   xmlns:bcl="http://www.gov.bc.ca/2013/bclegislation">
            <act:title>Synthetic Orchard Charter</act:title>
            <act:content><bcl:section><bcl:num>1</bcl:num>
              <bcl:text>Store a <bcl:term>lantern</bcl:term> beside the synthetic orchard.</bcl:text>
            </bcl:section></act:content>
          </act:act>""", {})}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                status, body, headers = responses.get(urlsplit(self.path).path, (404, b"", {}))
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        base_url = f"http://127.0.0.1:{server.server_port}"
        seed = Path(__file__).parent / "uclrcde_sources_seed.json"
        registry.load_seed_sources(self.db, seed, "Example Writer")
        entry = next(e for e in registry._registry_entries(self.db) if e["source_id"] == "bc-laws")
        registry.register_source(self.db, {**entry, "base_url": base_url.replace("http:", "https:")}, "Example Writer")
        now = [1767225600.0]
        with mock.patch.object(registry, "_VAULTS", set()), mock.patch.object(registry, "_OPENED_REGISTRIES", set()), \
                mock.patch.object(registry, "_RATE_STATE", {}):
            result = self.intake.add_law_lesson(
                self.db, self.CASE, rule_name="Synthetic Orchard Charter", rule_number="1",
                source_url=self.BC_URL, paste_text=self.RULE_TEXT, paste_date_line="2026-11-29",
                official_date_line="2026-11-29", fetched_on="2026-12-25", today="2026-12-25",
                approved_by_person=True, base_url=base_url, clock=lambda: now[0],
                sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
                document=("synthetic-index", "synthetic-doc-0"), in_force_from="2026-01-01")
        self.assertEqual(result["status"], "MATCH", result)
        self.assertEqual(result["date_line"], "2026-11-29")
        self.assertEqual(result["in_force_dates"]["in_force_from"], "2026-01-01")
        import uclrcde_oracle as oracle

        self.assertEqual(oracle.latest_bc_law_currency(self.db, result["doc_id"])["current_to"], "2026-11-29")

    def test_598_one_changed_word_is_named(self):
        doc_id = self.lock_bc()
        changed = self.RULE_TEXT.replace("lantern", "candle")
        result = self.finish(doc_id, paste_text=changed)
        self.assertEqual(result["status"], "MISMATCH")
        self.assertEqual(result["first_different_word"], "candle")
        self.assertEqual(result["official_word"], "lantern")

    def test_598_twin_rule_with_same_heading_is_named(self):
        doc_id = self.lock_bc()
        twin_text = "Synthetic Orchard Charter\n2\nKeep a lantern beside the synthetic orchard."
        result = self.finish(doc_id, paste_text=twin_text, heading="Keeping lanterns",
                             twin={"rule_name": "Made-Up Orchard Act", "rule_number": "2",
                                   "heading": "Keeping lanterns", "text": twin_text})
        self.assertEqual(result["status"], "TWIN_RULE")
        self.assertEqual(result["pasted_rule"]["rule_number"], "2")
        self.assertEqual(result["wanted_rule"]["rule_number"], "1")
        self.assertIn("2", result["line"])
        self.assertIn("1", result["line"])

    def test_598_old_date_line_is_refused_with_current_page(self):
        doc_id = self.lock_bc()
        result = self.finish(doc_id, paste_date_line="2025-01-01")
        self.assertEqual(result["status"], "OLD_DATE_LINE")
        self.assertEqual(result["current_page"], self.BC_URL)
        self.assertEqual(result["current_date_line"], "2026-11-29")

    def test_598_no_internet_saves_not_checked_and_never_verifies_itself(self):
        result = self.intake.add_law_lesson(
            self.db, self.CASE, rule_name="Made-Up Orchard Act", rule_number="1", source_url=self.BC_URL,
            paste_text=self.RULE_TEXT, paste_date_line="2026-11-29", official_date_line="2026-11-29",
            fetched_on="2026-12-25", today="2026-12-25", online=False)
        self.assertEqual(result["status"], "NOT CHECKED")
        lessons = self.intake.list_law_lessons(self.db, self.CASE)
        self.assertEqual([row["status"] for row in lessons], ["NOT CHECKED"])
        conn = core.open_uclrcde_db(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0], 0)
        finally:
            conn.close()

    def test_598_ask_a_question_that_quotes_the_saved_rule_and_get_a_packet(self):
        doc_id = self.lock_bc()
        self.assertEqual(self.finish(doc_id)["status"], "MATCH")
        ask = lambda op, **data: ui._workspace({"db_path": self.db}, {"op": op, "case_id": self.CASE, **data})
        prepared = ask("prepare")
        self.assertTrue(prepared["ready"], prepared)
        result = ask("preview", revision=prepared["revision"], question="Where do I store a lantern?",
                     phrases=["lantern beside the synthetic orchard"])
        self.assertIn("Store a lantern beside the synthetic orchard.", result["preview"])
        self.assertEqual(result["passages"][0]["doc_id"], doc_id)

    # -- Part B: papers ----------------------------------------------------
    def test_598_five_mb_file_comes_back_byte_for_byte(self):
        data = (b"Made-up paper words from Jane Roe. " * 150000)[:5 * 1024 * 1024]
        self.assertEqual(len(data), 5 * 1024 * 1024)
        result = self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "big letter.txt", data,
                                             "Jane Roe", "by hand", "2026-12-25T00:00:00+00:00", "big letter")
        stored = self.workspace / "originals" / result["sha256"]
        self.assertEqual(stored.read_bytes(), data)
        self.assertTrue(self.intake.verify_original(self.workspace, result["sha256"]))

    def test_598_changed_original_is_noticed(self):
        import os
        import stat as _stat

        result = self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "note.txt",
                                             b"Original made-up words.", "", "", "", "note")
        stored = self.workspace / "originals" / result["sha256"]
        os.chmod(stored, _stat.S_IRWXU)
        stored.write_bytes(b"Changed made-up words!")
        self.assertFalse(self.intake.verify_original(self.workspace, result["sha256"]))
        self.assertEqual(self.intake.verify_all_originals(self.db, self.CASE, self.workspace)[0]["unchanged"], False)

    def test_598_renamed_program_is_refused(self):
        with self.assertRaises(ValueError):
            self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "letter.txt",
                                        b"MZ" + b"\x00" * 64, "", "", "", "letter")
        with self.assertRaises(ValueError):
            self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "tool.exe",
                                        b"plain words", "", "", "", "tool")
        self.assertEqual(self.intake.paper_counts(self.db, self.CASE)["stored"], 0)
        self.assertEqual(list((self.workspace / "originals").iterdir()), [])

    def test_598_same_file_twice_one_copy_two_arrival_records(self):
        data = b"The same made-up letter, twice."
        first = self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "letter.txt", data,
                                            "Jane Roe", "by hand", "2026-12-25T00:00:00+00:00", "letter from the landlord")
        second = self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "letter.txt", data,
                                             "John Doe", "by email", "2026-12-25T01:00:00+00:00", "letter from the landlord")
        self.assertEqual(second["status"], "DUPLICATE")
        self.assertEqual(first["paper_id"], second["paper_id"])
        self.assertEqual(len(list((self.workspace / "originals").iterdir())), 1)
        counts = self.intake.paper_counts(self.db, self.CASE)
        self.assertEqual((counts["received"], counts["stored"]), (2, 1))
        papers = self.intake.list_papers(self.db, self.CASE)
        self.assertEqual(papers[0]["plain_name"], "Paper 1: letter from the landlord")

    def test_598_word_footnote_and_tracked_deletion_are_found(self):
        w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        document = (f"<w:document {w}><w:body><w:p><w:r><w:t>Keep the made-up fence.</w:t></w:r>"
                    f"<w:del><w:r><w:delText>Remove the made-up gate.</w:delText></w:r></w:del></w:p></w:body></w:document>")
        footnotes = (f"<w:footnotes {w}><w:footnote w:id=\"1\"><w:p><w:r><w:t>A made-up footnote about the fence.</w:t></w:r></w:p>"
                     f"</w:footnote></w:footnotes>")
        data = self.docx_bytes(document, {"word/footnotes.xml": footnotes})
        result = self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "letter.docx", data,
                                             "", "", "", "letter")
        self.assertEqual(result["status"], "READ")
        conn = core.open_uclrcde_db(self.db)
        try:
            text = conn.execute("SELECT raw_text FROM source_documents WHERE doc_id = ?", (result["doc_id"],)).fetchone()[0]
        finally:
            conn.close()
        self.assertIn("[footnote: A made-up footnote about the fence.]", text)
        self.assertIn("[tracked deletion: Remove the made-up gate.]", text)

    def test_598_pdf_says_not_read_yet_then_typed_words_are_locked(self):
        result = self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "order.pdf",
                                             b"%PDF-1.4 made-up order bytes", "", "", "", "court order")
        self.assertEqual(result["status"], "NOT_READ")
        self.assertIn("Not read yet", result["line"])
        self.assertEqual(self.intake.paper_counts(self.db, self.CASE)["not_read_yet"], 1)
        typed = self.intake.add_typed_words(self.db, self.CASE, result["paper_id"],
                                            "The made-up order says file by Friday.", 2)
        self.assertEqual(typed["status"], "READ")
        self.assertEqual(self.intake.paper_counts(self.db, self.CASE)["not_read_yet"], 0)
        with self.assertRaises(ValueError):
            self.intake.add_typed_words(self.db, self.CASE, result["paper_id"], "words", 0)

    def test_598_archive_inside_archive_and_huge_word_unpack_are_refused(self):
        import io as _io
        import zipfile as _zip

        buffer = _io.BytesIO()
        with _zip.ZipFile(buffer, "w") as archive:
            archive.writestr("inner.zip", b"PK\x03\x04 made-up inner archive")
        with self.assertRaises(ValueError):
            self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "papers.zip", buffer.getvalue(),
                                        "", "", "", "papers")
        big = self.docx_bytes("<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"/>",
                              {"word/big.bin": b"\x00" * 0})
        # A deflated run of zeros unpacks far past 100 MB while staying small on the wire.
        buffer = _io.BytesIO()
        with _zip.ZipFile(buffer, "w", compression=_zip.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"/>")
            archive.writestr("word/media.bin", b"\x00" * (101 * 1024 * 1024))
        del big
        with self.assertRaises(ValueError):
            self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "huge.docx", buffer.getvalue(),
                                        "", "", "", "huge")

    def test_598_email_attachment_becomes_its_own_linked_paper(self):
        from email.message import EmailMessage

        message = EmailMessage()
        message["From"] = "person@example.com"
        message["To"] = "person@example.com"
        message["Subject"] = "Made-up letter"
        message.set_content("See the attached made-up letter.")
        message.add_attachment(b"The attached made-up words.", maintype="text", subtype="plain", filename="attached.txt")
        result = self.intake.add_paper_bytes(self.db, self.CASE, self.workspace, "message.eml",
                                             message.as_bytes(), "", "", "", "email from the landlord")
        self.assertEqual(result["status"], "READ")
        self.assertEqual(len(result["attachments"]), 1)
        papers = self.intake.list_papers(self.db, self.CASE)
        attached = [p for p in papers if p["message_paper_id"] == result["paper_id"]]
        self.assertEqual(len(attached), 1)
        self.assertTrue(attached[0]["plain_name"].startswith("Paper 2: "))

    def test_598_upload_address_streams_a_file_over_the_normal_door_cap(self):
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": PORT, "workspace_dir": str(self.workspace)}
        data = (b"Uploaded made-up words. " * 5000)
        self.assertGreater(len(data), ui.MAX_BODY_BYTES)
        request = {"method": "POST", "path": "/api/legal/app/upload", "body": data, "client_ip": "127.0.0.1",
                   "headers": {"Host": f"127.0.0.1:{PORT}", "X-Case-Id": self.CASE,
                               "X-File-Name": "upload.txt", "X-Plain-Title": "uploaded letter"}}
        reply = ui.handle_legal_request(config, request)
        self.assertEqual(reply["http_status"], 200, reply)
        result = json.loads(reply["body"])
        self.assertEqual(result["counts"]["stored"], 1)
        stored = self.workspace / "originals" / result["sha256"]
        self.assertEqual(stored.read_bytes(), data)
        refused = ui.handle_legal_request(config, {**request, "headers": {**request["headers"], "Host": "example.com"}})
        self.assertEqual(refused["http_status"], 403)
        refused = ui.handle_legal_request(config, {**request, "method": "GET"})
        self.assertEqual(refused["http_status"], 405)

    def test_598_collect_page_has_the_lesson_and_paper_controls(self):
        page = (UI_FOLDER / "app2.html").read_text(encoding="utf-8")
        for needle in ('id="lesson-frame"', 'id="lesson-paste"', 'id="paper-file"', 'id="paper-add"',
                       "Add a paper", 'id="paper-paste"'):
            self.assertIn(needle, page)
        script = (UI_FOLDER / "app2.js").read_text(encoding="utf-8")
        for needle in ("law_lesson_plan", "law_lesson", "add_paper_text", "/api/legal/app/upload"):
            self.assertIn(needle, script)


class UclrcdeBatchB25ConnectATests(unittest.TestCase):
    """B25 job 5a (apccs #601): passage search, evidence links, document cards,
    custody compare and the scanned-page check, wired to the page. Made-up data only."""

    CASE = "MATTER-SYNTH-0001"
    OTHER = "MATTER-SYNTH-0002"
    DOC1 = "The lantern stood beside the made-up orchard gate.\n\nThe notice arrived on 2026-11-03."
    DOC2 = "A second made-up paper about the orchard gate.\n\nThe fence was not fixed."
    CARD = {"doc_type": "letter", "court": "Made-Up Registry", "jurisdiction": "BC",
            "author_or_deponent": "Jane Roe", "date_received": "2026-01-05", "source": "me",
            "text_status": "typed", "pages": 1}

    @classmethod
    def setUpClass(cls):
        print("Canary check: B25 connect A -> papers linked, searched, compared", flush=True)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_5a_")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.db = str(root / "synthetic.db")
        self.config = {"db_path": self.db, "ui_dir": str(Path(__file__).resolve().parents[1] / "ui"),
                       "port": PORT, "workspace_dir": str(root / "workspace")}
        core.init_uclrcde_db_and_register_matter(self.db, self.CASE, "Made-up orchard case", "BC", "Small Claims", "APPLICANT")
        core.init_uclrcde_db_and_register_matter(self.db, self.OTHER, "Made-up other case", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, self.CASE, "DOC-SYNTH-1", "Made-up letter", self.DOC1, "OWN_CASE")
        core.ingest_and_lock_legal_source_document(self.db, self.CASE, "DOC-SYNTH-2", "Made-up reply", self.DOC2, "OWN_CASE")
        core.ingest_and_lock_legal_source_document(self.db, self.OTHER, "DOC-SYNTH-9", "Made-up other paper",
                                                   "The other case mentions a lantern too.", "OWN_CASE")

    def page(self, data, case=None):
        body = {"case_id": case or self.CASE, **data}
        reply = ui.handle_legal_request(self.config, _request("POST", "/api/legal/app/workspace", body))
        return reply["http_status"], json.loads(reply["body"])

    def test_601a_paper_is_indexed_when_added_and_search_finds_it(self):
        status, added = self.page({"op": "add_paper_text", "text": "A paper about a purple wheelbarrow.",
                                   "title": "wheelbarrow note", "filename": "wheelbarrow.txt"})
        self.assertEqual(status, 200, added)
        self.assertEqual(added["passage_index"]["status"], "INDEXED", added)
        status, found = self.page({"op": "passage_search", "query": "purple wheelbarrow"})
        self.assertEqual(status, 200, found)
        self.assertEqual([hit["doc_id"] for hit in found["results"]], [added["doc_id"]])
        status, bad = self.page({"op": "passage_search", "query": "  "})
        self.assertEqual(status, 400, bad)

    def test_601a_uploaded_paper_is_indexed_when_added(self):
        reply = ui.handle_legal_request(self.config, _request(
            "POST", "/api/legal/app/upload", b"A paper about a silver trowel.",
            **{"X-Case-Id": self.CASE, "X-File-Name": "trowel.txt", "X-Plain-Title": "trowel note"}))
        self.assertEqual(reply["http_status"], 200, reply["body"])
        added = json.loads(reply["body"])
        self.assertEqual(added["passage_index"]["status"], "INDEXED", added)
        status, found = self.page({"op": "passage_search", "query": "silver trowel"})
        self.assertEqual([hit["doc_id"] for hit in found["results"]], [added["doc_id"]])

    def test_601a_search_never_shows_another_cases_paper(self):
        self.page({"op": "add_paper_text", "text": "A paper about a purple wheelbarrow.",
                   "title": "wheelbarrow note", "filename": "wheelbarrow.txt"})
        status, found = self.page({"op": "passage_search", "query": "lantern"}, case=self.OTHER)
        self.assertEqual(status, 200, found)
        self.assertEqual(found["results"], [])
        status, found = self.page({"op": "passage_search", "query": "wheelbarrow"}, case=self.OTHER)
        self.assertEqual(found["results"], [])

    def test_601a_link_two_papers_with_a_reason(self):
        status, linked = self.page({"op": "paper_link", "from_doc_id": "DOC-SYNTH-1", "to_doc_id": "DOC-SYNTH-2",
                                    "link_type": "supports_point", "quote": "The lantern stood beside the made-up orchard gate."})
        self.assertEqual(status, 200, linked)
        self.assertEqual(linked["link_status"], "UNVERIFIED")
        status, listing = self.page({"op": "paper_links", "doc_id": "DOC-SYNTH-1"})
        self.assertEqual([link["to_ref"] for link in listing["links"]], ["DOC-SYNTH-2"])
        self.assertTrue(listing["version"]["current"])
        status, bad = self.page({"op": "paper_link", "from_doc_id": "DOC-SYNTH-1", "to_doc_id": "DOC-SYNTH-2",
                                 "link_type": "supports_point", "quote": "Words that are not in the paper."})
        self.assertEqual(status, 400, bad)
        status, cross = self.page({"op": "paper_link", "from_doc_id": "DOC-SYNTH-1", "to_doc_id": "DOC-SYNTH-9",
                                   "link_type": "supports_point", "quote": "The lantern stood beside the made-up orchard gate."})
        self.assertEqual(status, 400, cross)

    def test_601a_amended_paper_shows_which_version_is_current(self):
        status, amended = self.page({"op": "paper_amend", "new_doc_id": "DOC-SYNTH-2", "prior_doc_id": "DOC-SYNTH-1",
                                     "initials": "JR", "confirmed_on": "2026-12-25", "card": self.CARD})
        self.assertEqual(status, 200, amended)
        self.assertEqual(amended["status"], "AMENDED")
        self.assertFalse(amended["version"]["current"])
        self.assertEqual(amended["version"]["replaced_by_doc_id"], "DOC-SYNTH-2")
        status, bad = self.page({"op": "paper_amend", "new_doc_id": "DOC-SYNTH-9", "prior_doc_id": "DOC-SYNTH-1",
                                 "initials": "JR", "confirmed_on": "2026-12-25", "card": self.CARD})
        self.assertEqual(status, 400, bad)

    def test_601a_card_and_custody_compare(self):
        status, card = self.page({"op": "paper_card", "doc_id": "DOC-SYNTH-1", "card": self.CARD})
        self.assertEqual(status, 200, card)
        self.assertEqual(card["status"], "SEALED")
        status, same = self.page({"op": "paper_custody", "doc_id": "DOC-SYNTH-1",
                                  "candidate_text": self.DOC1, "card": self.CARD})
        self.assertEqual(same["status"], "CUSTODY_OK", same)
        status, changed = self.page({"op": "paper_custody", "doc_id": "DOC-SYNTH-1",
                                     "candidate_text": self.DOC1 + " One extra word.", "card": self.CARD})
        self.assertEqual(changed["status"], "CUSTODY_MISMATCH")
        status, bad = self.page({"op": "paper_card", "doc_id": "DOC-SYNTH-1", "card": {"doc_type": "letter"}})
        self.assertEqual(status, 400, bad)

    def test_601a_scanned_pages_flag_blank_and_say_weak_lines_wait(self):
        pages = [{"page_index": 1, "lines": [{"text": "Exhibit A", "confidence": None, "kind": "TEXT"}]},
                 {"page_index": 2, "lines": []}]
        status, checked = self.page({"op": "paper_scan_check", "pages": pages})
        self.assertEqual(status, 200, checked)
        self.assertEqual(checked["blank_pages"], [2])
        self.assertEqual(checked["scan_reader"], "NOT CHECKED")
        self.assertIn("no scan reader", checked["scan_note"])
        status, bad = self.page({"op": "paper_scan_check",
                                 "pages": [{"page_index": 5, "lines": []}]})
        self.assertEqual(status, 400, bad)




class UclrcdeBatchB25ConnectBTests(unittest.TestCase):
    """B25 job 5b (apccs #601): currency, deadline rules, conflicts, privacy,
    the spine, court routes, the backup check, the owner gate and the
    court-day load. Made-up data only."""

    CASE = "MATTER-SYNTH-0001"
    OTHER = "MATTER-SYNTH-0002"
    AT = "2026-12-25T09:00:00-08:00"
    AT2 = "2026-12-25T10:00:00-08:00"
    RULE_TEXT = "A defendant must file a reply within 14 days after being served."
    CARD = {"doc_type": "letter", "court": "Made-Up Registry", "jurisdiction": "BC",
            "author_or_deponent": "Jane Roe", "date_received": "2026-01-05", "source": "me",
            "text_status": "typed", "pages": 1}

    @classmethod
    def setUpClass(cls):
        print("Canary check: B25 connect B -> conflicts first, owners asked, nothing unchecked hidden", flush=True)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_5b_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = str(self.root / "synthetic.db")
        self.config = {"db_path": self.db, "ui_dir": str(Path(__file__).resolve().parents[1] / "ui"),
                       "port": PORT, "workspace_dir": str(self.root / "workspace")}
        core.init_uclrcde_db_and_register_matter(self.db, self.CASE, "Made-up orchard case", "BC", "Small Claims", "APPLICANT")
        core.init_uclrcde_db_and_register_matter(self.db, self.OTHER, "Made-up other case", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, self.CASE, "RULE-SYNTH-1", "Made-up rule",
                                                   self.RULE_TEXT, "PUBLIC_LAW")

    def page(self, data, case=None):
        reply = ui.handle_legal_request(self.config, _request("POST", "/api/legal/app/workspace",
                                                              {"case_id": case or self.CASE, **data}))
        return reply["http_status"], json.loads(reply["body"])

    def fact(self, text, date=""):
        return {"text": text, "event_date": date, "date_certainty": "exact" if date else "unknown",
                "source_ref": "", "parties": ["applicant"]}

    def test_601b_court_days_load_the_first_time_the_app_starts(self):
        import uclrcde_court_days as court_days

        status, started = self.page({"op": "startup_check"})
        self.assertEqual(status, 200, started)
        self.assertEqual(started["rows"], len(court_days.BC_COURT_DAY_ROWS))
        conn = core.open_uclrcde_db(self.db)
        try:
            count = conn.execute("SELECT COUNT(*) FROM cd_court_days WHERE jurisdiction = 'BC'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, started["rows"])

    def test_601b_law_currency_on_a_law(self):
        import uclrcde_oracle as oracle
        import uclrcde_sources as sources

        sources._ensure_tables(self.db)
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license, "
                    "license_layers, noncommercial, label, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("RULE-SYNTH-1", "[RSBC 2099] c. 999", "LEGISLATION-BC",
                     "https://www.bclaws.gov.bc.ca/civix/document/id/complete/synthetic", "Made-up terms",
                     "{}", 0, "Unofficial copy (made-up)", "2026-12-25T00:00:00+00:00"))
        finally:
            conn.close()
        oracle.record_bc_law_currency(self.db, "RULE-SYNTH-1", "2026-11-29",
                                      "https://www.bclaws.gov.bc.ca/civix/document/id/complete/synthetic", "JD", "2026-12-20")
        import datetime as _dt

        today = _dt.date.today().isoformat()
        status, found = self.page({"op": "law_currency", "doc_id": "RULE-SYNTH-1", "today": today})
        self.assertEqual(status, 200, found)
        self.assertEqual(found["current_to"], "2026-11-29")
        self.assertEqual(found["checked_on"], today)
        self.assertEqual(found["days_since_checked"], 0)
        core.ingest_and_lock_legal_source_document(self.db, self.CASE, "DOC-SYNTH-5", "Made-up paper",
                                                   "A made-up paper with no currency record.", "OWN_CASE")
        status, missing = self.page({"op": "law_currency", "doc_id": "DOC-SYNTH-5", "today": "2026-12-25"})
        self.assertEqual(missing["status"], "NOT_RECORDED")
        status, bad = self.page({"op": "law_currency", "doc_id": "DOC-SYNTH-NONE", "today": "2026-12-25"})
        self.assertEqual(status, 400, bad)

    def test_601b_deadline_rules_say_not_checked_until_a_lawyer_signs(self):
        entry = {"deadline_id": "DL-SYNTH-1", "kind": "reply", "forum": "Made-up Small Claims",
                 "rule_citation": "Made-up Rule 1", "doc_id": "RULE-SYNTH-1", "quote": self.RULE_TEXT,
                 "trigger": "service", "period_value": 14, "period_unit": "days", "counting_method": "calendar"}
        status, recorded = self.page({"op": "deadline_rule_record", "entry": entry, "written_by": "Jane Roe"})
        self.assertEqual(status, 200, recorded)
        self.assertEqual(recorded["status"], "NOT CHECKED")
        status, listing = self.page({"op": "deadline_rules"})
        self.assertEqual(listing["rules"][0]["status"], "NOT CHECKED")
        status, refused = self.page({"op": "deadline_rule_sign", "deadline_id": "DL-SYNTH-1", "version": 1,
                                     "signed_by": {"role": "clerk", "name": "Made-Up Clerk"}, "signed_on": "2026-12-25"})
        self.assertEqual(refused["status"], "REFUSED")
        status, signed = self.page({"op": "deadline_rule_sign", "deadline_id": "DL-SYNTH-1", "version": 1,
                                    "signed_by": {"role": "lawyer", "name": "Made-Up Lawyer"}, "signed_on": "2026-12-25"})
        self.assertEqual(signed["status"], "SIGNED")
        status, listing = self.page({"op": "deadline_rules"})
        self.assertEqual(listing["rules"][0]["status"], "SIGNED")
        bad_entry = {**entry, "deadline_id": "DL-SYNTH-2", "quote": "Words the document does not hold."}
        status, bad = self.page({"op": "deadline_rule_record", "entry": bad_entry, "written_by": "Jane Roe"})
        self.assertEqual(bad["status"], "REFUSED")

    def test_601b_conflicts_front_check_pairs_and_the_ready_gate(self):
        status, ready = self.page({"op": "collect"})
        self.assertTrue(ready["ready"], ready)
        status, intake = self.page({"op": "conflict_start", "questions": ["What happened?"]})
        intake_id = intake["intake_id"]
        self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                   "fact": self.fact("The notice arrived on 2026-11-03.", "2026-11-03")})
        status, added = self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                                   "fact": self.fact("The notice arrived on 2026-11-07.", "2026-11-07")})
        self.assertEqual([f["kind"] for f in added["flags"]], ["CONFLICT"], added)
        self.assertEqual(added["conflicts"][0]["side_a"]["text"], "The notice arrived on 2026-11-07.")
        self.assertEqual(added["conflicts"][0]["side_b"]["text"], "The notice arrived on 2026-11-03.")
        self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                   "fact": self.fact("The deposit was 500 dollars.")})
        status, added = self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                                   "fact": self.fact("The deposit was 800 dollars.")})
        self.assertEqual([f["kind"] for f in added["flags"]], ["CONFLICT"], added)
        self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                   "fact": self.fact("The fence was fixed.")})
        status, added = self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                                   "fact": self.fact("The fence was not fixed.")})
        self.assertEqual([f["kind"] for f in added["flags"]], ["POSSIBLE_CONTRADICTION"], added)
        self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                   "fact": self.fact("The gate was painted green.")})
        status, added = self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                                   "fact": self.fact("The gate was painted green.")})
        self.assertEqual([f["kind"] for f in added["flags"]], ["REPEAT"], added)
        status, listing = self.page({"op": "conflict_list", "intake_id": intake_id})
        self.assertEqual(sorted(c["kind"] for c in listing["conflicts"]),
                         ["CONFLICT", "CONFLICT", "POSSIBLE_CONTRADICTION"])
        status, blocked = self.page({"op": "collect"})
        self.assertFalse(blocked["ready"], blocked)
        self.assertIn("conflict", blocked["reason"])
        status, bad = self.page({"op": "conflict_mark", "conflict_id": listing["conflicts"][0]["conflict_id"],
                                 "mark": "winner", "marked_by": "Jane Roe"})
        self.assertEqual(status, 400, bad)
        for conflict in listing["conflicts"]:
            status, marked = self.page({"op": "conflict_mark", "conflict_id": conflict["conflict_id"],
                                        "mark": "explained", "marked_by": "Jane Roe"})
            self.assertEqual(status, 200, marked)
        status, ready = self.page({"op": "collect"})
        self.assertTrue(ready["ready"], ready)
        status, cross = self.page({"op": "conflict_add_fact", "intake_id": intake_id,
                                   "fact": self.fact("A fact from another case.")}, case=self.OTHER)
        self.assertEqual(status, 400, cross)

    def test_601b_privacy_release_and_redaction_before_copying(self):
        text = "Reach Jane Roe at person@example.com about the made-up file."
        status, checked = self.page({"op": "privacy_check", "text": text, "at": self.AT})
        self.assertEqual(status, 200, checked)
        self.assertFalse(checked["clean"])
        self.assertGreaterEqual(checked["counts"]["EMAIL"], 1)
        self.assertIn("found", checked["line"])
        status, released = self.page({"op": "privacy_release", "request_id": checked["request_id"],
                                      "text": text, "reviewed_by": "Jane Roe", "accept_findings": True, "at": self.AT2})
        self.assertTrue(released["allowed"], released)
        status, checked2 = self.page({"op": "privacy_check", "text": text, "at": self.AT})
        status, changed = self.page({"op": "privacy_release", "request_id": checked2["request_id"],
                                     "text": text + " More words.", "reviewed_by": "Jane Roe",
                                     "accept_findings": True, "at": self.AT2})
        self.assertFalse(changed["allowed"])
        status, redacted = self.page({"op": "privacy_redact", "text": text})
        self.assertNotIn("person@example.com", redacted["text"])
        self.assertEqual(redacted["replaced"]["EMAIL"], 1)
        status, bad = self.page({"op": "privacy_release", "request_id": 9999, "text": text,
                                 "reviewed_by": "Jane Roe", "accept_findings": True, "at": self.AT2})
        self.assertEqual(status, 400, bad)

    def test_601b_spine_timeline_rows_carry_quotes_and_summary_is_checked(self):
        quote = "The made-up fence was repaired on 2099-01-06."
        core.ingest_and_lock_legal_source_document(self.db, self.CASE, "DOC-SYNTH-1", "Made-up invoice",
                                                   quote, "OWN_CASE")
        status, thread = self.page({"op": "spine_add_thread", "thread_id": "TH-01",
                                    "kind": "issue", "title": "The made-up fence"})
        self.assertEqual(status, 200, thread)
        row = {"event_date": "2099-01-06", "date_certainty": "exact", "doc_date": "2099-01-06",
               "source_ref": "DOC-SYNTH-1 para 1", "verbatim_quote": quote, "doc_type": "email",
               "parties": ["respondent"], "threads": ["TH-01"], "significance": "Made-up repair.", "links": []}
        status, added = self.page({"op": "spine_add_row", "row": row})
        self.assertEqual(added["row_id"], "T-0001", added)
        status, view = self.page({"op": "spine_thread", "thread_id": "TH-01"})
        self.assertEqual(view["rows"][0]["verbatim_quote"], quote)
        status, good = self.page({"op": "spine_summary_check",
                                  "summary": "The fence was repaired. [THREAD TH-01 ROW T-0001]"})
        self.assertEqual(good["status"], "ACCEPTED", good)
        status, bad_summary = self.page({"op": "spine_summary_check",
                                         "summary": "The fence was repaired at some point."})
        self.assertEqual(bad_summary["status"], "REJECTED")
        self.assertIn("NO_TRACE", [r["kind"] for r in bad_summary["reasons"]])
        status, bad_row = self.page({"op": "spine_add_row", "row": {**row, "verbatim_quote": "Not in the document."}})
        self.assertEqual(status, 400, bad_row)

    def test_601b_load_a_court_route(self):
        import uclrcde_procedure as procedure

        map_json = json.dumps({
            "map_id": "MAP-SYNTH-ROUTE", "version": 1, "matter_type": "SYNTH-ROUTE", "jurisdiction": "BC",
            "title": "Made-up route", "written_by": "JD", "written_on": "2026-01-05",
            "reviewer": {"role": "lawyer", "signed_off_by": None, "signed_off_on": None},
            "steps": [{"step_id": "S1", "name": "Start of claim", "needs": [], "proof": "DOCUMENT"},
                      {"step_id": "S2", "name": "Reply filed", "needs": ["step:S1"], "proof": "NONE",
                       "deadline": {"counted_from": "S1", "court_days": 7, "rule_ref": "Made-up Rule 1"}}],
            "decision_tables": []})
        note = {"step_id": "S1", "phase": "BEGINNING", "explain": ["Short explanation.", "A longer explanation."],
                "file_what": "A made-up form.", "file_where": "The court registry.",
                "file_how": "Bring it in person.", "serve_methods": ["personal service"],
                "costs_and_penalties": [], "if_unfair": []}
        notes_json = json.dumps({"notes_id": "NOTES-SYNTH-1", "version": 1, "map_id": "MAP-SYNTH-ROUTE",
                                 "written_by": "JD", "written_on": "2026-11-19",
                                 "reviewer": {"signed_off_by": None, "signed_off_on": None},
                                 "steps": [note, {**note, "step_id": "S2", "phase": "MIDDLE", "serve_methods": []}]})
        entry = {"deadline_id": "DL-SYNTH-9", "kind": "reply", "forum": "Made-up Small Claims",
                 "rule_citation": "Made-up Rule 1", "doc_id": "RULE-SYNTH-1", "quote": self.RULE_TEXT,
                 "trigger": "service", "period_value": 14, "period_unit": "days", "counting_method": "calendar"}
        status, loaded = self.page({"op": "route_load", "map_json": map_json, "notes_json": notes_json,
                                    "deadline_rules": [{"entry": entry, "written_by": "Jane Roe"}]})
        self.assertEqual(status, 200, loaded)
        self.assertEqual(loaded["status"], "NOT CHECKED")
        self.assertEqual(loaded["map"]["status"], "RECORDED")
        self.assertEqual(loaded["deadline_rules"][0]["status"], "NOT CHECKED")
        core.ingest_and_lock_legal_source_document(self.db, self.CASE, "DOC-SYNTH-7", "Made-up claim",
                                                   "The claimant asks for payment of 500 dollars.", "OWN_CASE")
        proof = {"step_id": "S1", "document_doc_id": "DOC-SYNTH-7", "method": "personal service",
                 "served_on": "2026-12-25", "served_by": "JR", "recipient_role": "respondent"}
        status, served = self.page({"op": "route_service_proof", "map_id": "MAP-SYNTH-ROUTE",
                                    "proof": proof, "at": self.AT})
        self.assertEqual(status, 200, served)
        self.assertEqual(served["status"], "RECORDED")
        status, bad = self.page({"op": "route_load", "map_json": "{not json", "notes_json": None,
                                 "deadline_rules": []})
        self.assertEqual(status, 400, bad)

    def test_601b_backup_check_is_wired_and_its_button_state_is_honest(self):
        src = self.root / "originals"; src.mkdir()
        (src / "note.txt").write_text("made-up backup contents", encoding="utf-8")
        copy = self.root / "copy"; copy.mkdir()
        (copy / "note.txt").write_text("made-up backup contents", encoding="utf-8")
        settings = json.dumps({"places": [{"place": "phone", "kind": "device", "label": "This phone"},
                                          {"place": "usb", "kind": "removable", "label": "USB stick"}],
                               "copies_wanted": 2})
        status, recorded = self.page({"op": "backup_record", "place": "phone", "folder": str(src),
                                      "settings_json": settings, "at": self.AT})
        self.assertEqual(status, 200, recorded)
        status, checked = self.page({"op": "backup_test", "manifest_id": recorded["manifest_id"],
                                     "place": "phone", "copy_folder": str(copy),
                                     "settings_json": settings, "at": self.AT2})
        self.assertEqual(checked["result"], "PASS", checked)
        self.assertFalse(checked["button_live"])
        self.assertIn("job 6", checked["button_note"])
        (copy / "note.txt").write_text("changed contents", encoding="utf-8")
        status, failed = self.page({"op": "backup_test", "manifest_id": recorded["manifest_id"],
                                    "place": "phone", "copy_folder": str(copy),
                                    "settings_json": settings, "at": self.AT2})
        self.assertEqual(failed["result"], "FAIL")
        status, bad = self.page({"op": "backup_test", "manifest_id": 9999, "place": "phone",
                                 "copy_folder": str(copy), "settings_json": settings, "at": self.AT2})
        self.assertEqual(status, 400, bad)

    def test_601b_owner_recorded_when_a_case_starts_and_the_view_gate_asks(self):
        reply = ui.handle_legal_request(self.config, _request("POST", "/api/legal/app/cases/new", {
            "title": "Made-up gated case", "province": "BC", "court_level": "Small Claims",
            "role": "APPLICANT", "owner_person": "Jane Roe", "owner_at": self.AT}))
        self.assertEqual(reply["http_status"], 200, reply["body"])
        created = json.loads(reply["body"])
        self.assertEqual(created["owner"]["roles"], {"Jane Roe": "OWNER"})
        case = created["matter_id"]
        core.ingest_and_lock_legal_source_document(self.db, case, "DOC-SYNTH-3", "Made-up paper",
                                                   "A paper in the gated case.", "OWN_CASE")
        status, view = self.page({"op": "case_view", "person": "Jane Roe",
                                  "query": {"table": "source_documents", "columns": ["doc_id"],
                                            "where": {}, "limit": 10}, "at": self.AT2}, case=case)
        self.assertEqual(status, 200, view)
        self.assertEqual([row["doc_id"] for row in view["rows"]], ["DOC-SYNTH-3"])
        status, stranger = self.page({"op": "case_view", "person": "John Doe",
                                      "query": {"table": "source_documents", "columns": ["doc_id"],
                                                "where": {}, "limit": 10}, "at": self.AT2}, case=case)
        self.assertEqual(status, 400, stranger)
        status, unnamed = self.page({"op": "conflict_list", "intake_id": 1}, case=case)
        self.assertEqual(status, 400, unnamed)
        status, named = self.page({"op": "conflict_list", "intake_id": 1, "person": "Jane Roe"}, case=case)
        self.assertEqual(status, 200, named)




if __name__ == "__main__":
    unittest.main(verbosity=2)
