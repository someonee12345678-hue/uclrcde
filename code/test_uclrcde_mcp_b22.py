"""Synthetic offline tests for B22 MCP (apccs #592).

Made-up data only, in a temporary database. No network. Run from code/ with
python3 test_uclrcde_mcp_b22.py.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import uclrcde_core as core
import uclrcde_mcp as mcp
import uclrcde_mcp_tools  # noqa: F401  (registers the B22 tools)

MATTER = "MATTER-SYNTH-0001"
RULE_ID = "RULE-SYNTH-1"
RULE_TEXT = (
    "Rule 1. A made-up party must file the made-up form within 7 days.\n"
    "Rule 2. The made-up registry keeps one copy of the made-up form.\n"
)
PRIVATE_ID = "DOC-PRIV-1"
PRIVATE_TEXT = "1. I am Jane Roe and this is a made-up private affidavit.\n2. I rented the made-up unit.\n"
NOW = datetime(2099, 1, 5, 12, 0, tzinfo=timezone.utc)
VERSION = "test-b22"


def rpc(method, params=None):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}


class UclrcdeB22McpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: MCP_B22 = GATE_FIRST -> gavel")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_mcpb22_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, RULE_ID, "Made-up Rules", RULE_TEXT, "PUBLIC_LAW")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, PRIVATE_ID, "Made-up affidavit", PRIVATE_TEXT, "OWN_CASE")
        self.token = mcp.create_mcp_token(self.db)
        self.auth = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        self.temp.cleanup()

    def http(self, method, params=None, headers=None, ip="203.0.113.9"):
        return mcp.handle_uclrcde_mcp_request(
            self.db, {"method": "POST", "path": "/mcp", "client_ip": ip, "transport": "http",
                      "body": rpc(method, params)},
            self.auth if headers is None else headers, VERSION, rate_state={}, now=NOW)

    def call(self, name, arguments, headers=None, ip="203.0.113.9"):
        return self.http("tools/call", {"name": name, "arguments": arguments}, headers, ip)

    # -- auth on every HTTP request --------------------------------------
    def test_no_auth_is_refused(self):
        reply = self.http("tools/list", headers={})
        self.assertEqual(reply["http_status"], 401)

    def test_wrong_auth_is_refused(self):
        reply = self.http("tools/list", headers={"Authorization": "Bearer wrong-token"})
        self.assertEqual(reply["http_status"], 401)

    def test_token_file_mode_is_600(self):
        mode = os.stat(mcp._b22_token_path(self.db)).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_loose_token_file_fails_closed(self):
        os.chmod(mcp._b22_token_path(self.db), 0o644)
        reply = self.http("tools/list")
        self.assertEqual(reply["http_status"], 401)

    # -- the local-trust fix ---------------------------------------------
    def test_loopback_address_alone_never_lists_case_memory(self):
        reply = self.http("tools/list", ip="127.0.0.1")
        names = [tool["name"] for tool in reply["body"]["result"]["tools"]]
        self.assertNotIn("case_memory", names)

    def test_simulated_proxy_cannot_call_case_memory(self):
        headers = {**self.auth, "x-uclrcde-local-token": self.token,
                   "X-Forwarded-For": "198.51.100.7"}
        reply = self.call("case_memory", {"case_id": MATTER}, headers=headers, ip="127.0.0.1")
        result = reply["body"]["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["status"], "REJECTED")

    def test_local_token_without_forwarding_unlocks_case_memory(self):
        headers = {**self.auth, "x-uclrcde-local-token": self.token}
        reply = self.http("tools/list", headers=headers, ip="127.0.0.1")
        names = [tool["name"] for tool in reply["body"]["result"]["tools"]]
        self.assertIn("case_memory", names)

    # -- the new tools -----------------------------------------------------
    def test_new_tools_are_listed(self):
        reply = self.http("tools/list")
        names = {tool["name"] for tool in reply["body"]["result"]["tools"]}
        for expected in ("law_lookup_by_date", "check_citation", "check_quote_in_passage",
                         "count_court_days", "gate_answer"):
            self.assertIn(expected, names)

    def test_check_quote_in_passage_match_and_miss(self):
        ok = self.call("check_quote_in_passage",
                       {"quote": "file the made-up form within 7 days", "passage": RULE_TEXT})
        self.assertEqual(ok["body"]["result"]["structuredContent"]["status"], "MATCH")
        bad = self.call("check_quote_in_passage",
                        {"quote": "file the made-up form within 70 days", "passage": RULE_TEXT})
        self.assertEqual(bad["body"]["result"]["structuredContent"]["status"], "NOT_FOUND")

    def test_tool_bad_input_is_rejected_not_raised(self):
        reply = self.call("check_citation", {"citation": 42})
        self.assertEqual(reply["body"]["result"]["structuredContent"]["status"], "REJECTED")
        reply = self.call("count_court_days", {"map_id": "MAP-X", "completed_json": "not json"})
        self.assertEqual(reply["body"]["result"]["structuredContent"]["status"], "REJECTED")

    def test_gate_tool_closes_a_lone_answer(self):
        packet = {"status": "READY", "case_id": "CASE-X", "need_date": "2099-01-05",
                  "passages": [{"pid": "P1", "doc_id": "DOC-PRIV-1", "text": "x", "pinpoint": "p"}]}
        reply = self.call("gate_answer", {
            "packet_json": json.dumps(packet), "answer_json": "anything",
            "second_answer_json": "", "on_date": "2099-01-05"})
        content = reply["body"]["result"]["structuredContent"]
        self.assertEqual(content["status"], "CLOSED")
        self.assertNotIn("text", content)  # a CLOSED gate returns no answer text

    def test_private_document_is_unreadable_through_tools(self):
        reply = self.call("check_case_quote",
                          {"citation": PRIVATE_ID, "paragraph": "1", "quote": "I am Jane Roe"})
        self.assertNotEqual(reply["body"]["result"]["structuredContent"].get("status"), "OK")
        self.assertNotIn("Jane Roe and this is", json.dumps(reply))

    # -- stdio door --------------------------------------------------------
    def test_stdio_round_trip_without_case_memory(self):
        out = io.StringIO()
        lines = io.StringIO(json.dumps(rpc("tools/list")) + "\n")
        mcp.run_stdio(self.db, VERSION, lines, out, allow_case_memory=False)
        reply = json.loads(out.getvalue())
        names = [tool["name"] for tool in reply["result"]["tools"]]
        self.assertNotIn("case_memory", names)
        self.assertIn("gate_answer", names)

    def test_stdio_case_memory_only_with_the_switch(self):
        out = io.StringIO()
        lines = io.StringIO(json.dumps(rpc("tools/list")) + "\n")
        mcp.run_stdio(self.db, VERSION, lines, out, allow_case_memory=True)
        reply = json.loads(out.getvalue())
        names = [tool["name"] for tool in reply["result"]["tools"]]
        self.assertIn("case_memory", names)


if __name__ == "__main__":
    unittest.main()
