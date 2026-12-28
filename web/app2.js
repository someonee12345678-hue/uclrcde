"use strict";
// The day where the person is. toISOString() gives the day in Greenwich, which is already tomorrow on a BC evening.
const localDay = () => { const d = new Date(); return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, "0"), String(d.getDate()).padStart(2, "0")].join("-"); };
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
  const workspace = (op, data = {}) => api("app/workspace", {op, ...(window.__uclrcdePerson ? {person: window.__uclrcdePerson} : {}), case_id:el("matter").value, ...data});
  const STATUSES = ["STATED BY YOU", "VERIFIED", "NEEDS VALIDATION", "CAN'T ANSWER", "NOT CHECKED", "NOT RECORDED", "SUPERSEDED"];
  function badge(text) {
    const found = STATUSES.find(s => String(text).toUpperCase().includes(s));
    if (!found) return null;
    const wrap = node("span");
    const mark = node("strong", found);
    mark.classList.add("badge");
    const why = node("details");
    why.append(node("summary", "why"), node("p", found === "STATED BY YOU"
      ? "You typed this. No document in the app shows it yet."
      : "This label comes from the engine's own record for this part of your case. Tap a part in Prepare to see what is behind it."));
    wrap.append(mark, why);
    return wrap;
  }
  function cardLines(value) {
    if (value === null || value === undefined || value === "" ||
        (typeof value === "object" && !Object.keys(value).length)) return [node("p", "Nothing recorded")];
    if (typeof value === "string") {
      const lines = value.split("\n").filter(Boolean).map(line => {
        const p = node("p", line);
        const mark = badge(line);
        if (mark) p.append(" ", mark);
        return p;
      });
      return lines.length ? lines : [node("p", "Nothing recorded")];
    }
    if (Array.isArray(value)) return value.flatMap(item => cardLines(item));
    return Object.entries(value).map(([key, item]) => {
      const p = node("p");
      p.append(node("strong", key.replaceAll("_", " ") + ": "), node("span", typeof item === "object" ? "" : String(item)));
      const mark = badge(typeof item === "object" ? JSON.stringify(item) : item);
      if (mark) p.append(" ", mark);
      if (typeof item === "object" && item !== null) p.append(...cardLines(item));
      return p;
    });
  }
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
        part.append(node("h2", label));
        part.append(...cardLines(value));
        const raw = node("details");
        raw.classList.add("advanced");
        raw.append(node("summary", "Raw record (Advanced)"), node("pre", typeof value === "string" ? value :
          JSON.stringify(value, null, 2)));
        part.append(raw);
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
      on_date:localDay()});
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
    document.dispatchEvent(new Event("case-ready")); // the parts below wait for this, so none of them asks about nobody's case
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
  tool("law_lookup","Look up a law",[["expression_uri","Expression address"],["eid","Provision address"],date],
    d => ({expression_uri:d.expression_uri, eid:d.eid, on_date:d.date}));
  tool("support","Child support estimate",[date,["pattern","Pattern",["one_home","shared","split"]],
    ["a","Annual income A","number"],["b","Annual income B","number"],["ca","Children A","number"],["cb","Children B","number"]],
    d => ({request:{on_date:d.date, pattern:d.pattern, incomes:{parent_a:+d.a,parent_b:+d.b},children:{parent_a:+d.ca,parent_b:+d.cb}}}));
  tool("days","Count court days",[["map","Procedure map ID"]]);
  tool("deadline","Deadline rules",[["rule","Deadline ID"],["jurisdiction","Jurisdiction"],date]);
  tool("cite","Check citations",[["text","Text to check"]]);
  start().catch(error => el("error").textContent = error.message);
})();

// Start a practice case from the page; the server makes the matter ID.
(() => {
  const go = document.getElementById("newcase-go");
  go.addEventListener("click", async e => {
    e.preventDefault();
    const out = document.getElementById("newcase-result");
    out.textContent = "";
    try {
      const response = await fetch("/api/legal/app/cases/new", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          title: document.getElementById("newcase-title").value,
          province: document.getElementById("newcase-province").value,
          court_level: document.getElementById("newcase-court").value,
          role: document.getElementById("newcase-role").value
        })
      });
      const result = await response.json();
      if (!response.ok) throw Error(result.reason || "Request refused");
      sessionStorage.setItem("workspaceMatter", result.matter_id);
      out.textContent = "Case started: " + result.title + ". " + result.practice;
      location.reload();
    } catch (error) { out.textContent = error.message; }
  });
})();

// Steps pick lists: fill the screens' code fields from lists, and keep the
// code fields themselves under Advanced.
(() => {
  const picker = document.getElementById("matter");
  const screens = document.getElementById("screens");
  const mapSel = document.getElementById("stepmap");
  const stepSel = document.getElementById("stepstep");
  const docSel = document.getElementById("stepdoc");
  const fill = (select, items, label) => {
    select.replaceChildren();
    select.add(new Option(label, ""));
    for (const item of items) select.add(new Option(item.title || item.id, item.id));
  };
  const setScreenInputs = (suffix, value) => {
    for (const input of screens.querySelectorAll("input")) {
      if (input.id.endsWith(suffix)) input.value = value;
    }
  };
  async function loadChoices() {
    if (!picker.value) return;
    const response = await fetch("/api/legal/app/workspace", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({op: "choices", case_id: picker.value, map: mapSel.value || undefined})
    });
    const result = await response.json();
    if (!response.ok) return;
    if (!mapSel.value) fill(mapSel, result.maps, "Choose a procedure map");
    fill(stepSel, result.steps, "Choose a step");
    fill(docSel, result.documents, "Choose a locked document");
    const cards = await (await fetch("/api/legal/app/workspace", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({op: "court_cards", case_id: picker.value})
    })).json();
    const box = document.getElementById("courtcards");
    box.replaceChildren();
    for (const card of cards.cards || []) {
      const item = document.createElement("article");
      const head = document.createElement("strong");
      const court = {bc_provincial:"BC Provincial Court", civil_resolution_tribunal:"Civil Resolution Tribunal"}[card.id];
      head.textContent = (court || card.title || card.id || "Court") + ": rules for using AI";
      item.append(head);
      for (const point of card.points || []) {
        const line = document.createElement("p");
        line.textContent = point;
        item.append(line);
      }
      if (card.source_url) {
        const link = document.createElement("a");
        link.href = card.source_url;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = "Read it on the court's own page (checked " + card.checked_date + ")";
        item.append(link);
      }
      box.append(item);
    }
  }
  mapSel.addEventListener("change", () => { setScreenInputs("-map", mapSel.value); loadChoices(); });
  stepSel.addEventListener("change", () => setScreenInputs("-step", stepSel.value));
  docSel.addEventListener("change", () => setScreenInputs("-document", docSel.value));
  new MutationObserver(loadChoices).observe(picker, {childList: true});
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
    for (const input of screens.querySelectorAll('input[id$="-map"], input[id$="-step"], input[id$="-document"]')) {
      input.classList.add("advanced");
      for (const label of input.labels) label.classList.add("advanced");
    }
  };
  const observer = new MutationObserver(syncMatter);
  observer.observe(picker, {childList:true});
  observer.observe(screens, {childList:true, subtree:true});
})();

// B25: a screen writes its message at the top of a long panel, out of sight of the button just tapped.
// Show the newest message above the tabs too, until the next tap or a tap on the message.
(() => {
  const bar = document.createElement("p");
  bar.id = "said";
  bar.setAttribute("role", "alert");
  document.body.append(bar);
  bar.addEventListener("click", () => { bar.textContent = ""; });
  document.addEventListener("click", e => { if (e.target !== bar) bar.textContent = ""; }, true);
  new MutationObserver(records => {
    for (const record of records) {
      const line = record.target.nodeType === 1 ? record.target : record.target.parentElement;
      const status = line && line.closest('[role="status"]');
      if (status && status.textContent) bar.textContent = status.textContent;
    }
  }).observe(document.getElementById("screens"), {childList:true, subtree:true, characterData:true});
})();

// B25 job 2: add a law as a lesson, and add a paper, on Collect.
// The lesson pad talks to the workspace ops law_lesson_plan / law_lesson;
// papers go through the streaming upload address or the paste box.
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text = "") => {
    const item = document.createElement(tag);
    item.textContent = text;
    return item;
  };
  const api = async (path, data) => {
    const response = await fetch("/api/legal/" + path, data ? {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)
    } : {});
    const result = await response.json();
    if (!response.ok) throw Error(result.reason || "Request refused");
    return result;
  };
  const workspace = (op, data = {}) => api("app/workspace", {op, ...(window.__uclrcdePerson ? {person: window.__uclrcdePerson} : {}), case_id: el("matter").value, ...data});
  const say = (id, text) => { el(id).textContent = text; };

  // --- the lesson: one tap per step, in order
  let stepDone = 0;
  async function planLesson() {
    const plan = await workspace("law_lesson_plan", {source_url: el("lesson-url").value});
    const box = el("lesson-steps");
    box.replaceChildren();
    stepDone = 0;
    plan.steps.forEach((step, index) => {
      const button = node("button", (index + 1) + ". " + step);
      button.disabled = index !== 0;
      button.addEventListener("click", async () => {
        if (index === 0) {
          if (plan.framed) {
            el("lesson-frame").hidden = false;
            el("lesson-frame").src = plan.source_url;
            say("lesson-beside", "The official page is open in the top half.");
          } else {
            window.open(plan.source_url, "_blank", "noopener");
            say("lesson-beside", plan.source_name + " will not sit inside a frame, so it opened beside this pad.");
          }
        }
        stepDone = index + 1;
        [...box.children].forEach((child, i) => { child.disabled = i !== stepDone; });
      });
      box.append(button);
    });
    say("lesson-result", "Follow the steps, one tap each.");
  }
  el("lesson-url").addEventListener("change", () => {
    planLesson().catch(error => say("lesson-result", error.message));
  });
  el("lesson-save").addEventListener("click", async () => {
    try {
      const result = await workspace("law_lesson", {
        rule_name: el("lesson-name").value, rule_number: el("lesson-number").value,
        source_url: el("lesson-url").value, paste: el("lesson-paste").value,
        paste_date_line: el("lesson-dateline").value, official_date_line: el("lesson-dateline").value,
        fetched_on: localDay(), today: localDay(),
        approved: true, online: navigator.onLine
      });
      say("lesson-result", result.line || result.status);
    } catch (error) { say("lesson-result", error.message); }
  });

  // --- papers
  async function showPapers() {
    const result = await workspace("papers");
    const counts = result.counts;
    say("paper-counts", "Received " + counts.received + ", stored " + counts.stored +
      ", read " + counts.read + ", not read yet " + counts.not_read_yet + ".");
    const list = el("paper-list");
    list.replaceChildren();
    for (const paper of result.papers) {
      const line = node("p", paper.plain_name + " — " + paper.line);
      list.append(line);
      if (paper.status === "NOT_READ") {
        const words = document.createElement("textarea");
        words.setAttribute("aria-label", "Words from " + paper.plain_name);
        const page = document.createElement("input");
        page.type = "number";
        page.min = "1";
        page.setAttribute("aria-label", "Page number");
        const save = node("button", "Save these words with the page number");
        save.addEventListener("click", async () => {
          try {
            await workspace("add_paper_typed", {paper_id: paper.paper_id, words: words.value, page_number: Number(page.value)});
            await showPapers();
          } catch (error) { say("paper-counts", error.message); }
        });
        list.append(words, page, save);
      }
    }
  }
  el("paper-add").addEventListener("click", async () => {
    const file = el("paper-file").files[0];
    if (!file) { say("paper-counts", "Choose a file first."); return; }
    try {
      const response = await fetch("/api/legal/app/upload", {
        method: "POST",
        headers: {"X-Case-Id": el("matter").value, "X-File-Name": encodeURIComponent(file.name),
                  "X-Plain-Title": encodeURIComponent(el("paper-title").value)},
        body: file
      });
      const result = await response.json();
      if (!response.ok) throw Error(result.reason || "Upload refused");
      say("paper-counts", result.line || result.status);
      await showPapers();
    } catch (error) { say("paper-counts", error.message); }
  });
  el("paper-paste-add").addEventListener("click", async () => {
    try {
      const result = await workspace("add_paper_text", {text: el("paper-paste").value,
        title: el("paper-title").value, filename: "pasted paper.txt"});
      say("paper-counts", result.line || result.status);
      await showPapers();
    } catch (error) { say("paper-counts", error.message); }
  });
  for (const [where, what] of [[el("matter"), "change"], [document, "case-ready"]]) where.addEventListener(what, () => { showPapers().catch(() => {}); });
})();

// B25 job 3 (apccs #599): the meaning check behind Ask. The person pastes
// two answers, from two different AI companies; they see the exact words
// and the plain reading side by side and tap yes; only then may a opened
// answer be kept. A second AI may object; it may never approve.
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text = "") => { const item = document.createElement(tag); item.textContent = text; return item; };
  const packet = el("packet");
  if (!packet) return;
  const box = node("div");
  const company1 = node("input"); company1.id = "company1"; company1.setAttribute("aria-label", "First answer's AI company");
  const company2 = node("input"); company2.id = "company2"; company2.setAttribute("aria-label", "Second answer's AI company");
  const saw = node("input"); saw.type = "checkbox"; saw.id = "sawSideBySide";
  const initials = node("input"); initials.id = "keepInitials"; initials.setAttribute("aria-label", "Your initials, to keep an opened answer");
  const meaning = node("button", "Check meaning");
  const keep = node("button", "Keep this answer"); keep.disabled = true;
  const out = node("article"); out.id = "meaning";
  const line = (label, field) => { const wrap = node("label", label); wrap.append(field); return wrap; };
  box.append(node("h2", "Meaning check"), line("First answer's AI company", company1),
    line("Second answer's AI company (a different company)", company2),
    line("I saw the exact words and the plain reading side by side, and the reading is right", saw),
    meaning, out, line("Your initials", initials), keep);
  packet.append(box);
  let request = null, lastGate = null;
  document.addEventListener("uclrcde:request", event => { request = event.detail; });
  meaning.addEventListener("click", async event => {
    event.preventDefault();
    out.replaceChildren(node("p", "Checking meaning..."));
    try {
      const matter = el("matter").value;
      const prepResponse = await fetch("/api/legal/app/workspace", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({op: "prepare", case_id: matter})});
      const prep = await prepResponse.json();
      if (!prepResponse.ok) throw Error(prep.reason || "Prepare the case first");
      const body = {op: "gate_check", case_id: matter,
        revision: prep.revision, question: el("question").value,
        phrases: el("phrase").value.split("\n").filter(Boolean),
        reply: el("reply").value, reply2: el("reply2").value,
        on_date: localDay(),
        company: company1.value, second_company: company2.value,
        person_confirmed: saw.checked};
      const response = await fetch("/api/legal/app/workspace", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
      const result = await response.json();
      if (!response.ok) throw Error(result.reason || "Request refused");
      lastGate = result.gate; request = body;
      const claim = result.gate.claim_gate;
      const lines = [node("strong", result.gate.label || claim.label)];
      for (const item of claim.display.exact_words_first) lines.push(node("blockquote", item.exact_words || ""));
      for (const item of claim.display.plain_reading_under) lines.push(node("p", item.says + " (" + item.marker + ")"));
      if (claim.status === "CLOSED") for (const f of claim.failed) lines.push(node("p", f.gate + ": " + f.why));
      keep.disabled = !(claim.status === "OPEN" && result.gate.status === "OPEN");
      out.replaceChildren(...lines);
    } catch (error) { out.replaceChildren(node("p", error.message)); }
  });
  keep.addEventListener("click", async event => {
    event.preventDefault();
    if (!request) return;
    const response = await fetch("/api/legal/app/workspace", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...request, op: "keep_answer", confirmed_by: initials.value})});
    const result = await response.json();
    out.append(node("p", response.ok ? "Saved. This question will not need researching twice." : (result.reason || "Could not save.")));
    if (response.ok) keep.disabled = true;
  });
})();

// B25 job 5a (apccs #601): Ask searches the passage index; each paper gets
// "Link to another paper", "Compare a later copy", its links and current
// version, and the scanned-page check. Blank pages are flagged now; weak
// scan lines wait for a scan reader this app does not have, and the panel
// says so.
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text = "") => { const item = document.createElement(tag); item.textContent = text; return item; };
  const api = async (path, data) => {
    const response = await fetch("/api/legal/" + path, {method: "POST",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
    const result = await response.json();
    if (!response.ok) throw Error(result.reason || "Request refused");
    return result;
  };
  const workspace = (op, data = {}) => api("app/workspace", {op, ...(window.__uclrcdePerson ? {person: window.__uclrcdePerson} : {}), case_id: el("matter").value, ...data});
  const field = (label, input) => { const wrap = node("label", label); wrap.append(input); return wrap; };
  const text = (id, label) => { const input = node("input"); input.id = id; input.setAttribute("aria-label", label); return input; };

  // --- Ask: passage search
  const ask = el("Ask");
  const searchBox = node("div");
  const query = text("passage-query", "Search your papers and laws");
  const searchGo = node("button", "Search your papers");
  const searchOut = node("div"); searchOut.id = "passage-results";
  searchBox.append(node("h2", "Search your papers"), field("Words to look for", query), searchGo, searchOut);
  ask.insertBefore(searchBox, ask.children[2] || null);
  searchGo.addEventListener("click", async () => {
    searchOut.replaceChildren(node("p", "Searching..."));
    try {
      const result = await workspace("passage_search", {query: query.value});
      const lines = (result.results || []).map(hit =>
        node("p", hit.doc_id + (hit.section ? " section " + hit.section : "") + ": " + hit.text.trim()));
      searchOut.replaceChildren(...(lines.length ? lines : [node("p", "Nothing in this case matches those words.")]));
    } catch (error) { searchOut.replaceChildren(node("p", error.message)); }
  });

  // --- Paper tools on Collect
  const panel = node("div"); panel.id = "paper-tools";
  const paperSel = node("select"); paperSel.id = "tool-paper"; paperSel.setAttribute("aria-label", "Paper");
  const otherSel = node("select"); otherSel.id = "tool-other"; otherSel.setAttribute("aria-label", "Other paper");
  const linkType = node("select"); linkType.id = "tool-link-type"; linkType.setAttribute("aria-label", "How the papers connect");
  for (const kind of ["supports_point", "contradicts_point", "exhibit_of", "cites", "applies"]) {
    const option = node("option", kind); option.value = kind; linkType.append(option);
  }
  const quote = node("textarea"); quote.id = "tool-quote"; quote.setAttribute("aria-label", "Exact words from the first paper that show the link");
  const linkGo = node("button", "Link to another paper");
  const showGo = node("button", "Show links and which version is current");
  const initials = text("tool-initials", "Your initials");
  const amendGo = node("button", "Mark the first paper as the new version of the second");
  const court = text("tool-court", "Court or registry named on the paper");
  const author = text("tool-author", "Who wrote or swore the paper");
  const received = text("tool-received", "Date received, like 2026-01-05");
  const later = node("textarea"); later.id = "tool-later"; later.setAttribute("aria-label", "The later copy's words");
  const custodyGo = node("button", "Compare a later copy");
  const scanText = node("textarea"); scanText.id = "tool-scan";
  scanText.setAttribute("aria-label", "Scanned pages: type each page's lines, and put === PAGE === on its own line between pages");
  const scanGo = node("button", "Check these scanned pages");
  const out = node("div"); out.id = "tool-out"; out.setAttribute("role", "status");
  const cardFields = () => ({card: {doc_type: "letter", court: court.value, jurisdiction: "BC",
    author_or_deponent: author.value, date_received: received.value, source: "me",
    text_status: "typed", pages: 1}});
  panel.append(node("h2", "Paper tools"), field("Paper", paperSel), field("Other paper", otherSel),
    field("How they connect", linkType), field("Exact words from the first paper that show the link", quote),
    linkGo, showGo, field("Your initials (to mark a new version)", initials), amendGo,
    field("Court or registry named on the paper", court), field("Who wrote or swore it", author),
    field("Date received, like 2026-01-05", received), field("The later copy's words", later), custodyGo,
    node("p", "Scanned pages: blank pages are flagged now. Weak scan lines are NOT CHECKED — this app has no scan reader yet."),
    field("Scanned pages (put === PAGE === on its own line between pages)", scanText), scanGo, out);
  el("papers").append(panel);
  const say = lines => out.replaceChildren(...(lines.length ? lines : ["There's nothing here yet."]).map(line => node("p", line)));
  async function fillPapers() {
    try {
      const result = await workspace("papers");
      for (const select of [paperSel, otherSel]) {
        select.replaceChildren();
        for (const paper of result.papers) {
          if (!paper.doc_id) continue;
          const option = node("option", paper.plain_name); option.value = paper.doc_id; select.append(option);
        }
      }
    } catch (error) { /* the Collect list shows its own errors */ }
  }
  el("matter").addEventListener("change", fillPapers);
  document.addEventListener("case-ready", fillPapers);
  linkGo.addEventListener("click", async () => {
    try {
      const result = await workspace("paper_link", {from_doc_id: paperSel.value, to_doc_id: otherSel.value,
        link_type: linkType.value, quote: quote.value});
      say(["Linked: " + result.link_id + " (" + result.link_status + "). A person still has to confirm it."]);
    } catch (error) { say([error.message]); }
  });
  showGo.addEventListener("click", async () => {
    try {
      const result = await workspace("paper_links", {doc_id: paperSel.value});
      const lines = result.links.map(link => link.from_doc_id + " -> " + link.to_ref + " (" + link.link_type + ")");
      lines.push(result.version.current ? "This is the current version." :
        "This version was replaced by " + (result.version.replaced_by_doc_id || "a newer paper") + ".");
      say(lines.length ? lines : ["No links yet."]);
    } catch (error) { say([error.message]); }
  });
  amendGo.addEventListener("click", async () => {
    try {
      const result = await workspace("paper_amend", {new_doc_id: paperSel.value, prior_doc_id: otherSel.value,
        initials: initials.value, confirmed_on: localDay(), ...cardFields()});
      say(["Recorded. The older paper now shows as replaced; the first paper is the current version."]);
    } catch (error) { say([error.message]); }
  });
  custodyGo.addEventListener("click", async () => {
    try {
      const result = await workspace("paper_custody", {doc_id: paperSel.value,
        candidate_text: later.value, ...cardFields()});
      say([result.status === "CUSTODY_OK" ? "The later copy matches the paper as it arrived." :
        "The later copy does NOT match the paper as it arrived."]);
    } catch (error) { say([error.message]); }
  });
  scanGo.addEventListener("click", async () => {
    const pages = [{page_index: 1, lines: []}];
    for (const line of scanText.value.split("\n")) {
      if (line.trim() === "=== PAGE ===") pages.push({page_index: pages.length + 1, lines: []});
      else if (line.trim()) pages[pages.length - 1].lines.push({text: line, confidence: null, kind: "TEXT"});
    }
    try {
      const result = await workspace("paper_scan_check", {pages});
      const lines = ["Blank pages: " + (result.blank_pages.length ? result.blank_pages.join(", ") : "none") + ".",
        result.scan_note];
      for (const need of result.needs_a_person || []) {
        lines.push("Page " + need.page_index + ": " + need.reason + ".");
      }
      say(lines);
    } catch (error) { say([error.message]); }
  });
})();

// B25 job 5b (apccs #601): the rest of the table — law currency, deadline
// rules, fact conflicts, privacy before copying, the case spine, loading a
// court route, the backup check and the case owner record.
(() => {
  const on = (target, task, event = "click") => target.addEventListener(event, async e => {
    e.preventDefault();
    el("error").textContent = "";
    try { await task(); } catch (error) { el("error").textContent = error.message; }
  });
  const el = id => document.getElementById(id);
  const node = (tag, text = "") => { const item = document.createElement(tag); item.textContent = text; return item; };
  const api = async (path, data) => {
    const response = await fetch("/api/legal/" + path, {method: "POST",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
    const result = await response.json();
    if (!response.ok) throw Error(result.reason || "Request refused");
    return result;
  };
  const workspace = (op, data = {}) => api("app/workspace",
    {op, case_id: el("matter").value, ...(window.__uclrcdePerson ? {person: window.__uclrcdePerson} : {}), ...data});
  const field = (label, input) => { const wrap = node("label", label); wrap.append(input); return wrap; };
  const textIn = label => { const input = node("input"); input.setAttribute("aria-label", label); return input; };
  const areaIn = label => { const input = node("textarea"); input.setAttribute("aria-label", label); return input; };
  const say = (out, lines) => out.replaceChildren(...(lines.length ? lines : ["There's nothing here yet."]).map(line => node("p", line)));

  // --- who is asking (row 1b) + the owner record, in Tools
  const tools = el("Tools");
  const ownerPanel = node("div");
  const personName = textIn("Your name");
  const useName = node("button", "Use this name on this device");
  const ownerGo = node("button", "Record me as this case's owner");
  const grantPerson = textIn("Person to give a role to");
  const grantRole = node("select"); grantRole.setAttribute("aria-label", "Role");
  for (const role of ["READER", "EDITOR", "OWNER", "NONE"]) { const o = node("option", role); o.value = role; grantRole.append(o); }
  const grantGo = node("button", "Give that role (owners only)");
  const viewTable = textIn("Table to look at"); viewTable.value = "source_documents";
  const viewCols = textIn("Columns, comma separated"); viewCols.value = "doc_id, title";
  const viewGo = node("button", "Look (read-only view)");
  const ownerOut = node("div"); ownerOut.setAttribute("role", "status");
  ownerPanel.append(node("h2", "Who may see this case"), field("Your name", personName), useName, ownerGo,
    field("Person to give a role to", grantPerson), field("Role", grantRole), grantGo,
    field("Table to look at", viewTable), field("Columns, comma separated", viewCols), viewGo, ownerOut);
  tools.append(ownerPanel);
  useName.addEventListener("click", () => { window.__uclrcdePerson = personName.value; say(ownerOut, ["Doors will now say you are " + personName.value + "."]); });
  ownerGo.addEventListener("click", async () => {
    try { const r = await workspace("case_owner", {person: personName.value});
      window.__uclrcdePerson = personName.value;
      say(ownerOut, ["Recorded: " + r.person + " is the owner of this case."]);
    } catch (e) { say(ownerOut, [e.message]); }
  });
  grantGo.addEventListener("click", async () => {
    try { const r = await workspace("case_grant", {person: grantPerson.value, role: grantRole.value,
        granted_by: window.__uclrcdePerson || personName.value});
      say(ownerOut, ["Roles now: " + JSON.stringify(r.roles)]);
    } catch (e) { say(ownerOut, [e.message]); }
  });
  viewGo.addEventListener("click", async () => {
    try { const r = await workspace("case_view", {person: window.__uclrcdePerson || personName.value,
        query: {table: viewTable.value, columns: viewCols.value.split(",").map(s => s.trim()).filter(Boolean), where: {}, limit: 50}});
      say(ownerOut, r.rows.map(row => JSON.stringify(row)));
    } catch (e) { say(ownerOut, [e.message]); }
  });

  // --- law currency (row 13d), in Tools
  const lawPanel = node("div");
  const lawDoc = textIn("The law's document ID");
  const lawGo = node("button", "How current is this law?");
  const lawOut = node("div"); lawOut.setAttribute("role", "status");
  lawPanel.append(node("h2", "Law currency"), field("The law's document ID", lawDoc), lawGo, lawOut);
  tools.append(lawPanel);
  lawGo.addEventListener("click", async () => {
    try { const r = await workspace("law_currency", {doc_id: lawDoc.value}); say(lawOut, [r.line]);
    } catch (e) { say(lawOut, [e.message]); }
  });

  // --- deadline rules (row 2a), in Tools
  const dlPanel = node("div");
  const dlId = textIn("Deadline ID"); const dlKind = textIn("Kind: reply, appeal, limitation or service");
  const dlForum = textIn("Forum"); const dlCite = textIn("Rule citation");
  const dlDoc = textIn("Document ID the rule is quoted from"); const dlQuote = areaIn("Exact quote from that document");
  const dlTrigger = textIn("What starts the count"); const dlDays = textIn("Number of days");
  const dlBy = textIn("Written by"); const dlRecord = node("button", "Record a deadline rule");
  const dlSignName = textIn("Lawyer's name, to sign"); const dlSign = node("button", "Record a lawyer's signature");
  const dlList = node("button", "List deadline rules");
  const dlOut = node("div"); dlOut.setAttribute("role", "status");
  dlPanel.append(node("h2", "Deadline rules"), field("Deadline ID", dlId), field("Kind", dlKind),
    field("Forum", dlForum), field("Rule citation", dlCite), field("Document ID", dlDoc),
    field("Exact quote", dlQuote), field("Trigger", dlTrigger), field("Days", dlDays),
    field("Written by", dlBy), dlRecord, field("Lawyer's name, to sign", dlSignName), dlSign, dlList, dlOut,
    node("p", "Every deadline rule says NOT CHECKED until a lawyer's signature is recorded for it."));
  tools.append(dlPanel);
  dlRecord.addEventListener("click", async () => {
    try { const r = await workspace("deadline_rule_record", {written_by: dlBy.value, entry: {
        deadline_id: dlId.value, kind: dlKind.value, forum: dlForum.value, rule_citation: dlCite.value,
        doc_id: dlDoc.value, quote: dlQuote.value, trigger: dlTrigger.value,
        period_value: Number(dlDays.value), period_unit: "days", counting_method: "calendar"}});
      say(dlOut, ["Recorded as " + r.status + " (version " + r.version + ")."]);
    } catch (e) { say(dlOut, [e.message]); }
  });
  dlSign.addEventListener("click", async () => {
    try { const r = await workspace("deadline_rule_sign", {deadline_id: dlId.value, version: 1,
        signed_by: {role: "lawyer", name: dlSignName.value}, signed_on: localDay()});
      say(dlOut, ["Signature: " + r.status + "."]);
    } catch (e) { say(dlOut, [e.message]); }
  });
  dlList.addEventListener("click", async () => {
    try { const r = await workspace("deadline_rules");
      say(dlOut, r.rules.map(rule => rule.deadline_id + " v" + rule.version + ": " + rule.status));
    } catch (e) { say(dlOut, [e.message]); }
  });

  // --- backup check (row 24b), in Tools
  const bkPanel = node("div");
  const bkPlace = textIn("Backup place name"); bkPlace.value = "phone";
  const bkFolder = textIn("Folder the copy is in");
  const bkManifest = textIn("Manifest number from recording a copy");
  const bkRecord = node("button", "Record this folder as a copy");
  const bkTest = node("button", "Test my backup");
  const bkOut = node("div"); bkOut.setAttribute("role", "status");
  const bkSettings = () => JSON.stringify({places: [{place: "phone", kind: "device", label: "This phone"},
    {place: "usb", kind: "removable", label: "USB stick"}], copies_wanted: 2});
  bkPanel.append(node("h2", "Backup"), field("Place", bkPlace), field("Folder", bkFolder),
    field("Manifest number", bkManifest), bkRecord, bkTest, bkOut,
    node("p", "The one-tap Test my backup button goes live with job 6. The check is wired now and runs from here."));
  tools.append(bkPanel);
  bkRecord.addEventListener("click", async () => {
    try { const r = await workspace("backup_record", {place: bkPlace.value, folder: bkFolder.value, settings_json: bkSettings()});
      bkManifest.value = String(r.manifest_id);
      say(bkOut, ["Recorded manifest " + r.manifest_id + " (" + r.file_count + " files)."]);
    } catch (e) { say(bkOut, [e.message]); }
  });
  bkTest.addEventListener("click", async () => {
    try { const r = await workspace("backup_test", {manifest_id: Number(bkManifest.value), place: bkPlace.value,
        copy_folder: bkFolder.value, settings_json: bkSettings()});
      say(bkOut, ["Backup test: " + r.result + ". " + r.button_note]);
    } catch (e) { say(bkOut, [e.message]); }
  });

  // --- conflicts (row 16a) and the spine (row 22a), in Prepare
  const prepare = el("Prepare");
  const cfPanel = node("div");
  const cfQuestions = areaIn("Questions for the fact intake, one per line");
  const cfStart = node("button", "Start the fact intake");
  const cfText = areaIn("A fact, in your own words"); const cfDate = textIn("Its date, like 2026-11-03, or blank");
  const cfAdd = node("button", "Add this fact and check it against the earlier ones");
  const cfList = node("button", "List conflicts");
  const cfOut = node("div"); cfOut.setAttribute("role", "status");
  let intakeId = null;
  cfPanel.append(node("h2", "Fact conflicts"), field("Questions, one per line", cfQuestions), cfStart,
    field("A fact", cfText), field("Its date", cfDate), cfAdd, cfList, cfOut,
    node("p", "The same words with a different date, number or amount are a CONFLICT, never the same fact. " +
      "Both sides are shown; you mark each one. Nothing is merged and no winner is picked. " +
      "A conflict nobody has looked at keeps Ready to ask off."));
  prepare.append(cfPanel);
  const showConflicts = conflicts => {
    cfOut.replaceChildren();
    for (const conflict of conflicts) {
      cfOut.append(node("p", conflict.kind + ": \"" + conflict.side_a.text + "\" (" + (conflict.side_a.source_ref || "no source") +
        ") against \"" + conflict.side_b.text + "\" (" + (conflict.side_b.source_ref || "no source") + ")" +
        (conflict.mark ? " — marked " + conflict.mark : " — not looked at yet")));
      if (!conflict.mark) for (const mark of ["explained", "disputed", "misread", "still_open"]) {
        const button = node("button", "Mark " + mark);
        button.addEventListener("click", async () => {
          try { await workspace("conflict_mark", {conflict_id: conflict.conflict_id, mark, marked_by: window.__uclrcdePerson || "person"});
            cfList.click();
          } catch (e) { cfOut.append(node("p", e.message)); }
        });
        cfOut.append(button);
      }
    }
    if (!conflicts.length) cfOut.append(node("p", "No conflicts recorded."));
  };
  cfStart.addEventListener("click", async () => {
    try { const r = await workspace("conflict_start", {questions: cfQuestions.value.split("\n").filter(Boolean)});
      intakeId = r.intake_id; say(cfOut, ["Intake " + intakeId + " started."]);
    } catch (e) { say(cfOut, [e.message]); }
  });
  cfAdd.addEventListener("click", async () => {
    try { const r = await workspace("conflict_add_fact", {intake_id: intakeId, fact: {
        text: cfText.value, event_date: cfDate.value, date_certainty: cfDate.value ? "exact" : "unknown",
        source_ref: "", parties: ["applicant"]}});
      say(cfOut, ["Fact " + r.fact_id + " added."].concat(r.flags.map(f => f.kind + " against fact " + f.other_fact_id)));
    } catch (e) { say(cfOut, [e.message]); }
  });
  cfList.addEventListener("click", async () => {
    try { const r = await workspace("conflict_list", {intake_id: intakeId}); showConflicts(r.conflicts);
    } catch (e) { say(cfOut, [e.message]); }
  });

  const spPanel = node("div");
  const spThread = textIn("Thread ID, like TH-01"); const spTitle = textIn("Thread title");
  const spAddThread = node("button", "Add a thread");
  const spDate = textIn("Event date, like 2026-11-03"); const spRef = textIn("Source: document ID and pinpoint");
  const spQuote = areaIn("Exact quote from that document"); const spWhy = textIn("Why it matters, one line");
  const spAddRow = node("button", "Add a timeline row");
  const spView = node("button", "Show this thread's timeline");
  const spSummary = areaIn("A summary: end every sentence with [THREAD TH-01 ROW T-0001]");
  const spCheck = node("button", "Check this summary");
  const spOut = node("div"); spOut.setAttribute("role", "status");
  spPanel.append(node("h2", "Case timeline"), field("Thread ID", spThread), field("Thread title", spTitle), spAddThread,
    field("Event date", spDate), field("Source", spRef), field("Exact quote", spQuote), field("Why it matters", spWhy),
    spAddRow, spView, field("Summary", spSummary), spCheck, spOut,
    node("p", "Every timeline row carries its quote. A summary sentence with no row behind it is refused."));
  prepare.append(spPanel);
  spAddThread.addEventListener("click", async () => {
    try { await workspace("spine_add_thread", {thread_id: spThread.value, kind: "issue", title: spTitle.value});
      say(spOut, ["Thread added."]);
    } catch (e) { say(spOut, [e.message]); }
  });
  spAddRow.addEventListener("click", async () => {
    try { const r = await workspace("spine_add_row", {row: {event_date: spDate.value, date_certainty: "exact",
        doc_date: spDate.value, source_ref: spRef.value, verbatim_quote: spQuote.value, doc_type: "email",
        parties: ["respondent"], threads: [spThread.value], significance: spWhy.value, links: []}});
      say(spOut, ["Row " + r.row_id + " added."]);
    } catch (e) { say(spOut, [e.message]); }
  });
  spView.addEventListener("click", async () => {
    try { const r = await workspace("spine_thread", {thread_id: spThread.value});
      say(spOut, r.rows.map(row => row.event_date + " — " + row.significance + " — \"" + (row.verbatim_quote || "") + "\""));
    } catch (e) { say(spOut, [e.message]); }
  });
  spCheck.addEventListener("click", async () => {
    try { const r = await workspace("spine_summary_check", {summary: spSummary.value});
      say(spOut, [r.status].concat(r.reasons.map(reason => reason.kind + ": " + reason.text)));
    } catch (e) { say(spOut, [e.message]); }
  });

  // --- load a court route (row 23c), in Steps
  const rtPanel = node("div");
  const rtMap = areaIn("The route file: procedure map JSON");
  const rtNotes = areaIn("The route notes JSON");
  const rtDeadlines = areaIn("Deadline rules JSON: a list of {entry, written_by}, or blank");
  const rtLoad = node("button", "Load a court route");
  const rtOut = node("div"); rtOut.setAttribute("role", "status");
  rtPanel.append(node("h2", "Load a court route"), field("Procedure map JSON", rtMap),
    field("Route notes JSON", rtNotes), field("Deadline rules JSON", rtDeadlines), rtLoad, rtOut,
    node("p", "One file with the steps, the notes, the forms and the deadline rules. " +
      "Everything loaded this way is NOT CHECKED until a lawyer signs it."));
  el("Steps").append(rtPanel);
  rtLoad.addEventListener("click", async () => {
    try { const r = await workspace("route_load", {map_json: rtMap.value,
        notes_json: rtNotes.value || null, deadline_rules: rtDeadlines.value ? JSON.parse(rtDeadlines.value) : []});
      say(rtOut, [r.line, "Map " + r.map.map_id + " version " + r.map.version + ": " + r.map.status + "."]);
    } catch (e) { say(rtOut, [e.message]); }
  });

  // --- privacy before Copy for manual sending (rows 20b/20c), in Ask
  const packetBox = el("packet");
  if (packetBox) {
    const pvPanel = node("div");
    const pvBy = textIn("Your name, to release the copy");
    const pvCheck = node("button", "Check for private details first");
    const pvCopy = node("button", "I looked — copy as it is");
    const pvRedact = node("button", "Copy with private parts taken out");
    const pvOut = node("div"); pvOut.setAttribute("role", "status");
    const pvRedacted = areaIn("The redacted copy");
    let requestId = null;
    pvPanel.append(node("h2", "Before this leaves"), field("Your name", pvBy), pvCheck, pvCopy, pvRedact, pvOut,
      field("The redacted copy", pvRedacted));
    packetBox.append(pvPanel);
    const packetText = () => el("exact").textContent;
    pvCheck.addEventListener("click", async () => {
      try { const r = await workspace("privacy_check", {text: packetText()});
        requestId = r.request_id; say(pvOut, [r.line]);
      } catch (e) { say(pvOut, [e.message]); }
    });
    pvCopy.addEventListener("click", async () => {
      try { const r = await workspace("privacy_release", {request_id: requestId, text: packetText(),
          reviewed_by: pvBy.value, accept_findings: true});
        say(pvOut, [r.allowed ? "Released by " + r.reviewed_by + ". Use the Copy button above." :
          "Not released: " + r.reason]);
      } catch (e) { say(pvOut, [e.message]); }
    });
    pvRedact.addEventListener("click", async () => {
      try { const r = await workspace("privacy_redact", {text: packetText()});
        pvRedacted.value = r.text; say(pvOut, ["Private parts taken out: " + JSON.stringify(r.replaced)]);
      } catch (e) { say(pvOut, [e.message]); }
    });
  }
  // B26 job 2a (apccs #607): the home page — ask in your own words,
  // the court-word list and who's who.
  const renderHomeAnswers = result => {
    const box = el("home-answers");
    box.replaceChildren();
    if (result.status === "REFUSED" || result.status === "NO_MATCH") {
      box.append(node("p", result.message));
      if (result.person) box.append(node("p", "A person who can help: " + result.person.name + (result.person.phone ? " — " + result.person.phone : "")));
      if (result.map && result.map.stops) box.append(node("p", "The map: " + result.map.stops.join(" · ")));
      return;
    }
    for (const shown of result.matched || []) {
      box.append(node("p", "Your words led here: “" + shown.everyday + "” — the law's words: " + shown.laws_words + " (" + shown.shown_as + ")."));
    }
    for (const answer of result.answers || []) {
      const item = node("article");
      item.append(node("h3", answer.rule));
      item.append(node("p", answer.text));
      item.append(node("p", "Date: " + answer.date));
      if (answer.matched_via) item.append(node("p", "Found by your words: " + answer.matched_via.everyday + " (" + answer.matched_via.shown_as + ")"));
      if (answer.guide) item.append(node("p", "A guide that explains it: " + answer.guide.name));
      if (answer.person) item.append(node("p", "A person who can help: " + answer.person.name));
      box.append(item);
    }
  };
  on(el("home-ask-go"), async () => {
    renderHomeAnswers(await workspace("home_ask", {question: el("home-q").value}));
  });
  const loadHomeLists = async () => {
    try {
      const glossary = await workspace("home_glossary");
      const box = el("home-glossary");
      box.replaceChildren();
      for (const entry of glossary.words || []) {
        const item = node("details");
        item.append(node("summary", entry.word), node("p", entry.meaning + " (Source: " + entry.source_name + " — " + entry.status + ".)"));
        box.append(item);
      }
      const whos = await workspace("home_whos_who");
      const people = el("home-whos");
      people.replaceChildren();
      for (const person of whos.people || []) {
        const item = node("article");
        item.append(node("h3", person.role), node("p", "Can tell you: " + person.can_tell_you), node("p", "Can't tell you: " + person.cannot_tell_you));
        people.append(item);
      }
    } catch (error) { /* the lists are read from this phone; a failed load leaves the sections empty */ }
  };
  const renderHome2b = async () => {
    try {
      const overview = await workspace("home_overview");
      const box = el("home-overview");
      box.replaceChildren();
      box.append(node("p", overview.stop_line));
      if (overview.next_step) box.append(node("p", "Next step: " + overview.next_step.title));
      box.append(node("p", overview.next_date ? "Next date recorded for this case." : "Next date: none recorded. Dates are not checked until a lawyer signs them."));
      for (const item of overview.missing || []) box.append(node("p", "Missing: " + (item.missing || JSON.stringify(item))));
      const list = await workspace("home_cases");
      const cases = el("home-cases");
      cases.replaceChildren();
      for (const item of list.cases || []) {
        const row = node("p");
        row.append(node("span", item.title + (item.closed ? " (closed)" : "") + (item.next_step ? " — next: " + item.next_step : "")));
        const button = node("button", item.closed ? "Open again" : "Close case");
        const caseId = item.case_id;
        const closed = item.closed;
        button.addEventListener("click", async () => { await workspace(closed ? "home_reopen" : "home_close", {case_id: caseId}); await renderHome2b(); });
        row.append(button);
        cases.append(row);
      }
      const findings = await workspace("home_findings");
      const found = el("home-findings");
      found.replaceChildren();
      for (const item of findings.findings || []) found.append(node("p", item.branch_id + ": " + item.finding + " (source: " + item.source + ")"));
    } catch (error) { /* no case selected yet */ }
  };
  on(el("home-restart-go"), async () => {
    const restart = await workspace("home_restart");
    el("home-restart").textContent = JSON.stringify(restart, null, 1);
  });
  on(el("home-chat-go"), async () => {
    const result = await workspace("home_chat_check", {copied_text: el("home-chat").value, question: el("home-chat-q").value});
    const out = el("home-chat-out");
    out.replaceChildren();
    if (!result.warning) { out.append(node("p", "This chat is not near the length where things start to be forgotten.")); return; }
    out.append(node("p", "This chat is long. The start of it is the first thing a chat forgets:"));
    for (const line of result.forgotten_first) out.append(node("p", line));
    out.append(node("p", "Start a fresh chat with this packet — rules first, your question last:"));
    const pre = node("pre"); pre.textContent = result.fresh_packet; out.append(pre);
  });
  on(el("home-branch-go"), async () => {
    const started = await workspace("home_branch_start", {note_text: el("home-note").value});
    el("home-branch-id").value = started.branch_id;
    note("Research branch " + started.branch_id + " started.");
  });
  on(el("home-finish-go"), async () => {
    const result = await workspace("home_branch_finish", {branch_id: el("home-branch-id").value, finding: el("home-finding").value, source: el("home-source").value});
    note(result.status === "RECORDED" ? "Finding recorded with its source." : "That branch already came back: " + result.finding);
    await renderHome2b();
  });
  // B26 job 3a (apccs #608): what do I have to prove?
  let proveSheetId = null;
  const renderProve = view => {
    proveSheetId = view.sheet_id;
    const box = el("prove-lines");
    box.replaceChildren();
    box.append(node("p", "The law, from " + view.doc_id + ", section " + view.section_label + " — split check: " + view.check_status));
    box.append(node("p", view.section_text));
    for (const line of view.lines || []) {
      const item = node("article");
      item.append(node("h3", "Line " + line.line_id));
      item.append(node("p", line.text));
      if (line.markers && line.markers.length) item.append(node("p", "Marked words: " + line.markers.join(", ")));
      if (line.join_to_next) item.append(node("p", "Joined to the next part by: " + line.join_to_next));
      if (line.needs_one_of) item.append(node("p", "Parts joined by 'or': you need one of " + line.needs_one_of.join(", ") + "."));
      item.append(node("p", "Proof state: " + line.status));
      box.append(item);
    }
    const holes = el("prove-holes");
    holes.replaceChildren();
    holes.append(node("h3", "Holes"));
    for (const id of (view.holes.lines_no_proof || [])) holes.append(node("p", "Line " + id + ": no proof yet"));
    for (const fact of (view.holes.facts_no_line || [])) holes.append(node("p", "A fact with no line: " + fact));
    for (const id of (view.holes.hearsay_lines || [])) holes.append(node("p", "Line " + id + ": proof rests on something somebody else said"));
    for (const noteText of (view.holes.or_notes || [])) holes.append(node("p", noteText));
    if (view.holes.bad_fact_flag) holes.append(node("p", view.holes.bad_fact_flag));
  };
  const loadProveOrder = async () => {
    try {
      const info = await workspace("prove_order");
      const box = el("prove-order");
      box.replaceChildren();
      box.append(node("p", info.picklist.name + " — date: " + (info.picklist.date || "not recorded") + ". Its own wording for a kind of order: " + info.picklist.wording_status + ". " + info.picklist.wording_note));
      box.append(node("p", "This court cannot order: " + info.cannot_order.join(", ") + ". (" + info.cannot_order_source + ")"));
    } catch (error) { /* no case selected yet */ }
  };
  on(el("prove-start-go"), async () => {
    renderProve(await workspace("prove_start", {order_wanted: el("prove-order-wanted").value, doc_id: el("prove-doc").value, section_label: el("prove-section").value}));
  });
  on(el("prove-entry-go"), async () => {
    renderProve(await workspace("prove_entry", {sheet_id: proveSheetId, line_id: el("prove-line-id").value, position: el("prove-position").value, why: el("prove-why").value, fact: el("prove-fact").value, proof: el("prove-proof").value, proof_kind: el("prove-proof-kind").value, witness: el("prove-witness").value, other_side_best: el("prove-other").value}));
  });
  on(el("prove-suggest-go"), async () => {
    const result = await workspace("prove_suggest", {sheet_id: proveSheetId, line_id: el("prove-line-id").value, suggested_fact: el("prove-suggest").value});
    const out = el("prove-suggest-out");
    out.replaceChildren();
    out.append(node("p", result.status === "REFUSED" ? result.reason : "Suggestion checked: that is one of your own facts. You decide whether it fits this line."));
  });
  on(el("prove-bad-go"), async () => {
    await workspace("prove_bad_fact", {sheet_id: proveSheetId, what: el("prove-bad-what").value, is_true: null, person_says: el("prove-bad-says").value});
    renderProve(await workspace("prove_sheet", {sheet_id: proveSheetId}));
  });
  on(el("prove-nobad-go"), async () => {
    await workspace("prove_no_bad_facts", {sheet_id: proveSheetId});
    renderProve(await workspace("prove_sheet", {sheet_id: proveSheetId}));
  });
  on(el("prove-print-go"), async () => {
    const printed = await workspace("prove_print", {sheet_id: proveSheetId});
    el("prove-print").textContent = printed.text;
  });
  // B26 job 3b (apccs #608): answer their paper, one point at a time.
  let answerPaperId = null;
  const renderAnswer = view => {
    answerPaperId = view.paper_id;
    const box = el("answer-points");
    box.replaceChildren();
    box.append(node("p", view.title + " — the order you want: " + view.order_wanted));
    for (const para of view.paragraphs || []) {
      const item = node("article");
      item.append(node("h3", "Point " + para.n));
      item.append(node("p", para.text));
      const entry = para.entry || {};
      if (entry.other_side_best) item.append(node("p", "The other side's best answer: " + entry.other_side_best));
      if (entry.position) item.append(node("p", "You say: " + entry.position));
      if (entry.line_id) item.append(node("p", "Touches line " + entry.line_id + " of the prove sheet."));
      if (entry.answer) item.append(node("p", "My answer: " + entry.answer));
      if (entry.proof) item.append(node("p", "My proof: " + entry.proof));
      if (entry.relevant === false) item.append(node("p", "Not relevant: one line in the response."));
      box.append(item);
    }
    for (const pair of view.conflicts || []) {
      const item = node("article");
      item.append(node("h3", "Two statements that do not match"));
      item.append(node("p", "They say: " + pair.they_say.text + " (" + pair.they_say.source + ")"));
      item.append(node("p", "This paper says: " + pair.paper_says.text + " (" + pair.paper_says.source + ")"));
      item.append(node("p", pair.note));
      box.append(item);
    }
  };
  on(el("answer-start-go"), async () => {
    const paragraphs = el("answer-paragraphs").value.split("\n").map(s => s.trim()).filter(Boolean);
    renderAnswer(await workspace("answer_start", {sheet_id: proveSheetId, title: el("answer-title").value, paragraphs}));
  });
  on(el("answer-point-go"), async () => {
    renderAnswer(await workspace("answer_point", {paper_id: answerPaperId, n: Number(el("answer-n").value), other_side_best: el("answer-best").value, position: el("answer-position").value, line_id: el("answer-line").value, answer: el("answer-answer").value, proof: el("answer-proof").value, relevant: true}));
  });
  on(el("answer-conflict-go"), async () => {
    await workspace("answer_conflict", {paper_id: answerPaperId, they_say: el("answer-they-say").value, they_source: el("answer-they-source").value, paper_says: el("answer-paper-says").value, paper_source: el("answer-paper-source").value});
    renderAnswer(await workspace("answer_view", {paper_id: answerPaperId}));
  });
  on(el("answer-law-go"), async () => {
    const result = await workspace("answer_law_check", {doc_id: el("answer-claim-doc").value, section_label: el("answer-claim-section").value, claim_text: el("answer-claim").value});
    const out = el("answer-law-out");
    out.replaceChildren();
    out.append(node("p", result.status + " — " + result.note));
    out.append(node("p", result.section_text));
  });
  on(el("answer-build-go"), async () => {
    const built = await workspace("answer_build", {paper_id: answerPaperId});
    const out = ["The order you want: " + built.order_wanted, "", "Points in dispute:"];
    for (const point of built.disputed || []) {
      out.push("Point " + point.n + " (" + point.position + (point.line_id ? ", line " + point.line_id : "") + "): " + point.their_text);
      out.push("  My answer: " + point.my_answer);
      out.push("  My proof: " + (point.my_proof || "no proof yet"));
      out.push("  The other side's best answer: " + point.other_side_best);
    }
    for (const item of built.not_relevant || []) out.push("Point " + item.n + ": " + item.line);
    out.push("", built.draft.text);
    el("answer-print").textContent = out.join("\n");
  });
  // B26 job 4a (apccs #609): does this count?
  const renderProof = view => {
    const box = el("proof-items");
    box.replaceChildren();
    for (const item of view.items || []) {
      const card = node("article");
      card.append(node("h3", item.title + " (" + item.kind + ")"));
      const a = item.answers || {};
      card.append(node("p", "Made by " + (a.made_by || "?") + (a.made_on ? ", " + a.made_on : "") + ". Saw it happen: " + (a.saw_it || "?") + ". Can come to court: " + (a.can_come || "not answered") + "."));
      if (a.line_id) card.append(node("p", "For line " + a.line_id + " of the prove sheet."));
      card.append(node("p", "Whole thing: " + (a.whole || "not answered") + ". Fact or opinion: " + (a.fact_or_opinion || "not answered") + "."));
      for (const flag of item.flags || []) {
        card.append(node("p", "FLAG: " + flag.text));
        card.append(node("p", flag.more));
        if (flag.source && flag.source.url) card.append(node("p", "Source: " + flag.source.name + " (" + flag.source.owner + ") — " + flag.source.url + " [" + flag.source.status + "]"));
      }
      if (!(item.flags || []).length) card.append(node("p", "No flags from these answers. That is not a ruling either: only a judge can say whether it counts."));
      box.append(card);
    }
  };
  const loadProofInfo = async () => {
    const info = await workspace("proof_info");
    const box = el("proof-sources");
    box.replaceChildren();
    box.append(node("p", info.ruling_line));
    for (const key of ["hearsay", "digital", "rule_171", "fam_13"]) {
      const s = (info.sources || {})[key] || {};
      if (s.name) box.append(node("p", s.name + " — " + s.owner + ". Checked " + (s.checked || "?") + ". " + s.status + ". " + (s.note || "")));
    }
  };
  on(el("proof-record-go"), async () => {
    const answers = {made_by: el("proof-made-by").value, made_on: el("proof-made-on").value, saw_it: el("proof-saw").value, can_come: el("proof-come").value, whole: el("proof-whole").value, fact_or_opinion: el("proof-factop").value, line_id: el("proof-line").value};
    if (answers.line_id) answers.sheet_id = proveSheetId;
    await workspace("proof_record", {title: el("proof-title").value, kind: el("proof-kind").value, answers});
    renderProof(await workspace("proof_view"));
  });
  loadProofInfo();
  // B26 job 4b (apccs #609): the package.
  let packageId = null;
  const renderPackage = view => {
    const box = el("package-view");
    box.replaceChildren();
    box.append(node("p", "Package state: " + view.status + (view.close_reason ? " — " + view.close_reason : "")));
    const d = view.deponent || {};
    box.append(node("p", "Affidavit of " + (d.name || "?") + ", " + (d.occupation || "?") + ", the " + (d.relationship || "?") + "."));
    for (const entry of view.facts || []) {
      box.append(node("p", (entry.source === "somebody else" ? "Told by " + entry.source_name + " (information and belief): " : "First-hand: ") + entry.fact));
    }
    for (const range of view.page_ranges || []) {
      box.append(node("p", "Exhibit " + range.letter + " — " + range.title + ": pages " + range.page_start + " to " + range.page_end + "."));
    }
    if (view.total_pages) box.append(node("p", "The whole package is " + view.total_pages + " pages (the limit is " + view.page_limit + ", exhibits included)."));
    for (const item of view.exhibits_not_mentioned || []) box.append(node("p", "FLAG: an exhibit in this package is never mentioned in the affidavit (proof number " + item + ")."));
    for (const item of view.mentions_without_exhibit || []) box.append(node("p", "FLAG: the affidavit mentions a piece of proof that is not an exhibit in this package (proof number " + item + ")."));
    if (view.paragraphs) {
      const pre = node("pre", view.paragraphs.map(p => p.text).join("\n\n"));
      box.append(pre);
    }
    box.append(node("p", view.registry_line + " " + view.never_line));
  };
  const loadPackageInfo = async () => {
    const info = await workspace("package_info");
    const box = el("package-sources");
    box.replaceChildren();
    box.append(node("p", info.never_line));
    for (const key of ["rule_171", "fam_13", "rule_173"]) {
      const s = (info.sources || {})[key] || {};
      if (s.name) box.append(node("p", s.name + " — " + s.owner + ". Checked " + (s.checked || "?") + ". " + s.status + ". " + (s.note || "")));
    }
  };
  on(el("package-start-go"), async () => {
    const started = await workspace("package_start", {sheet_id: proveSheetId, deponent: {name: el("package-name").value, address: el("package-address").value, occupation: el("package-occupation").value, relationship: el("package-relationship").value}});
    packageId = started.package_id;
    renderPackage(await workspace("package_view", {package_id: packageId}));
  });
  on(el("package-fact-go"), async () => {
    const data = {package_id: packageId, fact: el("package-fact").value, source: el("package-fact-source").value, source_name: el("package-source-name").value, belief: el("package-belief").value};
    const item = el("package-fact-exhibit").value;
    if (item) data.exhibit_item_id = Number(item);
    await workspace("package_fact", data);
    renderPackage(await workspace("package_view", {package_id: packageId}));
  });
  on(el("package-exhibit-go"), async () => {
    await workspace("package_exhibit", {package_id: packageId, item_id: Number(el("package-exhibit-item").value), pages: Number(el("package-exhibit-pages").value)});
    renderPackage(await workspace("package_view", {package_id: packageId}));
  });
  on(el("package-build-go"), async () => {
    await workspace("package_build", {package_id: packageId, affidavit_pages: Number(el("package-affidavit-pages").value)});
    renderPackage(await workspace("package_view", {package_id: packageId}));
  });
  on(el("package-checklist-go"), async () => {
    const recipients = el("package-recipients").value.split("\n").map(s => s.trim()).filter(Boolean);
    const list = await workspace("package_checklist", {package_id: packageId, recipients, ticks: {signed_in_front: el("package-tick-signed").checked, copies_enough: el("package-tick-copies").checked, proof_they_got_it: el("package-tick-proof").checked}});
    const out = ["Ready to hand in? " + (list.ready ? "Yes — every line checks out." : "Not yet.")];
    for (const item of list.items || []) out.push((item.ok ? "[x] " : "[ ] ") + item.label + " (checked by " + item.checked_by + ")");
    out.push("", list.registry_line, list.never_line);
    el("package-checklist").textContent = out.join("\n");
  });
  // B26 job 5 (apccs #610): be ready for anything that could happen.
  const renderPrepCards = view => {
    const box = el("prep-cards");
    box.replaceChildren();
    for (const card of view.cards || []) {
      const article = node("article");
      article.append(node("h3", card.title));
      article.append(node("p", card.banner + " (" + card.when + ", stop " + card.stop_number + " on the map)"));
      article.append(node("p", card.know));
      if (card.source) {
        article.append(node("p", "Source: " + card.source.name + " — " + card.source.owner + ". Checked " + (card.source.checked || "?") + ". " + card.source.status + "."));
        article.append(node("p", "Where to check it: " + card.check));
      } else {
        article.append(node("p", "No source found yet. " + card.check + "."));
      }
      if (card.person) article.append(node("p", "A person to call: " + card.person.name + " (" + card.person.owner + ") — " + card.person.note));
      (card.ready || []).forEach((tick, index) => {
        const label = node("label");
        const box2 = node("input");
        box2.type = "checkbox";
        box2.checked = !!(card.ticks || [])[index];
        box2.addEventListener("change", async () => { await workspace("prep_tick", {card_id: card.card_id, tick: index, done: box2.checked}); });
        label.append(box2, document.createTextNode(" " + tick));
        article.append(label);
      });
      const words = node("textarea");
      words.rows = 2;
      words.maxLength = 600;
      words.value = card.own_words || "";
      words.setAttribute("aria-label", "Your own words for: " + card.title);
      article.append(words);
      const save = node("button", "Save my own words");
      save.addEventListener("click", async () => { await workspace("prep_own_words", {card_id: card.card_id, text: words.value}); await loadPrepCards(); });
      article.append(save);
      const pickLabel = node("label");
      const pick = node("input");
      pick.type = "checkbox";
      pick.checked = !!card.picked;
      pick.addEventListener("change", async () => { await workspace("prep_pick", {card_id: card.card_id, picked: pick.checked}); });
      pickLabel.append(pick, document.createTextNode(" This fits my case"));
      article.append(pickLabel);
      box.append(article);
    }
  };
  const loadPrepCards = async () => {
    renderPrepCards(await workspace("prep_cards", {only_fits: el("prep-fit-only").checked}));
  };
  const loadPrepInfo = async () => {
    const info = await workspace("prep_info");
    const box = el("prep-sources");
    box.replaceChildren();
    box.append(node("p", info.note));
    for (const key of Object.keys(info.sources || {})) {
      const s = info.sources[key];
      box.append(node("p", s.name + " — " + s.owner + ". " + s.status + ". " + (s.note || "")));
    }
    const select = el("prep-question");
    select.replaceChildren();
    for (const q of info.questions || []) {
      const option = node("option", q);
      option.value = q;
      select.append(option);
    }
    const words = el("prep-words");
    words.replaceChildren();
    words.append(node("p", (info.words || []).join(", ")));
  };
  on(el("prep-load-go"), loadPrepCards);
  on(el("prep-fit-only"), loadPrepCards);
  on(el("prep-practice-go"), async () => {
    const result = await workspace("prep_practice", {question: el("prep-question").value, answer: el("prep-answer").value});
    const out = [result.note, "", "Matches your confirmed facts:"];
    for (const item of result.in_facts || []) out.push("  " + item.kind + ": " + item.text);
    if (!(result.in_facts || []).length) out.push("  (none found)");
    out.push("Not in your confirmed facts:");
    for (const item of result.not_in_facts || []) out.push("  " + item.kind + ": " + item.text);
    if (!(result.not_in_facts || []).length) out.push("  (none)");
    el("prep-practice-result").textContent = out.join("\n");
  });
  on(el("prep-print-go"), async () => {
    const points = el("prep-points").value.split("\n").map(s => s.trim()).filter(Boolean);
    const papers = el("prep-papers").value.split("\n").map(s => s.trim()).filter(Boolean);
    const built = await workspace("prep_print", {order_wanted: el("prep-order-wanted").value, points, paper_locations: papers, other_side_best: el("prep-other-best").value});
    el("prep-print-page1").textContent = built.pages[0];
    el("prep-print-page2").textContent = built.pages[1];
  });
  on(el("prep-note-go"), async () => {
    await workspace("prep_note", {words: el("prep-note-words").value, said_by: el("prep-note-saidby").value, decided: el("prep-note-decided").value, from_memory: el("prep-note-memory").checked});
    await loadPrepAfter();
  });
  on(el("prep-order-go"), async () => {
    const dates = el("prep-order-dates").value.split("\n").map(s => s.trim()).filter(Boolean).map(line => {
      const parts = line.split("|");
      return {date: (parts[0] || "").trim(), comes_from: (parts[1] || "").trim()};
    });
    await workspace("prep_order", {what_it_says: el("prep-order-says").value, from_when: el("prep-order-from").value, dates});
    await loadPrepAfter();
  });
  const loadPrepAfter = async () => {
    const view = await workspace("prep_after", {});
    const out = [];
    for (const note of view.notes || []) {
      out.push("Note (" + note.words_kind + "): " + note.words);
      out.push("  Said by: " + note.said_by + ". Decided: " + note.decided);
    }
    for (const order of view.orders || []) {
      out.push("Order: " + order.what_it_says);
      out.push("  From when: " + order.from_when);
      for (const d of order.dates || []) out.push("  Date " + d.date + " — comes from: " + d.comes_from);
    }
    el("prep-after-view").textContent = out.join("\n") || "(nothing kept yet)";
  };
  on(el("prep-after-go"), loadPrepAfter);
  loadPrepInfo();
  // B26 job 6 (apccs #611): one drive that brings everything back.
  on(el("drive-status-go"), async () => {
    const view = await workspace("drive_status", {drive_dir: el("drive-dir").value});
    el("drive-status").textContent = (view.lines || []).join("\n");
  });
  on(el("drive-make-go"), async () => {
    const made = await workspace("drive_make", {drive_dir: el("drive-dir").value, passphrase: el("drive-words").value});
    el("drive-words").value = "";
    el("drive-make-result").textContent = made.status + ": " + (made.cases || []).length + " case(s), " + made.files + " sealed file(s), " + made.total_bytes + " bytes. Now check: is my drive ready?";
  });
  on(el("drive-restore-go"), async () => {
    const back = await workspace("drive_restore", {drive_dir: el("drive-dir").value, passphrase: el("drive-words").value, target_db: el("drive-target").value});
    el("drive-words").value = "";
    const out = [back.status + ": brought back " + (back.restored || []).join(", ") + "."];
    if ((back.damaged || []).length) out.push("Damaged, not brought back: " + back.damaged.join(", ") + ".");
    for (const problem of back.problems || []) out.push(problem);
    out.push("Still needs the internet or a new sign-in: " + (back.needs_internet || []).join("; ") + ".");
    el("drive-restore-result").textContent = out.join("\n");
  });
  // B26 job 7 (apccs #612): say what it is, and the small ones.
  on(el("say-lawyer-go"), async () => {
    const view = await workspace("say_lawyer", {});
    const box = el("say-lawyer");
    box.replaceChildren();
    for (const entry of view.entries || []) {
      const article = node("article");
      article.append(node("h4", entry.situation));
      article.append(node("p", "Why: " + entry.reason));
      article.append(node("p", "Who to call today: " + entry.who));
      article.append(node("p", "From: " + entry.source.name + " — " + entry.source.owner + " (" + entry.source.url + ", checked " + entry.source.checked + ")."));
      box.append(article);
    }
    box.append(node("p", view.note));
  });
  on(el("say-trust-go"), async () => {
    const view = await workspace("say_trust", {entry_id: el("say-trust-id").value});
    el("say-trust").textContent = (view.checks || []).map(c => c.check + " " + c.answer).join("\n") + "\n" + view.rule;
  });
  on(el("say-feedback-go"), async () => {
    const view = await workspace("say_feedback", {text: el("say-feedback").value, names: el("say-feedback-names").value, terms: el("say-feedback-terms").value});
    el("say-feedback-preview").textContent = view.send_text + "\n\n" + view.note;
  });
  loadPackageInfo();
  loadProveOrder();
  loadHomeLists();
  document.addEventListener("case-ready", renderHome2b);
})();
