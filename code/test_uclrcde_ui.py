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


if __name__ == "__main__":
    unittest.main(verbosity=2)
