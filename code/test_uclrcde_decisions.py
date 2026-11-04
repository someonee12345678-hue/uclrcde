"""Offline tests for the privacy-gated UCLRCDE Gate 3 helper.

All data is synthetic. HTTP tests bind only to 127.0.0.1 and use stdlib.
Run from the code/ folder: python3 test_uclrcde_decisions.py
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uclrcde_decisions as decisions
from uclrcde_core import LEGAL_INFORMATION_NOTICE


class _LocalHandler(BaseHTTPRequestHandler):
    bad_tag = False
    unsafe_event_id = False

    def log_message(self, format, *args):
        return

    def _send(self, status, content_type, body):
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8"))
        if self.path == "/systemone":
            result = {"tag": "NOT_A_CONFIRMED_TAG" if self.bad_tag else "SUPPORTING", "probability": 0.82, "confidence": 0.74}
            self._send(200, "application/json", json.dumps(result))
            return
        if self.path == "/gradio_api/call/systemone":
            self.server.last_gradio_data = payload.get("data")
            event_id = "../unsafe" if self.unsafe_event_id else "synthetic-event-1"
            self._send(200, "application/json", json.dumps({"event_id": event_id}))
            return
        self._send(404, "application/json", "{}")

    def do_GET(self):
        if self.path == "/gradio_api/call/systemone/synthetic-event-1":
            result = [{"tag": "ONGOING", "probability": 0.91, "confidence": 0.85}]
            self._send(200, "text/event-stream", "event: complete\ndata: " + json.dumps(result) + "\n\n")
            return
        self._send(404, "text/plain", "missing")


class UclrcdeBatchHFLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _LocalHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_port}"
        print("Canary check: CASE = DEVICE -> anchor")
        print("Canary check: HF = ZeroGPU -> lantern")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_hfl_")
        self.ledger = Path(self.temp.name) / "state" / "decisions.jsonl"
        self.point = "Synthetic point: the sample document contains Synthetic quoted phrase."
        self.quote = "Synthetic quoted phrase"
        self.page = "Gate 2 page 4"
        _LocalHandler.bad_tag = False
        _LocalHandler.unsafe_event_id = False

    def tearDown(self):
        self.temp.cleanup()

    def test_HFL01_remote_decision_gate_has_safe_defaults_and_refuses_case_files(self):
        self.assertFalse(decisions.check_remote_decision_allowed(decisions.MADE_UP, {}))
        self.assertFalse(decisions.check_remote_decision_allowed(decisions.PUBLIC_LAW, None))
        self.assertFalse(decisions.check_remote_decision_allowed(decisions.CASE_FILE, {"remote_decisions_enabled": True}))
        self.assertTrue(decisions.check_remote_decision_allowed(decisions.MADE_UP, {"remote_decisions_enabled": True}))
        self.assertTrue(decisions.check_remote_decision_allowed(decisions.PUBLIC_LAW, {"remote_decisions_enabled": True}))
        for bad_kind in ("PRIVATE", None, 7):
            with self.subTest(kind=bad_kind), self.assertRaises(ValueError):
                decisions.check_remote_decision_allowed(bad_kind, {"remote_decisions_enabled": True})

    def test_HFL02_builds_one_draft_six_choice_question_and_rejects_bad_quotes_or_pages(self):
        request = decisions.build_gate3_tag_request(self.point, self.quote, self.page, decisions.MADE_UP)
        self.assertEqual(request["question"], "Choose exactly one Gate 3 tag. Do not add or apply a tag.")
        self.assertEqual([choice["tag"] for choice in request["choices"]], list(decisions.GATE3_TAGS))
        self.assertTrue(all("pending owner confirmation" in choice["draft_status"] for choice in request["choices"]))
        self.assertEqual(request["data_class"], "MADE_UP")
        with self.assertRaisesRegex(ValueError, "verbatim"):
            decisions.build_gate3_tag_request(self.point, "not in source", self.page, decisions.MADE_UP)
        for bad_page in ("", "   ", None):
            with self.subTest(page=bad_page), self.assertRaises(ValueError):
                decisions.build_gate3_tag_request(self.point, self.quote, bad_page, decisions.MADE_UP)
        with self.assertRaisesRegex(ValueError, "data_class"):
            decisions.build_gate3_tag_request(self.point, self.quote, self.page, "UNAPPROVED")

    def test_HFL03_stdlib_http_and_gradio_two_step_clients_work_with_localhost_only(self):
        http_result = decisions.systemone_http_request(
            self.endpoint + "/systemone", {"question": "Synthetic question"},
        )
        self.assertEqual(http_result["tag"], "SUPPORTING")
        gradio_result = decisions.gradio_space_systemone_call(
            self.endpoint, {"question": "Synthetic question"},
        )
        self.assertEqual(gradio_result[0]["tag"], "ONGOING")
        self.assertEqual(self.server.last_gradio_data, [{"question": "Synthetic question"}])
        with self.assertRaises(PermissionError):
            decisions.systemone_http_request(
                "https://synthetic.invalid/systemone", {}, data_class=decisions.MADE_UP,
            )
        with self.assertRaises(decisions.CaseFileForbiddenError):
            decisions.gradio_space_systemone_call(
                "https://synthetic.invalid", {}, data_class=decisions.CASE_FILE,
                settings={"remote_decisions_enabled": True},
            )
        with self.assertRaises(ValueError):
            decisions.systemone_http_request("file:///synthetic", {})
        _LocalHandler.unsafe_event_id = True
        with self.assertRaisesRegex(ValueError, "unsafe event id"):
            decisions.gradio_space_systemone_call(self.endpoint, {})

    def test_HFL04_suggestions_are_advisory_only_and_fail_to_human_owner(self):
        result = decisions.suggest_gate3_tag(
            self.point, self.quote, self.page, decisions.MADE_UP,
            provider="systemone_http", endpoint=self.endpoint + "/systemone", ledger_path=self.ledger,
        )
        self.assertEqual(result["tag"], "SUPPORTING")
        self.assertEqual(result["probability"], 0.82)
        self.assertEqual(result["confidence"], 0.74)
        self.assertEqual(result["quote"], self.quote)
        self.assertEqual(result["page"], self.page)
        self.assertEqual(result["provider"], "systemone_http")
        self.assertIs(result["needs_person_confirmation"], True)
        self.assertEqual(result["notice"], LEGAL_INFORMATION_NOTICE)
        _LocalHandler.bad_tag = True
        failed = decisions.suggest_gate3_tag(
            self.point, self.quote, self.page, decisions.MADE_UP,
            provider="systemone_http", endpoint=self.endpoint + "/systemone", ledger_path=self.ledger,
        )
        self.assertIsNone(failed["tag"])
        self.assertEqual(failed["provider"], "human_owner")
        self.assertIn("six confirmed choices", failed["reason"])
        offline = decisions.suggest_gate3_tag(
            self.point, self.quote, self.page, decisions.MADE_UP,
            provider="human_owner", ledger_path=self.ledger,
        )
        self.assertIsNone(offline["tag"])
        self.assertIn("Please choose a tag", offline["reason"])
        refused = decisions.suggest_gate3_tag(
            self.point, self.quote, self.page, decisions.CASE_FILE,
            provider="systemone_http", endpoint="https://synthetic.invalid", settings={"remote_decisions_enabled": True},
            ledger_path=self.ledger,
        )
        self.assertIsNone(refused["tag"])
        self.assertEqual(refused["provider"], "human_owner")
        self.assertIn("CASE_FILE", refused["reason"])
        self.assertTrue(all("notice" in row for row in (result, failed, offline, refused)))

    def test_HFL05_append_only_ledger_contains_hashes_only_and_audit_detects_policy_breach(self):
        first = decisions.suggest_gate3_tag(
            self.point, self.quote, self.page, decisions.MADE_UP,
            provider="human_owner", ledger_path=self.ledger,
        )
        original = self.ledger.read_text(encoding="utf-8")
        decisions.suggest_gate3_tag(
            self.point + " More synthetic context.", self.quote, self.page, decisions.PUBLIC_LAW,
            provider="human_owner", ledger_path=self.ledger,
        )
        appended = self.ledger.read_text(encoding="utf-8")
        self.assertTrue(appended.startswith(original))
        self.assertEqual(len(appended.splitlines()), 2)
        for raw in (self.point, self.quote, "Choose exactly one Gate 3 tag"):
            self.assertNotIn(raw, appended)
        entries = [json.loads(line) for line in appended.splitlines()]
        for entry in entries:
            for field in ("point_sha256", "quote_sha256", "question_sha256"):
                self.assertRegex(entry[field], r"^[0-9a-f]{64}$")
        self.assertEqual(entries[0]["point_sha256"], hashlib.sha256(self.point.encode()).hexdigest())
        audit = decisions.audit_decision_log(self.ledger)
        self.assertEqual(audit["case_file_off_device_count"], 0)
        self.assertTrue(audit["passed"])
        with self.ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"data_class": "CASE_FILE", "sent_off_device": True}) + "\n")
        audit = decisions.audit_decision_log(self.ledger)
        self.assertEqual(audit["case_file_off_device_count"], 1)
        self.assertFalse(audit["passed"])
        self.assertIsNone(first["tag"])


if __name__ == "__main__":
    unittest.main()
