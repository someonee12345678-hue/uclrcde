"use strict";
(function () {
  const byId = (id) => document.getElementById(id);
  const message = byId("keys-message");
  const retirement = byId("confirm-retirement");
  const retireButton = byId("retire-vault");
  const loopback = window.location.hostname === "127.0.0.1";
  const needs = {
    statute: "Statutes", case_metadata: "Case details", case_text: "Case text", court_judgment: "Court judgments"
  };
  const checks = {
    KEY_OK: "Key accepted", KEY_REJECTED: "Key rejected", LIMIT_REACHED: "Request limit reached", UNREACHABLE: "Check unavailable"
  };

  function make(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function link(text, href) {
    const anchor = make("a", text);
    anchor.href = href;
    anchor.rel = "noreferrer";
    return anchor;
  }

  async function read(reply) {
    const data = await reply.json();
    if (!reply.ok) throw new Error(data.reason || "The local request was refused.");
    return data;
  }

  function post(body) {
    return fetch("/api/legal/keys", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    }).then(read);
  }

  function renderRoutes(routes) {
    const list = byId("keyless-routes");
    list.replaceChildren();
    for (const [need, label] of Object.entries(needs)) {
      const detail = make("dd", "");
      for (const [index, route] of routes[need].entries()) {
        if (index) detail.append(", ");
        detail.append(route.url ? link(route.name, route.url) : route.name);
      }
      list.append(make("dt", label), detail);
    }
  }

  function appendKeyForm(card, source) {
    if (source.key_signup_url) card.append(link("Request a key", source.key_signup_url));
    card.append(make("p", source.cost_text));
    const form = make("form", "");
    const id = "key-" + source.source_id;
    const label = make("label", "Paste your key");
    label.htmlFor = id;
    const input = make("input", "");
    input.id = id;
    input.type = "password";
    input.autocomplete = "new-password";
    input.maxLength = 512;
    input.required = true;
    input.spellcheck = false;
    input.disabled = !loopback;
    const save = make("button", "Save key");
    save.type = "submit";
    save.disabled = !loopback;
    const check = make("button", "Check");
    check.type = "button";
    check.disabled = !loopback || !source.key_stored;
    const feedback = make("p", source.masked_key ? "Saved key " + source.masked_key : "");
    if (source.last_result in checks) feedback.append(" · " + checks[source.last_result]);
    feedback.setAttribute("role", "status");

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const reply = post({ action: "store", source_id: source.source_id, key_text: input.value });
      input.value = "";
      save.disabled = true;
      try {
        const result = await reply;
        await load("Saved key " + result.masked_key + ".");
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        save.disabled = !loopback;
      }
    });
    check.addEventListener("click", async () => {
      check.disabled = true;
      feedback.textContent = "Checking key.";
      try {
        const result = await post({ action: "check", source_id: source.source_id });
        feedback.textContent = checks[result.status] + ". " + result.reason;
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        check.disabled = !loopback;
      }
    });
    form.append(label, input, save, check, feedback);
    card.append(form);
  }

  function render(state, update) {
    const unavailable = state.vault.state === "UNAVAILABLE";
    byId("vault-retirement").hidden = !unavailable;
    byId("keyless-options").hidden = unavailable;
    byId("source-options").hidden = unavailable;
    message.textContent = update || (unavailable ? state.reason : "");
    if (!loopback) {
      const local = new URL(window.location.href);
      local.hostname = "127.0.0.1";
      message.append(" ", link("Open on 127.0.0.1 to manage keys", local.href));
    }
    if (unavailable) {
      byId("vault-folder").textContent = state.vault.folder;
      byId("vault-warning").textContent = state.vault.retirement_warning;
      retirement.checked = false;
      retirement.disabled = !loopback;
      retireButton.disabled = true;
      return;
    }
    byId("source-next-step").textContent = state.next_step;
    renderRoutes(state.keyless_routes);
    const replacement = byId("replacement-vault");
    replacement.hidden = state.vault.state !== "NEW_FOLDER";
    replacement.textContent = "New keys will be kept in " + state.vault.folder + ".";
    const cards = byId("source-cards");
    cards.replaceChildren();
    for (const source of state.sources) {
      const card = make("article", "");
      card.className = "keys-panel";
      const status = make("p", source.status_text);
      status.className = "source-status";
      card.append(make("h3", source.name), status, make("p", source.reason));
      if (source.needs_key) appendKeyForm(card, source);
      cards.append(card);
    }
  }

  async function load(update) {
    const reply = await fetch("/api/legal/sources", { credentials: "same-origin" });
    render(await read(reply), update);
  }

  retirement.addEventListener("change", () => { retireButton.disabled = !loopback || !retirement.checked; });
  retireButton.addEventListener("click", async () => {
    retireButton.disabled = true;
    try {
      const result = await post({ action: "retire", confirmed: retirement.checked });
      render(result.setup, result.reason);
    } catch (error) {
      message.textContent = error.message;
      retireButton.disabled = !loopback || !retirement.checked;
    }
  });
  load().catch((error) => { message.textContent = error.message; });
})();
