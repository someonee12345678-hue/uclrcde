"use strict";
(function () {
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

  function download(name, text) {
    const blob = new Blob([text], { type: "text/plain" });
    const link = make("a", "", { download: name });
    const address = URL.createObjectURL(blob);
    link.href = address;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(address);
  }

  function mount(section, api) {
    const status = make("p", "", { role: "status" });
    const ids = make("div");
    const questionBox = make("div", "", { id: "gd-question-box" });
    const questionList = make("div", "", { id: "gd-questions" });
    const questionActions = make("div");
    const researchBox = make("div", "", { id: "gd-research-box" });
    const researchList = make("div", "", { id: "gd-research" });
    const guideBox = make("div", "", { id: "gd-guide" });
    const checkBox = make("div", "", { id: "gd-check" });
    const checkActions = make("div");
    const own = [];
    let printText = "";
    let lastQuestions = { questions: [], found_nothing: false };
    const caseInput = field(ids, "gd-case", "Matter id", "input", { type: "text", maxlength: "40" });
    const mapInput = field(ids, "gd-map", "Court route (map id, optional)", "input", { type: "text", maxlength: "64" });
    const paragraph = field(questionBox, "gd-paragraph", "Paste a paragraph from a court paper", "textarea", { rows: "6", maxlength: "6000" });
    const scope = field(questionBox, "gd-scope", "What is it about?", "select");
    [["WHOLE_PROCEEDING", "Whole proceeding"], ["CURRENT_NOTICE", "Current notice"], ["OTHER", "Other"]].forEach(function (pair) {
      scope.appendChild(make("option", pair[1], { value: pair[0] }));
    });
    const note = field(questionBox, "gd-scope-note", "If other, say what (up to 60 characters)", "input", { type: "text", maxlength: "60" });

    function fail(error) { status.textContent = String(error.message || error); }
    function now() { return new Date().toISOString(); }
    function mapId() { return mapInput.value.trim(); }
    function pasted() {
      return { paragraph: paragraph.value, scope: scope.value, scope_note: scope.value === "OTHER" ? note.value : null };
    }

    function drawQuestions(result) {
      lastQuestions = result;
      questionList.replaceChildren();
      result.questions.forEach(function (item) {
        const row = make("div");
        const box = make("input", "", { type: "checkbox", id: "gd-q-" + item.id, class: "gd-pick" });
        row.appendChild(box);
        row.appendChild(make("label", item.text, { for: "gd-q-" + item.id }));
        questionList.appendChild(row);
      });
      own.forEach(function (text, index) {
        const row = make("div");
        const box = make("input", "", { type: "checkbox", id: "gd-own-" + String(index), class: "gd-pick" });
        row.appendChild(box);
        row.appendChild(make("label", text, { for: "gd-own-" + String(index) }));
        questionList.appendChild(row);
      });
      status.textContent = result.found_nothing ? "Nothing in the paragraph matched, so these are general questions." : "";
    }

    function generate() {
      api.post("questions", pasted()).then(drawQuestions).catch(fail);
    }

    button(questionBox, "Generate", generate);
    button(questionActions, "Select all", function () {
      const boxes = questionList.querySelectorAll("input.gd-pick");
      boxes.forEach(function (box) { box.checked = true; });
      status.textContent = boxes.length ? "All " + boxes.length + " are picked." : "There are no questions yet. Press Generate, or add your own.";
    });
    const ownInput = field(questionActions, "gd-own", "Add your own question", "input", { type: "text", maxlength: "300" });
    button(questionActions, "Add", function () {
      const text = ownInput.value.trim();
      if (!text) { status.textContent = "Type your question first."; return; }
      own.push(text);
      ownInput.value = "";
      drawQuestions(lastQuestions);
    });

    function showAnswer(row, result) {
      row.querySelectorAll(".gd-answer").forEach(function (node) { node.remove(); });
      const answer = make("div", "", { class: "gd-answer" });
      answer.appendChild(make("p", "Label: " + result.label));
      result.reasons.forEach(function (reason) { answer.appendChild(make("p", reason)); });
      answer.appendChild(make("p", result.notice));
      row.appendChild(answer);
    }

    function drawResearch(result) {
      researchList.replaceChildren();
      result.questions.forEach(function (item) {
        const row = make("div", "", { class: "gd-research-row" });
        row.appendChild(make("p", item.text));
        button(row, "Search", function () {
          api.post("run_research", { case_id: caseInput.value.trim(), request: item.request, settings: {} }).then(function (answer) {
            showAnswer(row, answer);
          }).catch(fail);
        });
        researchList.appendChild(row);
      });
      if (result.found_nothing) { status.textContent = "No research terms were found in the paragraph."; }
    }

    button(researchBox, "Make research questions", function () {
      api.post("research", pasted()).then(drawResearch).catch(fail);
    });

    function drawGuide(result) {
      guideBox.replaceChildren();
      result.sections.forEach(function (item) {
        guideBox.appendChild(make("h4", item.heading));
        item.lines.forEach(function (text) { guideBox.appendChild(make("p", text)); });
      });
      guideBox.appendChild(make("p", result.notice));
    }

    function loadGuide() {
      api.get("guide?case_id=" + encodeURIComponent(caseInput.value.trim()) + "&map_id=" + encodeURIComponent(mapId())).then(drawGuide).catch(fail);
    }

    function tick(item, box) {
      const event = { kind: box.checked ? "TICK" : "UNTICK", item_id: item.item_id, text: "" };
      api.post("checklist", { case_id: caseInput.value.trim(), map_id: mapId() || null, event: event, at: now() }).then(drawCheck).catch(fail);
    }

    function drawCheck(result) {
      checkBox.replaceChildren();
      printText = result.print_text;
      result.items.forEach(function (item) {
        const row = make("div");
        const box = make("input", "", { type: "checkbox", id: "gd-e-" + item.item_id });
        box.checked = item.done;
        box.addEventListener("change", function () { tick(item, box); });
        row.appendChild(box);
        row.appendChild(make("label", item.text, { for: "gd-e-" + item.item_id }));
        if (item.code_check !== null) { row.appendChild(make("p", "Code check: " + item.code_check + ". " + item.evidence, { class: "gd-code" })); }
        checkBox.appendChild(row);
      });
      checkBox.appendChild(make("p", String(result.done_count) + " of " + String(result.total) + " ticked. Code says YES to " + String(result.code_checks_yes) + "."));
      checkBox.appendChild(make("p", result.notice));
    }

    function loadCheck() {
      api.get("check?case_id=" + encodeURIComponent(caseInput.value.trim()) + "&map_id=" + encodeURIComponent(mapId())).then(drawCheck).catch(fail);
    }

    button(guideBox, "Show the help guide", loadGuide);
    button(checkActions, "Show the list", loadCheck);
    button(checkActions, "Print", function () {
      if (!printText) { status.textContent = "Show the list first."; return; }
      window.print();
    });
    button(checkActions, "Save a copy", function () {
      if (!printText) { status.textContent = "Show the list first."; return; }
      download("did-we-check-everything.txt", printText);
      status.textContent = "Saved a copy as did-we-check-everything.txt.";
    });

    window.addEventListener("beforeprint", function () {
      [ids, questionBox, questionList, questionActions, researchBox, researchList, guideBox, checkActions].forEach(function (node) { node.style.display = "none"; });
    });
    window.addEventListener("afterprint", function () {
      [ids, questionBox, questionList, questionActions, researchBox, researchList, guideBox, checkActions].forEach(function (node) { node.style.display = ""; });
    });

    section.appendChild(make("h3", "Question generators and help guide"));
    [status, ids, questionBox, questionList, questionActions, researchBox, researchList, make("h4", "Help guide"), guideBox,
      make("h4", "Did we check everything?"), checkActions, checkBox].forEach(function (node) { section.appendChild(node); });
  }

  window.uclrcdeScreens.register("guide", mount);
})();
