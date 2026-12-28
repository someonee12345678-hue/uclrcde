"use strict";
(function () {
  const SVG_NS = ["http", "//www.w3.org/2000/svg"].join(":");
  const QUESTIONS = [
    ["liberty", "Could you be held in custody or jailed, for example because of a warrant or a contempt application?"],
    ["children", "Is there an urgent matter about children, such as parenting time, child protection or a removal?"],
    ["contempt", "Has someone applied to find you in contempt of court?"],
    ["strike", "Has someone applied to strike out or dismiss your case or your reply?"]
  ];

  function make(tag, text, attrs) {
    const node = document.createElement(tag);
    if (text) { node.textContent = text; }
    Object.keys(attrs || {}).forEach(function (name) { node.setAttribute(name, attrs[name]); });
    return node;
  }

  function field(parent, id, labelText, tag, attrs) {
    const label = make("label", labelText, { for: id });
    const input = make(tag || "input", "", Object.assign({ id: id }, attrs || {}));
    parent.appendChild(label);
    parent.appendChild(input);
    return input;
  }

  function button(parent, text, handler) {
    const node = make("button", text, { type: "button" });
    node.addEventListener("click", handler);
    parent.appendChild(node);
    return node;
  }

  function lines(parent, items) {
    parent.replaceChildren();
    items.forEach(function (text) { parent.appendChild(make("p", text)); });
  }

  function today() {
    const now = new Date();
    return [now.getFullYear(), String(now.getMonth() + 1).padStart(2, "0"), String(now.getDate()).padStart(2, "0")].join("-");
  }

  function mount(section, api) {
    const q = function (name, value) { return name + "=" + encodeURIComponent(value); };
    const status = make("p", "", { role: "status" });
    const ids = make("div");
    const caseInput = field(ids, "rt-case", "Matter id", "input", { type: "text", maxlength: "40" });
    const mapInput = field(ids, "rt-map", "Procedure map id", "input", { type: "text", maxlength: "64" });
    const where = make("p");
    const chart = make("div");
    const stepList = make("div");
    const verifyBox = make("div");
    const filing = make("div");
    const checklistBox = make("div");
    const serviceBox = make("div");
    const urgentBox = make("div");
    let checklist = null;
    let filingStep = "";

    function fail(error) { status.textContent = String(error.message || error); }
    function ids2() { return { case_id: caseInput.value.trim(), map_id: mapInput.value.trim() }; }

    function drawChart(flow) {
      chart.replaceChildren();
      chart.appendChild(make("h4", "Court route"));
      const svg = document.createElementNS(SVG_NS, "svg");
      svg.setAttribute("viewBox", "0 0 " + flow.width + " " + flow.height);
      svg.setAttribute("width", "100%");
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", "Court route flowchart: " + flow.boxes.map(function (b) { return b.label; }).join("; "));
      const centre = {};
      flow.boxes.forEach(function (box) {
        const rect = document.createElementNS(SVG_NS, "rect");
        ["x", "y", "width", "height"].forEach(function (name, i) { rect.setAttribute(name, [box.x, box.y, box.w, box.h][i]); });
        rect.setAttribute("fill", box.state === "DONE" ? "#dddddd" : "#ffffff");
        rect.setAttribute("stroke", "#111111");
        rect.setAttribute("stroke-width", box.state === "NEXT" ? "4" : "2");
        svg.appendChild(rect);
        const label = document.createElementNS(SVG_NS, "text");
        label.setAttribute("x", box.x + 8);
        label.setAttribute("y", box.y + 29);
        label.setAttribute("font-size", "14");
        label.textContent = box.label;
        svg.appendChild(label);
        centre[box.step_id] = box;
      });
      flow.arrows.forEach(function (arrow) {
        const from = centre[arrow.from];
        const to = centre[arrow.to];
        const line = document.createElementNS(SVG_NS, "line");
        line.setAttribute("x1", from.x + from.w / 2);
        line.setAttribute("y1", from.y + from.h);
        line.setAttribute("x2", to.x + to.w / 2);
        line.setAttribute("y2", to.y);
        line.setAttribute("stroke", "#111111");
        line.setAttribute("stroke-width", "2");
        svg.appendChild(line);
      });
      chart.appendChild(svg);
    }

    function drawSteps(steps) {
      stepList.replaceChildren();
      steps.forEach(function (step) {
        const box = make("div");
        box.appendChild(make("h4", step.name + " - " + step.state + " (" + step.phase + ")"));
        const explain = make("p", step.explain.length ? step.explain[0] : "No explanation in the route notes yet: NOT CHECKED.");
        box.appendChild(explain);
        let shown = 1;
        if (step.explain.length > 1) {
          const more = button(box, "More", function () {
            if (shown < step.explain.length) {
              box.insertBefore(make("p", step.explain[shown]), more);
              shown += 1;
            }
            if (shown >= step.explain.length) { more.hidden = true; }
          });
        }
        step.costs_and_penalties.forEach(function (cost) {
          box.appendChild(make("p", cost.line ? cost.line : cost.text + " Source: " + cost.document_title + ': "' + cost.quote + '"'));
        });
        step.if_unfair.forEach(function (item) { box.appendChild(make("p", "If it seemed unfair: " + item.text)); });
        stepList.appendChild(box);
      });
    }

    function drawView(view) {
      where.textContent = "Where you are: " + (typeof view.where_you_are === "string" ? view.where_you_are
        : view.where_you_are.name + " (" + view.where_you_are.step_id + ") is next.");
      drawChart(view.flowchart);
      drawSteps(view.steps);
      verifyBox.replaceChildren();
      button(verifyBox, "Verify", function () {
        const items = view.verify.lines.slice();
        items.push(view.verify.missing.length ? "Missing steps: " + view.verify.missing.join(", ") : "No missing steps.");
        items.push(view.verify.out_of_order.length ? "Steps done out of order: " + view.verify.out_of_order.map(function (o) { return o.step_id; }).join(", ") : "No steps out of order.");
        items.push(view.verify.all_steps_checked ? "Everything is checked." : "Not everything is checked yet.");
        items.push(view.map_review_line);
        items.push(view.notes_review_line);
        const out = make("div");
        lines(out, items);
        verifyBox.appendChild(out);
      });
    }

    function drawChecklist(state) {
      checklist = state;
      checklistBox.replaceChildren();
      checklistBox.appendChild(make("h4", "Filing checklist: " + state.done_count + " of " + state.total + " done"));
      const list = make("ul");
      const picker = make("select", "", { id: "rt-item" });
      state.items.forEach(function (item) {
        const row = make("li");
        const label = make("label");
        const box = make("input", "", { type: "checkbox" });
        box.checked = item.done;
        box.addEventListener("change", function () { send(box.checked ? "TICK" : "UNTICK", item.item_id, ""); });
        label.appendChild(box);
        label.appendChild(document.createTextNode((item.done ? "Done: " : "To do: ") + item.text));
        row.appendChild(label);
        list.appendChild(row);
        picker.appendChild(make("option", item.item_id + ": " + item.text, { value: item.item_id }));
      });
      checklistBox.appendChild(list);
      checklistBox.appendChild(make("label", "Item to change", { for: "rt-item" }));
      checklistBox.appendChild(picker);
      const text = field(checklistBox, "rt-item-text", "Item text", "input", { type: "text", maxlength: "300" });
      button(checklistBox, "Add", function () { send("ADD", "U" + Date.now().toString(36).toUpperCase(), text.value); });
      button(checklistBox, "Edit", function () { send("EDIT", picker.value, text.value); });
      button(checklistBox, "Remove", function () { send("REMOVE", picker.value, ""); });
      button(checklistBox, "Reset", function () { send("RESET", "", ""); });
      button(checklistBox, "Retire list", function () { send("RETIRE", "", ""); });
      button(checklistBox, "Print", function () { window.print(); });
      button(checklistBox, "Save", function () {
        const blob = new Blob([state.print_text], { type: "text/plain" });
        const link = make("a", "Download checklist", { download: "filing-checklist.txt", href: URL.createObjectURL(blob) });
        checklistBox.appendChild(link);
        link.click();
      });
    }

    function send(kind, itemId, text) {
      const base = ids2();
      api.post("checklist", { case_id: base.case_id, map_id: base.map_id, step_id: filingStep,
        event: { kind: kind, item_id: itemId, text: text }, at: new Date().toISOString() })
        .then(function () { return loadFiling(); }).catch(fail);
    }

    function drawFiling(guide) {
      filing.replaceChildren();
      checklistBox.replaceChildren();
      filing.appendChild(make("h4", "Filing box"));
      if (guide.status === "ALL_DONE") {
        filing.appendChild(make("p", "All steps are done."));
        return;
      }
      filingStep = guide.step_id;
      lines(filing.appendChild(make("div")), [
        "Step: " + guide.name, "What to file: " + guide.what, "Where: " + guide.where, "How: " + guide.how,
        "When: " + guide.when.line].concat(guide.when.uncertain_lines || []).concat(guide.review_lines));
      const explore = make("div");
      explore.appendChild(make("h4", "Explore"));
      lines(explore, guide.explore.length ? guide.explore : ["Nothing to explore in the route notes yet."]);
      filing.appendChild(explore);
      drawChecklist(guide.checklist);
    }

    function loadFiling() {
      const base = ids2();
      return api.get("filing?" + q("case_id", base.case_id) + "&" + q("map_id", base.map_id)).then(drawFiling);
    }

    function loadService() {
      return api.get("service?" + q("case_id", ids2().case_id)).then(function (result) {
        const list = make("div");
        lines(list, result.proofs.length ? result.proofs.map(function (p) {
          return "Served " + p.proof.document_doc_id + " by " + p.proof.method + " on " + p.proof.served_on + " (you entered this).";
        }) : ["No service is recorded yet."]);
        serviceBox.querySelectorAll(".rt-list").forEach(function (old) { old.remove(); });
        list.className = "rt-list";
        serviceBox.appendChild(list);
      });
    }

    function load() {
      const base = ids2();
      status.textContent = "Loading.";
      api.get("view?" + q("case_id", base.case_id) + "&" + q("map_id", base.map_id)).then(drawView)
        .then(loadFiling).then(loadService).then(function () { status.textContent = "Loaded."; }).catch(fail);
    }

    button(ids, "Load route", load);

    const doneBox = make("div");
    doneBox.appendChild(make("h4", "Mark a step"));
    const stepId = field(doneBox, "rt-done-step", "Step id", "input", { type: "text", maxlength: "32" });
    const doneOn = field(doneBox, "rt-done-on", "Date done (you enter it)", "input", { type: "date" });
    const proofDoc = field(doneBox, "rt-proof-doc", "Proof document id (if the step needs one)", "input", { type: "text", maxlength: "64" });
    const proofQuote = field(doneBox, "rt-proof-quote", "Proof quote, word for word", "input", { type: "text", maxlength: "600" });
    function mark(kind) {
      const base = ids2();
      const event = kind === "DONE"
        ? { kind: kind, step_id: stepId.value.trim(), done_on: doneOn.value, proof_doc_id: proofDoc.value.trim() || null, proof_quote: proofQuote.value.trim() || null }
        : { kind: kind, step_id: stepId.value.trim(), done_on: null, proof_doc_id: null, proof_quote: null };
      api.post("done", { case_id: base.case_id, map_id: base.map_id, event: event, at: new Date().toISOString() }).then(load).catch(fail);
    }
    button(doneBox, "Mark done", function () { mark("DONE"); });
    button(doneBox, "Mark not done", function () { mark("UNDONE"); });

    serviceBox.appendChild(make("h4", "Proof of service"));
    const sStep = field(serviceBox, "rt-svc-step", "Step id", "input", { type: "text", maxlength: "32" });
    const sDoc = field(serviceBox, "rt-svc-doc", "Document id", "input", { type: "text", maxlength: "64" });
    const sMethod = field(serviceBox, "rt-svc-method", "Method (as listed in the route notes)", "input", { type: "text", maxlength: "120" });
    const sOn = field(serviceBox, "rt-svc-on", "Served on (you enter it)", "input", { type: "date" });
    const sBy = field(serviceBox, "rt-svc-by", "Served by (letters only)", "input", { type: "text", maxlength: "8" });
    const sRole = field(serviceBox, "rt-svc-role", "Recipient role", "input", { type: "text", maxlength: "60" });
    const sOut = make("p");
    button(serviceBox, "Record service", function () {
      const base = ids2();
      api.post("service", { case_id: base.case_id, map_id: base.map_id, at: new Date().toISOString(), proof: {
        step_id: sStep.value.trim(), document_doc_id: sDoc.value.trim(), method: sMethod.value.trim(),
        served_on: sOn.value, served_by: sBy.value.trim(), recipient_role: sRole.value.trim() } })
        .then(function (result) { sOut.textContent = result.line; return loadService(); }).catch(fail);
    });
    serviceBox.appendChild(sOut);

    urgentBox.appendChild(make("h4", "Urgent help check"));
    const selects = {};
    QUESTIONS.forEach(function (pair) {
      const select = field(urgentBox, "rt-urgent-" + pair[0], pair[1], "select");
      ["NO", "YES", "NOT_SURE"].forEach(function (value) { select.appendChild(make("option", value, { value: value })); });
      selects[pair[0]] = select;
    });
    const urgentOut = make("div");
    button(urgentBox, "Check", function () {
      const base = ids2();
      const answers = {};
      Object.keys(selects).forEach(function (key) { answers[key] = selects[key].value; });
      api.post("urgent", { case_id: base.case_id, map_id: base.map_id, answers: answers, today: today(), settings: {} })
        .then(function (result) {
          lines(urgentOut, [result.line].concat(result.flags.map(function (flag) { return flag.line; })));
        }).catch(fail);
    });
    urgentBox.appendChild(urgentOut);

    [status, ids, where, chart, stepList, verifyBox, doneBox, filing, checklistBox, serviceBox, urgentBox].forEach(function (node) {
      section.appendChild(node);
    });
  }

  window.uclrcdeScreens.register("route", mount);
})();
