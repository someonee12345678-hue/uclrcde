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
    const picker = make("div");
    const caseBox = make("div");
    const fieldBox = make("div");
    const fillOut = make("div");
    const previewWrap = make("details", "", { id: "fm-preview-wrap" });
    previewWrap.appendChild(make("summary", "Preview"));
    const previewBody = make("div", "", { id: "fm-preview" });
    previewWrap.appendChild(previewBody);
    const actions = make("div");
    const licenceBox = make("div", "", { id: "fm-licence" });
    let templates = [];
    let current = null;
    let filledId = null;
    const inputs = {};
    const caseInput = field(caseBox, "fm-case", "Matter id", "input", { type: "text", maxlength: "40" });
    const formSelect = field(picker, "fm-form", "Form", "select");

    function fail(error) { status.textContent = String(error.message || error); }
    function now() { return new Date().toISOString(); }

    function drawFields() {
      fieldBox.replaceChildren();
      Object.keys(inputs).forEach(function (key) { delete inputs[key]; });
      if (!current) { return; }
      fieldBox.appendChild(make("h4", current.title));
      lines(licenceBox, current.licence_lines.concat([current.review_line]));
      current.template.parts.forEach(function (part) {
        if (part.kind === "PRESCRIBED") {
          fieldBox.appendChild(make("p", part.text, { class: "fm-prescribed" }));
          return;
        }
        const id = "fm-field-" + part.field_id;
        const label = part.label + (part.required ? " (required)" : " (optional)") + (part.answer === "LIST" ? ", one per line" : "");
        let input;
        if (part.answer === "DATE") {
          input = field(fieldBox, id, label, "input", { type: "date" });
        } else {
          input = field(fieldBox, id, label, "textarea", { rows: part.answer === "LIST" ? "5" : "3", maxlength: "4000" });
        }
        inputs[part.field_id] = input;
      });
      button(fieldBox, "Save answers", fillIn);
    }

    function drawChoices() {
      formSelect.replaceChildren();
      templates.forEach(function (item, index) {
        formSelect.appendChild(make("option", item.title + " (" + item.form_id + ")", { value: String(index) }));
      });
      current = templates.length ? templates[0] : null;
      if (!templates.length) { status.textContent = "No form templates are recorded yet."; }
      drawFields();
    }

    formSelect.addEventListener("change", function () {
      current = templates[Number(formSelect.value)] || null;
      filledId = null;
      drawFields();
    });

    function fillIn() {
      const answers = {};
      Object.keys(inputs).forEach(function (id) {
        const value = inputs[id].value.trim();
        if (value) { answers[id] = value; }
      });
      api.post("fill", { form_id: current.form_id, case_id: caseInput.value.trim(), answers: answers, at: now() }).then(function (result) {
        filledId = result.filled_id;
        const summary = ["Version " + result.version + " is kept. " + (result.complete ? "Every required field is answered." : "Still missing: " + result.missing.join(", ") + ".")];
        lines(fillOut, summary.concat(result.warnings));
        drawPreview();
      }).catch(fail);
    }

    function drawPreview() {
      if (filledId === null) { return Promise.resolve(); }
      return api.get("print?filled_id=" + encodeURIComponent(String(filledId))).then(function (printed) {
        previewBody.replaceChildren();
        previewBody.style.fontFamily = "serif";
        previewBody.style.paddingTop = printed.print.first_page_blank_cm ? String(printed.print.first_page_blank_cm) + "cm" : "";
        printed.blocks.forEach(function (block) {
          previewBody.appendChild(make("p", block.text, { class: "fm-" + block.kind.toLowerCase() }));
        });
        const notes = printed.licence_lines.slice();
        if (printed.official_page_line) { notes.push(printed.official_page_line); }
        notes.push(printed.review_line);
        lines(licenceBox, notes);
      }).catch(fail);
    }

    previewWrap.addEventListener("toggle", function () { if (previewWrap.open) { drawPreview(); } });

    window.addEventListener("beforeprint", function () {
      [picker, caseBox, fieldBox, fillOut, actions].forEach(function (node) { node.style.display = "none"; });
      previewWrap.open = true;
    });
    window.addEventListener("afterprint", function () {
      [picker, caseBox, fieldBox, fillOut, actions].forEach(function (node) { node.style.display = ""; });
    });

    button(actions, "Print", function () {
      if (filledId === null) { status.textContent = "Save your answers first."; return; }
      drawPreview().then(function () { window.print(); });
    });
    button(actions, "Save a copy", function () {
      if (filledId === null) { status.textContent = "Save your answers first."; return; }
      api.post("save", { filled_id: filledId, at: now() }).then(function (result) {
        download(result.file_name, result.text);
        status.textContent = "Saved a copy as " + result.file_name + ".";
      }).catch(fail);
    });

    api.get("templates").then(function (result) { templates = result.templates; drawChoices(); }).catch(fail);
    [status, picker, caseBox, fieldBox, fillOut, previewWrap, actions, licenceBox].forEach(function (node) { section.appendChild(node); });
  }

  window.uclrcdeScreens.register("forms", mount);
})();
