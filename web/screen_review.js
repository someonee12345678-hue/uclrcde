"use strict";
(function () {
  function make(tag, text, attrs) {
    const node = document.createElement(tag);
    if (text) { node.textContent = text; }
    Object.keys(attrs || {}).forEach(function (name) { node.setAttribute(name, attrs[name]); });
    return node;
  }

  function field(parent, id, labelText, tag, attrs) {
    parent.appendChild(make("label", labelText, { for: id }));
    const input = make(tag || "input", "", Object.assign({ id: id }, attrs || {}));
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

  function rows(text) {
    return text.split("\n").map(function (line) { return line.trim(); }).filter(function (line) { return line.length > 0; });
  }

  function mount(section, api) {
    const status = make("p", "", { role: "status" });
    const caseBox = make("div");
    const lawyerBox = make("div");
    const lawyerOut = make("pre", "", { id: "rv-lawyer-out" });
    const issueBox = make("div");
    const issueOut = make("div");
    const bookBox = make("div");
    const bookOut = make("div");
    const binderBox = make("div");
    const binderOut = make("div");
    const linker = make("details", "", { id: "rv-linker" });
    const linkerBody = make("div");
    let printable = "";
    let binderText = "";
    let binderName = "binder.txt";

    const caseInput = field(caseBox, "rv-case", "Matter id", "input", { type: "text", maxlength: "40" });

    function fail(error) { status.textContent = String(error.message || error); }
    function now() { return new Date().toISOString(); }
    function matter() { return caseInput.value.trim(); }

    // Lawyer review
    const dealing = field(lawyerBox, "rv-dealing", "What are you dealing with?", "input", { type: "text", maxlength: "200" });
    const docIds = field(lawyerBox, "rv-docs", "Documents in scope (matter document ids, one per line)", "textarea", { rows: "3" });
    const question = field(lawyerBox, "rv-question", "Your question for the lawyer", "textarea", { rows: "3", maxlength: "500" });
    const mapInput = field(lawyerBox, "rv-map", "Court route (map id, optional)", "input", { type: "text", maxlength: "64" });
    const level = field(lawyerBox, "rv-level", "Level", "select");
    ["BEGINNER", "NOVICE", "EXPERT"].forEach(function (name) { level.appendChild(make("option", name, { value: name })); });
    button(lawyerBox, "Build the page", function () {
      const questionnaire = { dealing_with: dealing.value, doc_ids: rows(docIds.value), question_for_lawyer: question.value, map_id: mapInput.value.trim() || null };
      api.post("lawyer", { case_id: matter(), questionnaire: questionnaire, level: level.value }).then(function (result) {
        printable = result.text;
        lawyerOut.textContent = result.text;
        status.textContent = result.warnings.join(" ");
      }).catch(fail);
    });
    button(lawyerBox, "Print", function () {
      if (!printable) { status.textContent = "Build the page first."; return; }
      window.print();
    });

    // Issue table
    const issueId = field(issueBox, "rv-issue", "Issue id", "input", { type: "text", maxlength: "40" });
    const issueTitle = field(issueBox, "rv-issue-title", "Issue title", "input", { type: "text", maxlength: "200" });
    const claimant = field(issueBox, "rv-claimant", "Claimant points, one per line (add  || DOC_ID: exact quote  to cite)", "textarea", { rows: "4" });
    const respondent = field(issueBox, "rv-respondent", "Respondent points, one per line (same way)", "textarea", { rows: "4" });

    function points(text) {
      return rows(text).map(function (line) {
        const parts = line.split("||");
        const refs = parts.slice(1).map(function (part) {
          const at = part.indexOf(":");
          return { doc_id: part.slice(0, at).trim(), quote: part.slice(at + 1).trim() };
        });
        return { text: parts[0].trim(), refs: refs };
      });
    }

    button(issueBox, "Check and keep the table", function () {
      const table = { issue_id: issueId.value.trim(), title: issueTitle.value, claimant_points: points(claimant.value), respondent_points: points(respondent.value) };
      api.post("issue", { case_id: matter(), table: table, at: now() }).then(function (result) {
        lines(issueOut, ["Version " + String(result.version) + " is kept. " + String(result.refs_checked) + " quotes were found word for word."].concat(
          result.rows.map(function (row) {
            return "Row " + String(row.row) + ": " + (row.claimant ? row.claimant.text : "-") + "  |  " + (row.respondent ? row.respondent.text : "-");
          })));
      }).catch(fail);
    });

    // Exhibit book
    const exhibitList = field(bookBox, "rv-exhibits", "Exhibits, one per line: DOC_ID | title | pages | point number", "textarea", { rows: "4" });
    const bundleLimit = field(bookBox, "rv-bundle", "Most pages in a bundle (1 to 500, blank for 20)", "input", { type: "number", min: "1", max: "500" });
    button(bookBox, "Build the exhibit book", function () {
      const exhibits = rows(exhibitList.value).map(function (line) {
        const parts = line.split("|").map(function (part) { return part.trim(); });
        return { exhibit_id: parts[0], title: parts[1], pages: Number(parts[2]), linked_point: Number(parts[3]) };
      });
      const settings = bundleLimit.value ? { max_pages_per_bundle: Number(bundleLimit.value) } : {};
      api.post("exhibits", { case_id: matter(), issue_id: issueId.value.trim(), exhibits: exhibits, settings: settings, at: now() }).then(function (result) {
        const out = result.exhibits.map(function (item) { return "Exhibit " + item.stamp + ", pages " + item.page_range + ": " + item.title; });
        const packed = result.bundles.map(function (item) { return "Bundle " + String(item.bundle) + ": " + item.stamps.join(", ") + " (" + String(item.pages) + " pages)"; });
        lines(bookOut, out.concat(packed, result.warnings));
      }).catch(fail);
    });

    // Binder
    const redact = field(binderBox, "rv-redact", "Hide email addresses, phone numbers and postal codes", "input", { type: "checkbox" });
    button(binderBox, "Build the binder", function () {
      api.post("binder", { case_id: matter(), issue_id: issueId.value.trim(), settings: { redact: redact.checked }, at: now() }).then(function (result) {
        binderName = result.file_name;
        binderText = result.parts.map(function (part) { return "== " + part.part + " ==\n" + part.text; }).join("\n\n") + "\n\nFingerprint: " + result.binder_sha256 + "\n" + result.notice + "\n";
        lines(binderOut, ["The binder is built. Fingerprint " + result.binder_sha256.slice(0, 12) + "."]);
      }).catch(fail);
    });
    button(binderBox, "Save a copy", function () {
      if (!binderText) { status.textContent = "Build the binder first."; return; }
      download(binderName, binderText);
      status.textContent = "Saved a copy as " + binderName + ".";
    });

    // Cross-document linker, closed by default
    linker.appendChild(make("summary", "Cross-document linker"));
    const docSelect = field(linkerBody, "rv-link-doc", "Document", "select");
    const importance = field(linkerBody, "rv-link-importance", "Importance", "select");
    ["HIGH", "NORMAL", "LOW"].forEach(function (name) { importance.appendChild(make("option", name, { value: name })); });
    const finished = field(linkerBody, "rv-link-finished", "This document's part of the case is finished", "input", { type: "checkbox" });
    const refersTo = field(linkerBody, "rv-link-refers", "It refers to (document ids, one per line)", "textarea", { rows: "2" });
    const passageDoc = field(linkerBody, "rv-link-pdoc", "Relevant passage: document id (optional)", "input", { type: "text", maxlength: "64" });
    const passageQuote = field(linkerBody, "rv-link-pquote", "Relevant passage: the exact words (up to 600 characters)", "textarea", { rows: "2", maxlength: "600" });
    const scopeLine = make("p", "", { id: "rv-scope-line" });

    function loadDocuments() {
      api.get("documents?case_id=" + encodeURIComponent(matter())).then(function (result) {
        docSelect.replaceChildren();
        result.documents.forEach(function (item) { docSelect.appendChild(make("option", item.title + " (" + item.doc_id + ")", { value: item.doc_id })); });
      }).catch(fail);
    }

    function showScope() {
      api.post("scope", { case_id: matter(), focus_doc_ids: [docSelect.value], settings: {} }).then(function (result) {
        scopeLine.textContent = result.line;
      }).catch(fail);
    }

    button(linkerBody, "Load documents", loadDocuments);
    button(linkerBody, "Keep this mark", function () {
      const passage = passageDoc.value.trim() ? { doc_id: passageDoc.value.trim(), quote: passageQuote.value } : null;
      const mark = { importance: importance.value, finished: finished.checked, refers_to: rows(refersTo.value), passage: passage };
      api.post("importance", { case_id: matter(), doc_id: docSelect.value, mark: mark, at: now() }).then(function () {
        status.textContent = "Mark kept. You can change it any time.";
        showScope();
      }).catch(fail);
    });
    linkerBody.appendChild(scopeLine);
    linker.appendChild(linkerBody);

    window.addEventListener("beforeprint", function () {
      [caseBox, lawyerBox, issueBox, issueOut, bookBox, bookOut, binderBox, binderOut, linker].forEach(function (node) { node.style.display = "none"; });
    });
    window.addEventListener("afterprint", function () {
      [caseBox, lawyerBox, issueBox, issueOut, bookBox, bookOut, binderBox, binderOut, linker].forEach(function (node) { node.style.display = ""; });
    });

    section.appendChild(make("h3", "Lawyer review, issues, exhibits and binder"));
    [status, caseBox, make("h4", "Lawyer review"), lawyerBox, lawyerOut, make("h4", "Issue table"), issueBox, issueOut,
      make("h4", "Exhibit book"), bookBox, bookOut, make("h4", "Case binder"), binderBox, binderOut, linker].forEach(function (node) { section.appendChild(node); });
  }

  window.uclrcdeScreens.register("review", mount);
})();
