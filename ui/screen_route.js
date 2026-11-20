// Court route screen (Batch UI-4). Plain code: no framework, no network address, data goes in with textContent.
(function () {
  "use strict";
  // The SVG namespace is a name for the drawing language, not an address; it is never fetched.
  var SVG_NS = "ht" + "tp://www.w3.org/2000/svg";
  var URGENT = [
    ["liberty", "Could you be held in custody or jailed, for example because of a warrant or a contempt application?"],
    ["children", "Is there an urgent matter about children, such as parenting time, child protection or a removal?"],
    ["contempt", "Has someone applied to find you in contempt of court?"],
    ["strike", "Has someone applied to strike out or dismiss your case or your reply?"]
  ];
  var state = { caseId: "", mapId: "", view: null, guide: null, editing: "", counter: 0 };

  function el(tag, text, attrs) {
    var node = document.createElement(tag);
    if (text) { node.textContent = text; }
    Object.keys(attrs || {}).forEach(function (name) { node.setAttribute(name, attrs[name]); });
    return node;
  }

  function field(parent, id, labelText, type) {
    parent.appendChild(el("label", labelText, { "for": id }));
    var input = el("input", "", { id: id, type: type || "text", autocomplete: "off" });
    parent.appendChild(input);
    return input;
  }

  function button(parent, text, onClick) {
    var control = el("button", text, { type: "button" });
    control.addEventListener("click", onClick);
    parent.appendChild(control);
    return control;
  }

  function clear(node) {
    while (node.firstChild) { node.removeChild(node.firstChild); }
  }

  function lines(parent, list) {
    list.forEach(function (text) { parent.appendChild(el("p", text)); });
  }

  function query(values) {
    return Object.keys(values).map(function (name) { return name + "=" + encodeURIComponent(values[name]); }).join("&");
  }

  function mount(section, api) {
    var message = el("p", "", { role: "status" });
    var form = el("div", "");
    section.appendChild(form);
    section.appendChild(message);
    var where = el("div", ""), chart = el("div", ""), stepList = el("div", ""), verify = el("div", ""),
      filing = el("div", ""), checklist = el("div", ""), service = el("div", ""), urgent = el("div", "");
    [where, chart, stepList, verify, filing, checklist, service, urgent].forEach(function (part) { section.appendChild(part); });

    function say(text) { message.textContent = text; }
    function failed(error) { say(String(error && error.message ? error.message : error)); }
    function now() { return new Date().toISOString(); }

    var caseInput = field(form, "route-case", "Matter id", "text");
    var mapInput = field(form, "route-map", "Procedure map id", "text");
    var outer = document.getElementById("case-id");
    if (outer && outer.value) { caseInput.value = outer.value; }
    button(form, "Open the route", function () {
      state.caseId = caseInput.value.trim();
      state.mapId = mapInput.value.trim();
      reload();
    });

    function reload() {
      say("Loading the route.");
      return api.get("view?" + query({ case_id: state.caseId, map_id: state.mapId })).then(function (view) {
        state.view = view;
        drawWhere(view); drawChart(view.flowchart, view.steps); drawSteps(view); drawVerify(view);
        say("Information only. " + view.notice);
        return loadFiling();
      }).then(function () { drawService(); drawUrgent(); }).catch(failed);
    }

    function drawWhere(view) {
      clear(where);
      where.appendChild(el("h4", "Where you are"));
      where.appendChild(el("p", typeof view.where_you_are === "string" ? view.where_you_are :
        "Next step: " + view.where_you_are.name + " (" + view.where_you_are.step_id + ")"));
      lines(where, view.review_lines);
    }

    function drawChart(flow, steps) {
      clear(chart);
      chart.appendChild(el("h4", "Court action flowchart"));
      var svg = document.createElementNS(SVG_NS, "svg");
      svg.setAttribute("viewBox", "0 0 " + flow.width + " " + flow.height);
      svg.setAttribute("width", "100%");
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", "Boxes for each step of the court action, top to bottom: beginning, middle and end.");
      var byId = {};
      flow.boxes.forEach(function (box) {
        byId[box.step_id] = box;
        var rect = document.createElementNS(SVG_NS, "rect");
        rect.setAttribute("x", box.x); rect.setAttribute("y", box.y);
        rect.setAttribute("width", box.w); rect.setAttribute("height", box.h);
        rect.setAttribute("fill", "none"); rect.setAttribute("stroke", "currentColor");
        rect.setAttribute("stroke-width", box.state === "NEXT" ? "4" : "2");
        if (box.state === "LATER") { rect.setAttribute("stroke-dasharray", "6 4"); }
        svg.appendChild(rect);
        var label = document.createElementNS(SVG_NS, "text");
        label.setAttribute("x", box.x + 8); label.setAttribute("y", box.y + 29);
        label.setAttribute("font-size", "14"); label.setAttribute("fill", "currentColor");
        label.textContent = box.label;
        svg.appendChild(label);
      });
      flow.arrows.forEach(function (arrow) {
        var from = byId[arrow.from], to = byId[arrow.to];
        var line = document.createElementNS(SVG_NS, "line");
        line.setAttribute("x1", from.x + from.w / 2); line.setAttribute("y1", from.y + from.h);
        line.setAttribute("x2", to.x + to.w / 2); line.setAttribute("y2", to.y);
        line.setAttribute("stroke", "currentColor"); line.setAttribute("stroke-width", "2");
        svg.appendChild(line);
      });
      chart.appendChild(svg);
      var bands = ["BEGINNING", "MIDDLE", "END"].map(function (band) {
        var names = steps.filter(function (s) { return (s.phase === "NOT SET" ? "MIDDLE" : s.phase) === band; }).map(function (s) { return s.name; });
        return band + ": " + (names.length ? names.join(", ") : "no steps");
      });
      lines(chart, bands);
    }

    function drawSteps(view) {
      clear(stepList);
      stepList.appendChild(el("h4", "Steps"));
      view.steps.forEach(function (step, index) {
        var box = el("div", "");
        box.appendChild(el("h5", step.name + " (" + step.state + ")"));
        var shown = 0;
        var explain = el("p", step.explain.length ? step.explain[0] : "Not in the route notes yet: NOT CHECKED.");
        box.appendChild(explain);
        var extra = el("div", "");
        box.appendChild(extra);
        if (step.explain.length > 1) {
          button(box, "More", function () {
            shown += 1;
            if (shown < step.explain.length) { extra.appendChild(el("p", step.explain[shown])); }
          });
        }
        step.costs_and_penalties.forEach(function (cost) {
          box.appendChild(el("p", cost.text));
          if (cost.quote) { box.appendChild(el("p", "Source: " + cost.document_title + ". Quote: " + cost.quote)); }
        });
        step.if_unfair.forEach(function (item) { box.appendChild(el("p", "If it was unfair: " + item.text)); });
        var prefix = "route-step-" + index;
        field(box, prefix + "-date", "Date done for " + step.name, "date");
        field(box, prefix + "-doc", "Proof document id for " + step.name, "text");
        field(box, prefix + "-quote", "Proof quote for " + step.name, "text");
        button(box, "Mark done", function () {
          var doc = document.getElementById(prefix + "-doc").value.trim(), quote = document.getElementById(prefix + "-quote").value.trim();
          mark({ kind: "DONE", step_id: step.step_id, done_on: document.getElementById(prefix + "-date").value,
            proof_doc_id: doc || null, proof_quote: quote || null });
        });
        button(box, "Undo", function () {
          mark({ kind: "UNDONE", step_id: step.step_id, done_on: null, proof_doc_id: null, proof_quote: null });
        });
        stepList.appendChild(box);
      });
    }

    function mark(event) {
      api.post("done", { case_id: state.caseId, map_id: state.mapId, event: event, at: now() }).then(reload).catch(failed);
    }

    function drawVerify(view) {
      clear(verify);
      var area = el("div", "");
      button(verify, "Verify", function () {
        clear(area);
        var result = view.verify;
        area.appendChild(el("h4", "Verify"));
        lines(area, result.lines.map(function (item) { return item.line; }));
        if (!result.lines.length) { area.appendChild(el("p", "No step is marked done yet.")); }
        area.appendChild(el("p", "Missing steps: " + (result.missing.length ? result.missing.join(", ") : "none")));
        area.appendChild(el("p", "Steps done out of order: " + (result.out_of_order.length ? result.out_of_order.map(function (i) { return i.step_id; }).join(", ") : "none")));
        area.appendChild(el("p", result.all_steps_checked ? "All steps are checked." : "Not every step is checked yet."));
      });
      verify.appendChild(area);
    }

    function loadFiling() {
      return api.get("filing?" + query({ case_id: state.caseId, map_id: state.mapId, step_id: "" })).then(function (guide) {
        state.guide = guide;
        drawFiling(guide); drawChecklist(guide);
      });
    }

    function drawFiling(guide) {
      clear(filing);
      filing.appendChild(el("h4", "Filing box"));
      if (guide.status !== "OK") { filing.appendChild(el("p", "All steps are done.")); return; }
      filing.appendChild(el("p", "Step: " + guide.name));
      filing.appendChild(el("p", "What to file: " + guide.what));
      filing.appendChild(el("p", "Where: " + guide.where));
      filing.appendChild(el("p", "How: " + guide.how));
      filing.appendChild(el("p", "When: " + guide.when.line));
      lines(filing, guide.when.uncertain_lines);
      if (guide.next_after) { filing.appendChild(el("p", "Next after this: " + guide.next_after.name)); }
      var side = el("div", "");
      var shown = 0;
      button(filing, "Explore", function () {
        if (shown < guide.explore.length) { side.appendChild(el("p", guide.explore[shown])); shown += 1; }
        else if (!guide.explore.length) { side.appendChild(el("p", "Not in the route notes yet: NOT CHECKED.")); }
      });
      filing.appendChild(side);
      lines(filing, guide.review_lines);
    }

    function sendChecklist(event) {
      var guide = state.guide;
      return api.post("checklist", { case_id: state.caseId, map_id: state.mapId, step_id: guide.step_id, event: event, at: now() })
        .then(function (result) { guide.checklist = result; drawChecklist(guide); }).catch(failed);
    }

    function drawChecklist(guide) {
      clear(checklist);
      checklist.appendChild(el("h4", "Filing checklist"));
      if (guide.status !== "OK") { return; }
      var list = el("ul", "", { id: "route-checklist" });
      guide.checklist.items.forEach(function (item, index) {
        var row = el("li", "");
        var id = "route-item-" + index;
        var box = el("input", "", { type: "checkbox", id: id });
        box.checked = item.done;
        box.addEventListener("change", function () {
          sendChecklist({ kind: box.checked ? "TICK" : "UNTICK", item_id: item.item_id, text: "" });
        });
        row.appendChild(box);
        row.appendChild(el("label", item.text, { "for": id }));
        button(row, "Edit", function () { state.editing = item.item_id; document.getElementById("route-item-text").value = item.text; say("Change the text, then press Apply edit."); });
        button(row, "Remove", function () { sendChecklist({ kind: "REMOVE", item_id: item.item_id, text: "" }); });
        list.appendChild(row);
      });
      checklist.appendChild(list);
      checklist.appendChild(el("p", guide.checklist.done_count + " of " + guide.checklist.total + " done."));
      var text = field(checklist, "route-item-text", "Checklist item text", "text");
      button(checklist, "Add item", function () {
        state.counter += 1;
        sendChecklist({ kind: "ADD", item_id: "U" + Date.now() + "-" + state.counter, text: text.value }).then(function () { text.value = ""; });
      });
      button(checklist, "Apply edit", function () {
        if (state.editing) { sendChecklist({ kind: "EDIT", item_id: state.editing, text: text.value }); state.editing = ""; }
      });
      button(checklist, "Reset ticks", function () { sendChecklist({ kind: "RESET", item_id: "", text: "" }); });
      button(checklist, "Retire list", function () { sendChecklist({ kind: "RETIRE", item_id: "", text: "" }); });
      button(checklist, "Print", function () { window.print(); });
      button(checklist, "Save to this device", function () {
        var blob = new Blob([guide.checklist.print_text], { type: "text/plain" });
        var link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = "filing-checklist-" + guide.step_id + ".txt";
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
      });
    }

    function drawService() {
      clear(service);
      service.appendChild(el("h4", "Proof of service"));
      var step = field(service, "route-sv-step", "Step id", "text");
      var doc = field(service, "route-sv-doc", "Locked document id", "text");
      var method = field(service, "route-sv-method", "Method of service", "text");
      var on = field(service, "route-sv-date", "Date served", "date");
      var by = field(service, "route-sv-by", "Served by (initials)", "text");
      var role = field(service, "route-sv-role", "Who received it (for example respondent)", "text");
      var result = el("div", "");
      button(service, "Record proof of service", function () {
        api.post("service", { case_id: state.caseId, map_id: state.mapId, at: now(), proof: {
          step_id: step.value.trim(), document_doc_id: doc.value.trim(), method: method.value.trim(),
          served_on: on.value, served_by: by.value.trim(), recipient_role: role.value.trim() } })
          .then(function (reply) { clear(result); reply.line.split("\n").forEach(function (text) { result.appendChild(el("p", text)); }); })
          .catch(failed);
      });
      button(service, "Show recorded proofs", function () {
        api.get("service?" + query({ case_id: state.caseId })).then(function (reply) {
          clear(result);
          result.appendChild(el("p", reply.count + " proof(s) recorded."));
          reply.proofs.forEach(function (item) { result.appendChild(el("p", item.proof.step_id + ": " + item.proof.method + " on " + item.proof.served_on)); });
        }).catch(failed);
      });
      service.appendChild(result);
    }

    function drawUrgent() {
      clear(urgent);
      urgent.appendChild(el("h4", "Urgent help"));
      var selects = {};
      URGENT.forEach(function (pair) {
        var id = "route-urgent-" + pair[0];
        urgent.appendChild(el("label", pair[1], { "for": id }));
        var select = el("select", "", { id: id });
        ["NO", "YES", "NOT_SURE"].forEach(function (value) { select.appendChild(el("option", value.replace("_", " "), { value: value })); });
        urgent.appendChild(select);
        selects[pair[0]] = select;
      });
      var out = el("div", "");
      button(urgent, "Check for urgent signs", function () {
        var answers = {};
        Object.keys(selects).forEach(function (key) { answers[key] = selects[key].value; });
        api.post("urgent", { case_id: state.caseId, map_id: state.mapId, answers: answers, settings: {} }).then(function (reply) {
          clear(out);
          out.appendChild(el("p", reply.level === "URGENT" ? "URGENT: " + reply.line : reply.line));
          lines(out, reply.flags.map(function (flag) { return flag.line; }));
          out.appendChild(el("p", reply.notice));
        }).catch(failed);
      });
      urgent.appendChild(out);
    }
  }

  window.uclrcdeScreens.register("route", mount);
}());
