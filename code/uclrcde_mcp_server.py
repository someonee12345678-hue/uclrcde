"""UCLRCDE MCP server runner (B22, apccs #592).

Two doors, per docs/MCP.md:

  python3 uclrcde_mcp_server.py stdio   -- JSON-RPC on stdin/stdout, for a
      local agent on the same phone (Hermes). Case memory is available only
      when the person sets UCLRCDE_MCP_CASE_MEMORY=1.
  python3 uclrcde_mcp_server.py http    -- Streamable HTTP on 127.0.0.1 only,
      port UCLRCDE_MCP_PORT (default 8765). Every request needs the bearer
      token created on this device (see create_mcp_token in uclrcde_mcp).
      Remote reach is added separately by Tailscale (part 5); this process
      never binds a public address.

The database path comes from UCLRCDE_DB (default: the private workspace).
"""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_mcp as mcp
import uclrcde_mcp_tools  # noqa: F401  (registers the B22 tools)

CODE_VERSION = "b22-mcp"


def _db_path() -> str:
    return os.environ.get(
        "UCLRCDE_DB", str(Path.home() / "uclrcde_data" / "uclrcde.sqlite3"))


def serve_http(db_path: str) -> None:
    port = int(os.environ.get("UCLRCDE_MCP_PORT", "8765"))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep tokens and queries out of logs
            pass

        def _reply(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                body = {}
            request = {"method": self.command, "path": self.path.split("?")[0],
                       "client_ip": self.client_address[0], "transport": "http", "body": body}
            headers = {key: value for key, value in self.headers.items()}
            reply = mcp.handle_uclrcde_mcp_request(db_path, request, headers, CODE_VERSION)
            payload = json.dumps(reply["body"]).encode() if reply["body"] is not None else b""
            self.send_response(reply["status"])
            for key, value in reply["headers"].items():
                self.send_header(key, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_POST = _reply
        do_GET = _reply
        do_DELETE = _reply

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"uclrcde MCP on http://127.0.0.1:{port}/mcp (bearer token required)", file=sys.stderr)
    server.serve_forever()


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else "stdio"
    db_path = _db_path()
    if mode == "stdio":
        allow = os.environ.get("UCLRCDE_MCP_CASE_MEMORY") == "1"
        mcp.run_stdio(db_path, CODE_VERSION, sys.stdin, sys.stdout, allow_case_memory=allow)
        return 0
    if mode == "http":
        serve_http(db_path)
        return 0
    print("usage: uclrcde_mcp_server.py [stdio|http]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
