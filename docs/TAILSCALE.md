# Tailscale link (B22, apccs #593)

`phone/tailscale_link.sh` connects the phone's MCP server to the outside
world — carefully, and only that server.

## What is exposed

- **Only** the MCP HTTP port (default 8765), where nothing answers except
  `/mcp`. Not the workspace page, not Hermes, not any other port.
- **Serve (the default)** reaches only devices signed in to your own
  tailnet. **Funnel** reaches the whole internet and exists for one reason:
  ChatGPT's connector cannot join a tailnet. Funnel sends no identity
  headers, and Tailscale's relays pass the encrypted connection through —
  TLS ends on the phone, so Tailscale never stores (and cannot read) case
  files. Only the packet, the answer and the check results cross it.
- The MCP door still requires its bearer token on every request (part 4),
  and case memory is never offered over HTTP. Funnel is a doorbell, not a
  key.

## Off means off

- Funnel/Serve are **off by default** and **off after a reboot**, unless you
  run `tailscale_link.sh boot-on` ("start with the phone", Serve only —
  boot never starts Funnel).
- `tailscale_link.sh stop` removes the Serve/Funnel configuration entirely.
- The script refuses to start unless the MCP token file exists with mode
  600 **and** its built-in self test passes (unauthenticated request
  refused; case_memory not offered to a loopback caller). If the MCP server
  ever regresses to trusting 127.0.0.1, the link will not open.

## Does it run in Termux without root? (checked 2026-12-25)

Yes. Tailscale runs in Termux in **userspace networking** mode — no root,
no `/dev/net/tun`. Two cautions from the Termux community, checked today:
the official static binary does not survive Termux's environment, so use
the **Termux-packaged build** (its client is called `tailscale-cli`, and it
auto-starts `tailscaled`); upstream Tailscale (1.104+) has also added
Android/Termux support of its own. `tailscale funnel` and `tailscale serve`
work in this setup. This was checked from documentation and community
reports, **not on the Owner's phone** — the on-phone run is NOT CHECKED.

Funnel itself needs, on Tailscale's side: client 1.38.3+, MagicDNS on,
HTTPS certificates enabled for the tailnet, and the `funnel` node
attribute in the tailnet policy. Funnel listens publicly only on ports
443, 8443 and 10000 (it maps your chosen local port for you).

## Your steps (the script never does these for you)

1. Install the Termux-packaged Tailscale build (script: `install` prints
   the instructions), then sign in: `tailscale-cli up` — sign-in happens in
   your browser, with your account. The script never signs you in.
2. In the Tailscale admin console (tailscale.com, sign in, Admin console):
   DNS page → turn on MagicDNS and **Enable HTTPS**; Access Controls → add
   the `funnel` node attribute if you will use Funnel.
3. Start the link: `tailscale_link.sh start` (Serve) or
   `tailscale_link.sh start --funnel` (for ChatGPT). Note the
   `https://<phone>.<tailnet>.ts.net` address it prints.
4. For ChatGPT: on the web, go to **chatgpt.com/plugins** → **+** → **Add
   custom MCP server**, and enter the address with `/mcp` at the end.
   **Blocker carried from part 4:** ChatGPT accepts OAuth or no
   authentication for custom servers — it cannot send this server's bearer
   token. Until the OAuth 2.1 front in docs/MCP.md is built, ChatGPT will
   not be able to connect; Serve to your own devices works today.

## Not checked

- Nothing here was run on the Owner's phone: no sign-in, no Funnel, no live
  ChatGPT call. The live test is the Owner's step after merge.
