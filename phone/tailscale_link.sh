#!/data/data/com.termux/files/usr/bin/bash
# UCLRCDE Tailscale link (B22, apccs #593).
#
# Exposes ONLY the MCP HTTP server (127.0.0.1:$UCLRCDE_MCP_PORT, default 8765,
# where nothing but /mcp answers) to your own devices with Tailscale Serve,
# or to the open internet with Funnel (only so ChatGPT's connector can reach
# it — ChatGPT cannot join a tailnet). Nothing else on the phone is exposed:
# not the workspace page, not Hermes, not any other port.
#
# Safety rules built in:
#   - Refuses to start unless MCP auth is on: the token file must exist in
#     the private workspace with mode 600.
#   - Refuses to start unless the built-in self test passes: the MCP door
#     must refuse an unauthenticated request and must NOT offer case_memory
#     to a loopback caller (the 127.0.0.1-trust flaw from apccs #592).
#   - Off by default, and off after a reboot, unless you turn on
#     "start with the phone" (boot-on).
#
# Usage:
#   tailscale_link.sh install     # print how Tailscale is installed in Termux
#   tailscale_link.sh start       # Serve (tailnet only) — the safer default
#   tailscale_link.sh start --funnel   # Funnel (public) for ChatGPT's connector
#   tailscale_link.sh stop        # remove Serve/Funnel completely
#   tailscale_link.sh status
#   tailscale_link.sh boot-on     # start with the phone (Termux:Boot)
#   tailscale_link.sh boot-off
#   tailscale_link.sh selftest    # run the safety self test only
#
# Set UCLRCDE_DRY_RUN=1 to print every command instead of running it.

set -u
DATA_DIR="${UCLRCDE_DATA_DIR:-$HOME/uclrcde_data}"
CODE_DIR="${UCLRCDE_CODE_DIR:-$HOME/repos/uclrcde/code}"
MCP_PORT="${UCLRCDE_MCP_PORT:-8765}"
TOKEN_FILE="$DATA_DIR/mcp_token.txt"
BOOT_DIR="$HOME/.termux/boot"
BOOT_FILE="$BOOT_DIR/uclrcde-tailscale.sh"
DRY="${UCLRCDE_DRY_RUN:-0}"

# The Termux-packaged build names its client tailscale-cli; the official
# client is tailscale. Use whichever is installed.
TS=""
for candidate in tailscale-cli tailscale; do
    if command -v "$candidate" >/dev/null 2>&1; then TS="$candidate"; break; fi
done

run() {
    if [ "$DRY" = "1" ]; then echo "DRY-RUN: $*"; else "$@"; fi
}

say() { echo "tailscale_link: $*"; }

check_auth() {
    if [ ! -f "$TOKEN_FILE" ]; then
        say "REFUSED: MCP auth is not on. No token file at $TOKEN_FILE."
        say "Create one on this phone first (see docs/MCP.md), then try again."
        return 1
    fi
    if [ "$DRY" != "1" ]; then
        token_mode="$(stat -c %a "$TOKEN_FILE" 2>/dev/null || echo "?")"
        if [ "$token_mode" != "600" ]; then
            say "REFUSED: $TOKEN_FILE has mode $token_mode, not 600. Fix its permissions first."
            return 1
        fi
    fi
    return 0
}

selftest() {
    # Probe the real MCP door in-process: an unauthenticated HTTP request
    # must get 401, and a loopback caller without the local-only token must
    # not be offered case_memory. Uses the engine's own code, no network.
    if [ "$DRY" = "1" ]; then echo "DRY-RUN: selftest (probe MCP auth + case_memory rules)"; return 0; fi
    UCLRCDE_DB_PATH="${UCLRCDE_DB:-$DATA_DIR/uclrcde.sqlite3}" python3 - "$CODE_DIR" << 'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
import uclrcde_mcp as mcp
import uclrcde_mcp_tools  # noqa: F401  (registers the B22 tools)

db = os.environ["UCLRCDE_DB_PATH"]
body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
req = {"method": "POST", "path": "/mcp", "client_ip": "127.0.0.1",
       "transport": "http", "body": body}
no_auth = mcp.handle_uclrcde_mcp_request(db, req, {}, "tailscale-selftest", rate_state={})
if no_auth["http_status"] != 401:
    print("SELFTEST FAIL: unauthenticated request was not refused")
    raise SystemExit(1)
token = mcp._b22_stored_token(db)
if not token:
    print("SELFTEST FAIL: no usable MCP token")
    raise SystemExit(1)
reply = mcp.handle_uclrcde_mcp_request(db, req, {"Authorization": f"Bearer {token}"},
                                       "tailscale-selftest", rate_state={})
names = [t["name"] for t in reply["body"]["result"]["tools"]]
if "case_memory" in names:
    print("SELFTEST FAIL: case_memory is offered to a loopback HTTP caller")
    raise SystemExit(1)
print("selftest OK: auth required, case_memory not offered over HTTP")
PY
}

do_install() {
    cat << 'EOF'
Installing Tailscale in Termux (no root, userspace networking):
  1. Use the Termux-packaged build of Tailscale (the official static binary
     does not survive Termux's environment). Its client is "tailscale-cli"
     and it runs tailscaled in userspace mode — no root, no /dev/net/tun.
  2. Then sign in (your step, in your browser):
       tailscale-cli up
  3. In the Tailscale admin console, turn on MagicDNS and HTTPS
     certificates (DNS page), and for Funnel add the "funnel" node
     attribute in Access Controls. Links and details: docs/TAILSCALE.md.
This script never signs you in and never sees your Tailscale password.
EOF
}

do_start() {
    local mode="serve"
    if [ "${1:-}" = "--funnel" ]; then mode="funnel"; fi
    check_auth || return 1
    selftest || { say "REFUSED: the MCP safety self test failed. Funnel/Serve not started."; return 1; }
    if [ -z "$TS" ]; then say "REFUSED: no tailscale client found. Run: tailscale_link.sh install"; return 1; fi
    run "$TS" up
    if [ "$mode" = "funnel" ]; then
        say "Starting Funnel on the MCP port only ($MCP_PORT). This is PUBLIC: anyone with the address reaches the MCP door (which still requires the bearer token)."
        run "$TS" funnel --bg "$MCP_PORT"
    else
        say "Starting Serve on the MCP port only ($MCP_PORT), tailnet devices only."
        run "$TS" serve --bg "$MCP_PORT"
    fi
    run "$TS" serve status
}

do_stop() {
    if [ -z "$TS" ]; then say "no tailscale client found; nothing to stop"; return 0; fi
    run "$TS" serve reset
    run "$TS" funnel reset
    say "Serve and Funnel are off. Nothing on this phone is exposed."
}

do_status() {
    if [ -z "$TS" ]; then say "tailscale is not installed"; return 0; fi
    run "$TS" serve status
    if [ -f "$BOOT_FILE" ]; then say "start-with-the-phone: ON"; else say "start-with-the-phone: OFF (default)"; fi
}

do_boot_on() {
    mkdir -p "$BOOT_DIR"
    cat > "$BOOT_FILE" << EOF
#!/data/data/com.termux/files/usr/bin/bash
# Written by tailscale_link.sh boot-on. Remove with: tailscale_link.sh boot-off
"$HOME/repos/uclrcde/phone/tailscale_link.sh" start
EOF
    chmod +x "$BOOT_FILE"
    say "start-with-the-phone is ON (Serve only, never Funnel)."
}

do_boot_off() {
    rm -f "$BOOT_FILE"
    say "start-with-the-phone is OFF."
}

case "${1:-}" in
    install) do_install ;;
    start) do_start "${2:-}" ;;
    stop) do_stop ;;
    status) do_status ;;
    selftest) selftest ;;
    boot-on) do_boot_on ;;
    boot-off) do_boot_off ;;
    *) echo "usage: tailscale_link.sh [install|start [--funnel]|stop|status|selftest|boot-on|boot-off]" >&2; exit 2 ;;
esac
