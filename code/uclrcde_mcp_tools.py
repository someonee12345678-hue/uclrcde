"""B22 MCP tools (apccs #592): the public-law lookup and the checkers, plus
the gate tool, registered into uclrcde_mcp on import.

Kept in its own module so uclrcde_mcp.py keeps its pinned import list.
Every runner takes (db_path, arguments) with string arguments only, and
returns a plain result dict; uclrcde_mcp adds the receipt. The gate runner
strips doc_id and case_id from the caller's packet: a remote caller can
never reach the person's case database through the gate.
"""

from __future__ import annotations

import json

import uclrcde_cite_resolve as cite_resolve
import uclrcde_court_days as court_days
import uclrcde_library as library
import uclrcde_mcp as mcp
import uclrcde_quality_gate as quality_gate
from uclrcde_sources import verify_quote_in_passage


def _args(*names: str) -> dict:
    return {"type": "object",
            "properties": {name: {"type": "string"} for name in names},
            "required": list(names), "additionalProperties": False}


def _law_lookup(db_path, arguments):
    return library.look_up_provision(db_path, arguments["expression_uri"], arguments["eid"],
                                     arguments["on_date"] or None)


def _check_citation(db_path, arguments):
    return cite_resolve.resolve_citation(db_path, arguments["citation"])


def _check_quote_in_passage(db_path, arguments):
    result = verify_quote_in_passage(arguments["quote"], arguments["passage"])
    return {"status": "MATCH" if result.get("verified") else "NOT_FOUND", **result}


def _count_court_days(db_path, arguments):
    completed = json.loads(arguments["completed_json"])
    if not isinstance(completed, list):
        raise ValueError("completed_json must be a JSON list of step ids")
    return court_days.count_court_day_deadlines(db_path, arguments["map_id"], completed)


def _gate(db_path, arguments):
    packet = json.loads(arguments["packet_json"])
    if not isinstance(packet, dict):
        raise ValueError("packet_json must be a JSON object")
    packet = json.loads(json.dumps(packet))  # detach from the caller's object
    for passage in packet.get("passages", []):
        if isinstance(passage, dict):
            passage.pop("doc_id", None)
    packet.pop("case_id", None)
    return quality_gate.gate_answer(db_path, packet,
                                    [arguments["answer_json"], arguments["second_answer_json"]],
                                    arguments["on_date"] or None)


_TOOLS = (
    ({"name": "law_lookup_by_date",
      "description": "Look up one provision of a stored public law by its address, with its in-force status on a date.",
      "inputSchema": _args("expression_uri", "eid", "on_date"),
      "annotations": {"readOnlyHint": True}}, _law_lookup),
    ({"name": "check_citation",
      "description": "Resolve one citation against the engine's stored public-law citation records.",
      "inputSchema": _args("citation"),
      "annotations": {"readOnlyHint": True}}, _check_citation),
    ({"name": "check_quote_in_passage",
      "description": "Check a quote word for word against a passage the caller sends in. Nothing is read from any case file.",
      "inputSchema": _args("quote", "passage"),
      "annotations": {"readOnlyHint": True}}, _check_quote_in_passage),
    ({"name": "count_court_days",
      "description": "Count court-day deadlines for a public procedure map, given the completed step ids as a JSON list.",
      "inputSchema": _args("map_id", "completed_json"),
      "annotations": {"readOnlyHint": True}}, _count_court_days),
    ({"name": "gate_answer",
      "description": "Run the fail-closed quality gate on a packet and two answers the caller sends in "
                     "(JSON text). Returns OPEN or CLOSED with the failed checks; a CLOSED answer is never shown.",
      "inputSchema": _args("packet_json", "answer_json", "second_answer_json", "on_date"),
      "annotations": {"readOnlyHint": True}}, _gate),
)

for _spec, _runner in _TOOLS:
    mcp.register_extra_tool(_spec, _runner)
