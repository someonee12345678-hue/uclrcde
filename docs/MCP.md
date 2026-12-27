# UCLRCDE over MCP (B22, apccs #592)

The engine answers other programs through the Model Context Protocol (MCP).
Two doors, one rule set: **a network address is never proof of anything.**

## Doors

| Door | Command | Who it is for |
|---|---|---|
| stdio | `python3 code/uclrcde_mcp_server.py stdio` | A local agent on the same phone (Hermes). No network at all. |
| Streamable HTTP | `python3 code/uclrcde_mcp_server.py http`, or `POST /mcp` on the corrected legal server | Clients that reach the phone through the tailnet/Funnel door (part 5). Binds 127.0.0.1 only. |

## Authentication

- **Every HTTP request needs the bearer token.** No token, wrong token, or a
  token file that is not mode 600 → `401`, before anything else runs.
- The token is created on the phone (`create_mcp_token` in
  `code/uclrcde_mcp.py`) and stored as `mcp_token.txt` beside the database in
  the private workspace — never in the checkout, never in a backup of source.
- **Case memory is private.** It is never served over HTTP on the strength of
  a 127.0.0.1 address (a tunnel or proxy caller looks local — that was the
  flaw this part fixes). It is available only:
  - over stdio, when the person turns the local-only switch on
    (`UCLRCDE_MCP_CASE_MEMORY=1`), or
  - over HTTP with the separate local-only token header
    (`x-uclrcde-local-token`), and never when the request carries forwarding
    headers (`X-Forwarded-*`, `Forwarded`, Tailscale identity headers).
- Remote callers get the public-law tools and the checkers, run on the
  packet and answers they send in. The gate tool strips `doc_id` and
  `case_id` from a caller's packet, so a remote caller can never reach the
  person's case database through it. CASE_FILE data is refused by every tool.

## Tools

Public law: `list_sources`, `law_lookup_by_date`.
Checkers (run on material the caller sends in): `check_rule_quote`,
`check_case_quote`, `check_quote_in_passage`, `check_citation`,
`check_citation_format`, `count_court_days`.
Gate: `gate_answer` — the fail-closed quality gate (part 3). A CLOSED result
carries the failed checks and the correction message, never answer text.
Private (local doors only): `case_memory`.

Every tool call writes a receipt row; a call whose receipt cannot be written
is refused rather than answered unlogged.

## ChatGPT connectors — what OpenAI accepts (checked 2026-12-25)

Checked against OpenAI's custom MCP server / connector documentation as
summarised by current guides on 2026-12-25: ChatGPT offers **OAuth**, **No
authentication**, or **OAuth or no authentication** for a custom MCP server.
ChatGPT **cannot present a custom API key or a fixed bearer header**, and
does not support machine-to-machine grants such as client credentials.

Consequence, stated plainly: this server's bearer token works for clients
that can send a header (Hermes and other local tooling). **ChatGPT cannot
connect until an OAuth 2.1 front (PKCE with S256, protected-resource
metadata) is put in front of the HTTP door.** That OAuth front is not built
in this part; it is the recorded follow-up. "No authentication" is not an
option here — the spec requires auth on every HTTP request.

## Not checked

- No live client (ChatGPT, Hermes) was connected in this run; the stdio and
  HTTP doors are covered by automated tests only.
- The OAuth front for ChatGPT is not built (see above).
