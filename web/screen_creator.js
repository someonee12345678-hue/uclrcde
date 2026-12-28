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

  function download(name, text, type) {
    const blob = new Blob([text], { type: type });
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
    const caseInput = field(ids, "dc-case", "Matter id", "input", { type: "text", maxlength: "40" });
    const setBox = make("div");
    const answerBox = make("div");
    const draftOut = make("div");
    const previewWrap = make("details", "", { id: "dc-preview-wrap" });
    previewWrap.appendChild(make("summary", "Preview"));
    const previewBody = make("div", "", { id: "dc-preview" });
    previewWrap.appendChild(previewBody);
    const actions = make("div");
    const reminderBox = make("div");
    const aiBox = make("div");
    const aiOut = make("div");
    let questionSet = null;
    let picked = null;
    let draftId = null;
    let aiOn = false;
    const ownQuestions = [];
    const checks = {};
    const inputs = {};

    function fail(error) { status.textContent = String(error.message || error); }
    function now() { return new Date().toISOString(); }

    function drawSet() {
      setBox.replaceChildren();
      setBox.appendChild(make("h4", questionSet.title));
      questionSet.sections.forEach(function (part) {
        setBox.appendChild(make("h5", part.heading));
        setBox.appendChild(make("p", part.meaning));
        part.questions.forEach(function (question) {
          const id = "dc-pick-" + question.question_id;
          const box = make("input", "", { id: id, type: "checkbox" });
          box.checked = true;
          checks[question.question_id] = box;
          setBox.appendChild(box);
          setBox.appendChild(make("label", question.question_id + ": " + question.text, { for: id }));
        });
      });
      const ownList = make("div");
      const ownInput = field(setBox, "dc-own", "Add your own question", "input", { type: "text", maxlength: "300" });
      button(setBox, "Add question", function () {
        const text = ownInput.value.trim();
        if (text && ownQuestions.length < 10) {
          ownQuestions.push(text);
          ownInput.value = "";
          lines(ownList, ownQuestions.map(function (item, index) { return "Your question " + (index + 1) + ": " + item; }));
        }
      });
      setBox.appendChild(ownList);
      button(setBox, "Use these questions", function () {
        const chosen = Object.keys(checks).filter(function (id) { return checks[id].checked; });
        api.post("pick", { question_set: questionSet, picked_ids: chosen, own_questions: ownQuestions.slice() })
          .then(function (result) { picked = result; drawAnswers(); status.textContent = result.review_line; }).catch(fail);
      });
    }

    function drawAnswers() {
      answerBox.replaceChildren();
      Object.keys(inputs).forEach(function (key) { delete inputs[key]; });
      picked.sections.forEach(function (part) {
        answerBox.appendChild(make("h5", part.heading));
        answerBox.appendChild(make("p", part.meaning));
        part.questions.forEach(function (question) {
          const id = "dc-answer-" + question.question_id;
          const label = question.text + (question.required ? " (required)" : " (optional)");
          let input;
          if (question.answer === "DATE") {
            input = field(answerBox, id, label, "input", { type: "date" });
          } else if (question.answer === "YES_NO") {
            input = field(answerBox, id, label, "select");
            ["", "YES", "NO"].forEach(function (value) { input.appendChild(make("option", value || "No answer", { value: value })); });
          } else {
            input = field(answerBox, id, label, "textarea", { rows: question.answer === "LIST" ? "5" : "3", maxlength: "4000" });
          }
          inputs[question.question_id] = input;
        });
      });
      button(answerBox, "Save answers", saveAnswers);
      answerBox.appendChild(draftOut);
    }

    function saveAnswers() {
      const answers = {};
      Object.keys(inputs).forEach(function (id) {
        const value = inputs[id].value.trim();
        if (value) { answers[id] = value; }
      });
      api.post("draft", { case_id: caseInput.value.trim(), picked: picked, answers: answers, at: now() }).then(function (result) {
        draftId = result.draft_id;
        const summary = ["Version " + result.version + " is kept. " + (result.complete ? "Every required question is answered." : "Still missing: " + result.missing.join(", ") + ".")];
        draftOut.replaceChildren();
        lines(draftOut, summary.concat(result.warnings));
        drawPreview();
      }).catch(fail);
    }

    function drawPreview() {
      if (draftId === null) { return Promise.resolve(); }
      return api.get("preview?draft_id=" + encodeURIComponent(String(draftId))).then(function (preview) {
        previewBody.replaceChildren();
        previewBody.style.fontSize = preview.print.font_pt + "pt";
        previewBody.style.lineHeight = String(preview.print.line_spacing);
        previewBody.style.fontFamily = "serif";
        preview.blocks.forEach(function (block) {
          if (block.type === "heading") {
            previewBody.appendChild(make("p", block.text, { class: "dc-heading" }));
          } else if (block.type === "title") {
            previewBody.appendChild(make("h4", block.text));
          } else if (block.type === "section") {
            previewBody.appendChild(make("h5", block.text));
          } else if (block.type === "paragraph") {
            previewBody.appendChild(make("p", block.number + ". " + block.text));
          } else {
            previewBody.appendChild(make("p", block.text));
          }
        });
        const notes = preview.checks.quote_checks.map(function (check) { return "Quote check (" + check.doc_id + "): " + check.status; });
        if (preview.checks.incomplete.length) { notes.push("Still missing: " + preview.checks.incomplete.join(", ") + "."); }
        notes.push(preview.review_line);
        notes.forEach(function (text) { previewBody.appendChild(make("p", text, { class: "dc-note" })); });
      }).catch(fail);
    }

    previewWrap.addEventListener("toggle", function () { if (previewWrap.open) { drawPreview(); } });

    window.addEventListener("beforeprint", function () {
      [ids, setBox, answerBox, draftOut, actions, reminderBox, aiBox, aiOut].forEach(function (node) { node.style.display = "none"; });
      previewWrap.open = true;
    });
    window.addEventListener("afterprint", function () {
      [ids, setBox, answerBox, draftOut, actions, reminderBox, aiBox, aiOut].forEach(function (node) { node.style.display = ""; });
    });

    button(actions, "Print", function () { window.print(); });
    button(actions, "Save a copy", function () {
      if (draftId === null) { status.textContent = "Save your answers first."; return; }
      api.post("save", { draft_id: draftId, at: now() }).then(function (result) {
        download(result.file_name, result.text, "text/plain");
        status.textContent = "Saved a copy as " + result.file_name + ".";
        reminderBox.hidden = false;
      }).catch(fail);
    });

    reminderBox.hidden = true;
    reminderBox.appendChild(make("p", "Set a calendar reminder?"));
    const reminderDate = field(reminderBox, "dc-reminder-date", "Reminder date", "input", { type: "date" });
    const reminderTitle = field(reminderBox, "dc-reminder-title", "Reminder title", "input", { type: "text", maxlength: "200" });
    button(reminderBox, "Download .ics", function () {
      api.post("reminder", { title: reminderTitle.value.trim(), on_date: reminderDate.value, note: "You entered this date yourself.", made_at: now() })
        .then(function (result) { download(result.file_name, result.text, "text/calendar"); status.textContent = "Reminder file ready."; }).catch(fail);
    });

    const aiState = make("p", "AI rewording: off");
    const aiSwitch = field(aiBox, "dc-ai-switch", "Switch on AI rewording", "input", { type: "checkbox" });
    aiSwitch.addEventListener("change", function () {
      aiOn = aiSwitch.checked;
      aiState.textContent = "AI rewording: " + (aiOn ? "on" : "off");
      aiOut.replaceChildren();
    });
    aiBox.appendChild(aiState);
    button(aiBox, "Prepare packet", function () {
      if (draftId === null) { status.textContent = "Save your answers first."; return; }
      api.post("packet", { draft_id: draftId, settings: { ai_rewording: aiOn } }).then(function (result) {
        aiOut.replaceChildren();
        if (result.status !== "READY") { aiOut.appendChild(make("p", result.reason)); return; }
        const packet = field(aiOut, "dc-packet", "Copy this to your chat yourself", "textarea", { rows: "8", readonly: "readonly" });
        packet.value = result.packet_text;
        button(aiOut, "Copy", function () { packet.select(); navigator.clipboard.writeText(result.packet_text).catch(fail); });
        const reply = field(aiOut, "dc-reply", "Paste the reply here", "textarea", { rows: "8" });
        const suggestions = make("div");
        button(aiOut, "Check reply", function () {
          api.post("return", { draft_id: draftId, returned_text: reply.value }).then(function (checked) {
            suggestions.replaceChildren();
            checked.paragraphs.forEach(function (item) {
              suggestions.appendChild(make("p", item.number + ". " + (item.suggested || "(none)") + " | Reason: " + (item.reason || "none") + " | Flags: " + (item.flags.join(", ") || "none")));
              if (checked.ready_to_accept.indexOf(item.number) >= 0) {
                button(suggestions, "Accept " + item.number, function () {
                  api.post("accept", { draft_id: draftId, accepted: [item.number], at: now() }).then(function (done) {
                    draftId = done.draft_id;
                    status.textContent = "Version " + done.version + " keeps your accepted wording.";
                    drawPreview();
                  }).catch(fail);
                });
              }
            });
          }).catch(fail);
        });
        aiOut.appendChild(suggestions);
      }).catch(fail);
    });

    api.get("sets").then(function (result) { questionSet = result.sets[0]; drawSet(); }).catch(fail);
    [status, ids, setBox, answerBox, previewWrap, actions, reminderBox, aiBox, aiOut].forEach(function (node) { section.appendChild(node); });
  }

  window.uclrcdeScreens.register("creator", mount);
})();
