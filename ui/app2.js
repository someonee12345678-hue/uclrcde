"use strict";
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text = "") => {
    const item = document.createElement(tag);
    item.textContent = text;
    return item;
  };
  const api = async (path, data) => {
    const response = await fetch("/api/legal/" + path, data ? {
      method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(data)
    } : {});
    const result = await response.json();
    if (!response.ok) throw Error(result.reason || "Request refused");
    return result;
  };
  const workspace = (op, data = {}) => api("app/workspace", {op, case_id:el("matter").value, ...data});
  const on = (target, task, event = "click") => target.addEventListener(event, async e => {
    e.preventDefault();
    el("error").textContent = "";
    try { await task(); } catch (error) { el("error").textContent = error.message; }
  });
  const tabs = [...document.querySelectorAll("nav button")];
  let revision, request, epoch = 0;
  function reset() {
    epoch++;
    revision = null;
    el("ready").disabled = el("askFields").disabled = el("packet").hidden = true;
    el("gate").hidden = false;
    el("parts").replaceChildren();
    el("burner").textContent = "";
  }
  async function show(name) {
    tabs.forEach(tab => {
      const active = tab.textContent === name;
      el(tab.textContent).hidden = !active;
      if (active) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });
    window.scrollTo(0, 0);
    if (name === "Prepare") {
      reset();
      const version = epoch;
      const result = await workspace("prepare");
      if (version !== epoch) return;
      for (const [label, value] of Object.entries(result.sections)) {
        const part = node("article");
        part.append(node("h2", label), node("pre", typeof value === "string" ? value :
          Object.keys(value).length ? JSON.stringify(value, null, 2) : "Nothing recorded"));
        el("parts").append(part);
      }
      el("blocked").textContent = result.ready ? "Confirm all parts to continue." : result.reason || "Sort every item in Collect.";
      el("ready").disabled = !result.ready;
      if (result.ready) revision = result.revision;
    }
  }
  tabs.forEach(tab => on(tab, () => show(tab.textContent)));
  on(el("move"), () => show("Prepare"));
  on(el("follow"), () => show("Collect"));
  on(el("ready"), () => {
    el("askFields").disabled = false;
    el("gate").hidden = true;
    return show("Ask");
  });
  async function collect() {
    reset();
    const version = epoch;
    const {items} = await workspace("collect");
    if (version !== epoch) return;
    el("progress").textContent = items.length + " collected, " + items.filter(i => !i.kind).length + " need sorting";
    el("notes").replaceChildren();
    for (const item of items.reverse()) {
      const card = node("article");
      card.append(node("p", item.text));
      if (item.kind) card.append(node("strong", item.kind.replaceAll("_", " ") + (item.fact ? " #" + item.fact : "")));
      else {
        card.append(node("p", "Tap to lock a type. Suggested for this note: " + item.choices.join(" / ")));
        const target = node("select");
        target.setAttribute("aria-label", "Earlier fact to correct");
        target.add(new Option("Choose a fact for corrections", ""));
        for (const fact of items.filter(i => i.fact)) target.add(new Option(fact.text, fact.fact));
        if (target.length > 1) card.append(target);
        for (const [choice, label] of Object.entries({NEW_FACT:"New fact", CORRECTION:"Correction", QUESTION:"Question", MORE_COMING:"More coming"})) {
          const button = node("button", label);
          on(button, async () => {
            if (choice === "CORRECTION" && !target.value) throw Error("Choose an earlier fact first.");
            card.querySelectorAll("button").forEach(b => b.disabled = true);
            try {
              const result = await workspace("sort", {note:item.id, choice, target:choice === "CORRECTION" ? Number(target.value) : null});
              if (result.reason) throw Error(result.reason);
              await collect();
            } finally { card.querySelectorAll("button").forEach(b => b.disabled = false); }
          });
          card.append(button);
        }
      }
      el("notes").append(card);
    }
  }
  on(el("add"), async () => {
    reset();
    el("add").disabled = true;
    try {
      await api("app/notes", {case_id:el("matter").value, thread:"BURNER", text:el("thought").value, at:new Date().toISOString()});
      el("thought").value = "";
      await collect();
    } finally { el("add").disabled = false; }
  });
  on(el("handoff"), async () => {
    el("burner").textContent = (await api("app/burner_handoff", {case_id:el("matter").value, settings:{}})).text;
  });
  for (const id of ["phrase","question"]) el(id).addEventListener("input", () => {
    epoch++;
    el("packet").hidden = true;
  });
  on(el("preview"), async () => {
    const version = ++epoch;
    el("packet").hidden = true;
    request = {revision, question:el("question").value, phrases:el("phrase").value.split("\n").filter(Boolean)};
    const result = await workspace("preview", request);
    if (version !== epoch) return;
    if (!result.preview) throw Error(result.reason || result.status);
    request.preview = result.preview;
    el("exact").textContent = result.preview;
    el("quotes").replaceChildren();
    for (const p of result.passages) {
      const chip = node("details");
      chip.append(node("summary", "Check it yourself · " + p.n + " · " + p.pinpoint), node("blockquote", p.snippet), node("small", p.doc_id));
      el("quotes").append(chip);
    }
    el("reply").value = el("copied").textContent = el("answer").textContent = "";
    el("packet").hidden = false;
  });
  on(el("copy"), async () => {
    await navigator.clipboard.writeText(request.preview);
    el("copied").textContent = "Copied. Paste into your chosen chat to send.";
  });
  on(el("check"), async () => {
    const version = epoch;
    const result = await workspace("gate_check", {...request, reply:el("reply").value, reply2:el("reply2").value,
      on_date:new Date().toISOString().slice(0, 10)});
    if (version !== epoch) return;
    const gate = result.gate;
    if (gate.status === "OPEN") {
      const lines = [node("strong", "OPEN - checked answer")];
      for (const claim of gate.answer.claims) lines.push(node("p", claim.says));
      el("answer").replaceChildren(...lines);
    } else {
      const lines = [node("strong", "CLOSED - nothing of the answer is shown")];
      for (const f of gate.failed) lines.push(node("p", f.check + ": " + f.why));
      const pre = node("pre", gate.correction_message);
      const copy = node("button", "Copy correction");
      on(copy, async () => { await navigator.clipboard.writeText(gate.correction_message); });
      lines.push(pre, copy);
      el("answer").replaceChildren(...lines);
    }
  });
  window.uclrcdeScreens = {register(id, mount) {
    mount(el("screen-" + id), {get:path => api(id + "/" + path), post:(path, data) => api(id + "/" + path, data)});
  }};
  async function start() {
    const {screens} = await api("screens");
    for (const screen of screens.filter(s => s.built)) {
      const panel = node("details");
      panel.id = "screen-" + screen.screen_id;
      panel.append(node("summary", screen.title));
      el("screens").append(panel);
      const script = node("script");
      script.src = "screen_" + screen.screen_id + ".js";
      document.head.append(script);
    }
    const cases = await api("app/cases");
    for (const c of [...cases.untyped, ...cases.types.flatMap(t => t.cases)]) el("matter").add(new Option(c.title, c.case_id));
    if (!el("matter").value) throw Error("Register a matter in the engine to begin.");
    const selected = sessionStorage.getItem("workspaceMatter");
    if ([...el("matter").options].some(o => o.value === selected)) el("matter").value = selected;
    el("identifier").textContent = "Matter ID " + el("matter").value;
    await collect();
  }
  on(el("matter"), () => {
    sessionStorage.setItem("workspaceMatter", el("matter").value);
    location.reload();
  }, "change");
  on(el("advanced"), () => {
    const enabled = document.body.classList.toggle("show");
    el("advanced").setAttribute("aria-checked", enabled);
    el("advanced").textContent = enabled ? "Advanced on" : "Advanced off";
  });
  on(el("large"), () => el("large").setAttribute("aria-pressed", document.body.classList.toggle("large")));
  function tool(op, title, fields, convert = data => data) {
    const form = node("form");
    form.append(node("h2", title));
    if (op === "days" || op === "deadline") form.append(node("p", "You are responsible for your own dates"));
    for (const [name, label, type] of fields) {
      const input = node(Array.isArray(type) ? "select" : "input");
      if (Array.isArray(type)) type.forEach(value => input.add(new Option(value, value)));
      else input.type = type || "text";
      input.name = name;
      input.required = true;
      input.id = op + "-" + name;
      const caption = node("label", label);
      caption.htmlFor = input.id;
      form.append(caption, input);
    }
    const output = node("pre");
    output.setAttribute("role", "status");
    form.append(node("button", title), output);
    on(form, async () => {
      output.textContent = "";
      const result = await workspace(op, convert(Object.fromEntries(new FormData(form))));
      delete result.notice;
      output.textContent = JSON.stringify(result, null, 2);
    }, "submit");
    el("utilities").append(form);
  }
  const date = ["date","On date","date"];
  tool("law","Look up a law",[["library","Library",["BC","Federal"]],["document","Locked document ID or federal chapter"],["section","Section"],date]);
  tool("support","Child support estimate",[date,["pattern","Pattern",["one_home","shared","split"]],
    ["a","Annual income A","number"],["b","Annual income B","number"],["ca","Children A","number"],["cb","Children B","number"]],
    d => ({request:{on_date:d.date, pattern:d.pattern, incomes:{parent_a:+d.a,parent_b:+d.b},children:{parent_a:+d.ca,parent_b:+d.cb}}}));
  tool("days","Count court days",[["map","Procedure map ID"]]);
  tool("deadline","Deadline rules",[["rule","Deadline ID"],["jurisdiction","Jurisdiction"],date]);
  tool("cite","Check citations",[["text","Text to check"]]);
  start().catch(error => el("error").textContent = error.message);
})();

// The existing screens request a matter ID. Keep it aligned with the workspace picker.
(() => {
  const picker = document.getElementById("matter");
  const screens = document.getElementById("screens");
  const syncMatter = () => {
    for (const input of screens.querySelectorAll('input[id$="-case"]')) {
      input.value = picker.value;
      input.readOnly = true;
      input.classList.add("advanced");
      for (const label of input.labels) label.classList.add("advanced");
    }
  };
  const observer = new MutationObserver(syncMatter);
  observer.observe(picker, {childList:true});
  observer.observe(screens, {childList:true, subtree:true});
})();
