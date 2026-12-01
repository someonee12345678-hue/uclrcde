"use strict";

const documents = {
  notice: {
    title: "Practice notice", id: "PRACTICE-NOTICE", date: "15 June 2099",
    text: "Keep a copy of the practice response by 18 June 2099.",
    sha256: "2c75ef1a414b9cf1be72f6b680c78921b53c4e49528e262add4442791b371ef3",
  },
  copy: {
    title: "Practice copy", id: "PRACTICE-COPY", date: "16 June 2099",
    text: "Keep a copy of the practice response by 19 June 2099.",
    sha256: "8b2c4b3c91bc4685935964087f5faa598ad2c980c6db68ea36b20022e35829ea",
  },
  form: {
    title: "Practice form sheet", id: "PRACTICE-FORM", date: "15 June 2099",
    text: "Write Practice at the top of the made-up form.",
    sha256: "e7e6f21174e9c2b9cde96ddd0f96a7bc0e634d7c575e9243a675aa2bcf951dba",
  },
};

const badgeInfo = {
  unchecked: ["NOT CHECKED", "amber", "This example has not been checked against an official source."],
  missing: ["NOT FOUND", "amber", "No match was found in the copies on this phone. A fresh search needs internet."],
  wrong: ["MISATTRIBUTED", "rose", "These words are in the practice copy, but were placed under the practice notice's name."],
  stale: ["STALE", "amber", "The saved copy is old. A fresh copy needs internet."],
  coverage: ["2 of 4 sources checked", "blue", "Two saved practice copies were checked. Two are still unchecked."],
  supported: ["SUPPORTED", "green", "The words appear in the locked practice notice."],
  unsupported: ["UNSUPPORTED", "rose", "No locked copy supports this note. It stays in history."],
  superseded: ["SUPERSEDED", "blue", "A later correction took this note's place. The old note stays in history."],
};

const messageKinds = {fact: "New fact", correction: "Correction", question: "Question", more: "More coming"};
const initialMessages = [
  {id: "sample-fact", kind: "fact", text: "I put the practice notice in my folder.", happened: "2099-06-14", recorded: "2099-06-15"},
  {id: "sample-correction", kind: "correction", text: "The copy and the notice show different dates.", happened: "2099-06-16", recorded: "2099-06-16"},
  {id: "sample-question", kind: "question", text: "Where is the practice date written?"},
  {id: "sample-more", kind: "more", text: "More coming. I'll send the practice copy."},
];

let state = {
  messages: initialMessages,
  checks: {},
  formLabel: "",
  settings: {size: "18", language: "English", reading: "Plain language"},
};
const previousStates = [];
let announcement = "";
let nextMessageId = 0;
let removeMessage = null;
const screen = document.querySelector("#screen");
const dock = document.querySelector("#action-dock");
const tabs = [...document.querySelectorAll("[data-tab]")];

function node(tag, attributes = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value !== null && value !== undefined && value !== false) {
      element.setAttribute(name, value === true ? "" : value);
    }
  }
  element.append(...children.flat().filter(child => child !== null && child !== undefined));
  return element;
}

function text(value, className) {
  return node("p", {class: className}, value);
}

function link(route, label, className, attributes = {}) {
  return node("a", {href: `#${route}`, class: className, ...attributes}, label);
}

function button(label, action, className, attributes = {}) {
  const control = node("button", {type: "button", class: className, ...attributes}, label);
  control.addEventListener("click", action);
  return control;
}

function jump(route, label) {
  return link(route, [node("span", {}, label), node("span", {"aria-hidden": "true"}, "›")], "jump");
}

function actions(...children) {
  return node("div", {class: "actions"}, ...children);
}

function card(title, ...children) {
  return node("article", {class: "card"}, node("h2", {}, title), ...children);
}

function badge(tab, key) {
  const [label, tone] = badgeInfo[key];
  return link(`${tab}/why-${key}`, label, `badge badge-${tone}`, {"aria-label": `${label}. Why?`});
}

function whatThisMeans(term, definition) {
  return node("details", {}, node("summary", {}, `${term}: What this means`), text(definition));
}

function view(title, content, primary = []) {
  return {title, content, primary};
}

function save(mutate, message) {
  previousStates.push(structuredClone(state));
  mutate();
  announcement = message;
  render({keepScroll: true});
}

function undo() {
  state = previousStates.pop();
  announcement = "Change undone.";
  removeMessage = null;
  render({keepScroll: true});
}

function quote(document) {
  return node("blockquote", {}, `“${document.text}”`);
}

function sourceActions(tab, key) {
  return actions(link(`${tab}/source-${key}`, "Source quote"), link(`${tab}/check-${key}`, "Check it yourself"));
}

function deadlineCard(tab, full = false) {
  const document = documents.notice;
  return node("article", {class: "card feature"},
    text(full ? "Practice response due" : "What’s next"),
    node("h2", {class: "feature-date"}, "18 June 2099"),
    quote(document),
    text("Next step: save a copy."),
    actions(badge(tab, "unchecked"), full ? link(`${tab}/source-notice`, "Source quote")
      : link(`${tab}/deadline`, "Details", null, {"aria-label": "Deadline details"})),
  );
}

function today() {
  return view("Today", [
    deadlineCard("today"),
    jump("today/understood", "Here’s what I understood"),
    jump("today/summary", "Case summary"),
  ], [link("ask", "Ask a question", "primary"), link("today/add-fact", "Add a fact")]);
}

function ask() {
  const input = node("textarea", {id: "question", name: "question", rows: "2", required: true,
    maxlength: "400", placeholder: "Where is the practice date written?"});
  const hint = node("p", {id: "dictation-hint", class: "muted", role: "status"});
  const dictate = button("Dictate", () => {
    hint.textContent = "Use the microphone on your phone keyboard.";
    input.focus();
  }, null, {"aria-describedby": "dictation-hint"});
  const form = formFor(() => {
    if (!input.value.trim()) {
      hint.textContent = "Enter a question first.";
      input.focus();
      return;
    }
    saveMessage(input.value.trim(), "question", "", "Question saved. Here is the stored practice answer.");
    document.querySelector("#practice-answer").scrollIntoView({block: "start"});
  }, node("div", {class: "question-heading"}, node("label", {for: input.id}, "Your question"), dictate), input, hint);
  const answer = card("Practice answer", text("The notice gives the date as 18 June 2099."),
    badge("ask", "coverage"), sourceActions("ask", "notice"));
  answer.id = "practice-answer";
  return view("Ask", [
    form, answer,
    card("Other possible versions", text("The copy says 19 June 2099."), badge("ask", "wrong"),
      jump("ask/versions", "Compare the two copies"), sourceActions("ask", "copy")),
    card("Practice form quote", badge("ask", "stale"), badge("ask", "missing"), sourceActions("ask", "form")),
    card("Message types", ...state.messages.map(message => node("div", {class: "stack"},
      text(message.text), typeChoices(message)))),
  ], [submit("Ask a question"), link("ask/add-fact", "Add a fact")]);
}

function typeChoices(message) {
  return node("div", {class: "two-up", role: "group", "aria-label": "Choose a message type"},
    Object.entries(messageKinds).map(([kind, label]) => button(label, () => {
      if (message.kind !== kind) {
        save(() => { message.kind = kind; }, `Message marked ${label.toLowerCase()}.`);
      }
    }, message.kind === kind ? "selected" : null, {id: `${message.id}-${kind}`, "aria-pressed": String(message.kind === kind)})));
}

function field(label, control) {
  return node("div", {class: "field"}, node("label", {for: control.id}, label), control);
}

function formFor(onSubmit, ...children) {
  const form = node("form", {id: "screen-form", class: "fields"}, ...children);
  form.addEventListener("submit", event => {
    event.preventDefault();
    onSubmit();
  });
  return form;
}

function submit(label) {
  return node("button", {type: "submit", form: "screen-form", class: "primary"}, label);
}

function saveMessage(value, kind, happened, message) {
  const recorded = new Date().toISOString().slice(0, 10);
  const entry = {id: `entry-${++nextMessageId}`, text: value, kind, happened, recorded};
  save(() => { state.messages.push(entry); }, message);
}

function addFact() {
  const note = node("textarea", {id: "fact-note", required: true, maxlength: "400"});
  const date = node("input", {id: "fact-date", type: "date"});
  const feedback = node("p", {class: "error", role: "status"});
  return view("Add a fact", [formFor(() => {
    if (!note.value.trim()) {
      feedback.textContent = "Enter a made-up fact.";
      note.focus();
      return;
    }
    saveMessage(note.value.trim(), "fact", date.value, "Fact saved to your timeline.");
  }, field("What happened?", note), field("When? (optional)", date), feedback)],
  [submit("Save fact"), link("my-case/timeline", "Timeline")]);
}

function dateLabel(value) {
  if (!value) return "Not recorded";
  return new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "long", year: "numeric", timeZone: "UTC"})
    .format(new Date(`${value}T12:00:00Z`));
}

function caseFacts() {
  return state.messages.filter(message => message.kind === "fact" || message.kind === "correction");
}

function factsInOrder() {
  return caseFacts().sort((left, right) => (left.happened || "9999").localeCompare(right.happened || "9999"));
}

function myCase() {
  const newest = caseFacts().at(-1);
  return view("My case", [
    card("Practice parenting case", newest ? text(newest.text) : text("Your timeline is empty."),
      newest ? text(`Happened ${dateLabel(newest.happened)} · Recorded ${dateLabel(newest.recorded)}`, "muted") : null,
      jump("my-case/timeline", "Timeline")),
    jump("my-case/documents", "Documents"),
    jump("my-case/memory", "Memory"),
    jump("my-case/deadline", "Deadlines"),
  ], [link("my-case/add-fact", "Add a fact", "primary")]);
}

function timeline() {
  const entries = factsInOrder();
  return view("Timeline", entries.length ? entries.map(message => card(messageKinds[message.kind],
    text(message.text), text(`Happened: ${dateLabel(message.happened)}`), text(`Recorded: ${dateLabel(message.recorded)}`),
    removeMessage === message.id ? node("div", {class: "stack"}, text("Remove this fact?"),
      actions(button("Keep fact", () => { removeMessage = null; render({keepScroll: true}); }),
        button("Confirm removal", () => {
          removeMessage = null;
          save(() => { state.messages = state.messages.filter(entry => entry.id !== message.id); }, "Fact removed.");
        }))) : button("Remove fact", () => { removeMessage = message.id; render({keepScroll: true}); }),
  )) : [text("No facts recorded.")], [link("my-case/add-fact", "Add a fact", "primary")]);
}

function documentList() {
  return view("Documents", Object.entries(documents).map(([key, document]) => card(document.title,
    text(`Locked ${document.date}.`), jump(`my-case/source-${key}`, "Evidence details"))));
}

function memory() {
  return view("Memory", [
    card("Response date", quote(documents.notice), badge("my-case", "supported"), link("my-case/source-notice", "Source quote")),
    card("Spare copy", text("A note mentions a third copy."), badge("my-case", "unsupported")),
    card("Old date note", text("The practice case first used 19 June 2099."), badge("my-case", "superseded")),
  ]);
}

function caseSummary(tab) {
  return view("Case summary", [
    card("Court and file", text("Practice parenting case. File number not recorded."),
      whatThisMeans("File number", "A label the court uses to find your case.")),
    card("Parties", text("Applicant and respondent."),
      whatThisMeans("Applicant", "A person who asks the court to do something."),
      whatThisMeans("Respondent", "A person who replies to a request made to the court.")),
    card("Orders made", text("None recorded."), whatThisMeans("Order", "A written court decision or direction.")),
    deadlineCard(tab, true),
    card("Documents filed", text("No filing recorded."), whatThisMeans("Filing", "Giving a document to the court to keep.")),
    card("Facts in time order", ...factsInOrder().map(message => text(message.text))),
    card("Open questions", text("Which copy has the right date?")),
    card("Missing information", text("The court file number is missing.")),
  ]);
}

function compareVersions(tab) {
  return view("Other possible versions", [
    card(documents.notice.title, quote(documents.notice), badge(tab, "unchecked"), sourceActions(tab, "notice")),
    card(documents.copy.title, quote(documents.copy), badge(tab, "wrong"), sourceActions(tab, "copy")),
  ]);
}

function sourceDocument(tab, key, checkCopy) {
  const document = documents[key];
  return view(checkCopy ? "Check it yourself" : "Source quote", [
    card(document.title, quote(document), badge(tab, "unchecked"), text(`Copy ID ${document.id}`),
      text(`Locked ${document.date}.`), text(`SHA-256 ${document.sha256}`, "fingerprint"),
      whatThisMeans("Locked copy", "The saved words and their fingerprint can be checked again.")),
    checkCopy ? text("Compare these words with the saved copy. A fresh source check needs internet.") : null,
  ]);
}

const stepRoutes = [
  ["draft", "Draft checker"], ["filing", "Filing checklist"], ["hearing", "Hearing preparation"],
  ["court-ai", "Court AI rules"], ["records", "Free court records"],
];
const toolRoutes = [
  ["support", "Child support math"], ["days", "Court-day counter"],
  ["citation", "Citation checker"], ["settings", "Settings"],
];

function steps() {
  return view("Steps", [
    card("Choose your next step", text("Start from your type of family case."), jump("steps/topics", "Topic flows")),
    ...stepRoutes.map(([route, label]) => jump(`steps/${route}`, label)),
  ], [link("steps/form", "Start a form", "primary")]);
}

function tools() {
  return view("Tools", [
    card("Check what’s on your phone", text("Open a saved source offline. A fresh copy needs internet."),
      jump("tools/sources", "Sources and free keys")),
    ...toolRoutes.map(([route, label]) => jump(`tools/${route}`, label)),
  ], [link("tools/law", "Look up a law", "primary")]);
}

function select(id, choices, selected = choices[0]) {
  const control = node("select", {id}, choices.map(value => node("option", {value}, value)));
  control.value = selected;
  return control;
}

function topicFlows() {
  const topics = {
    "Parenting arrangements": ["Keep a practice note of the days and times in your example.", "Plans for time with a child and who makes decisions."],
    "Child support": ["Gather made-up payment dates for your example.", "Money paid to help cover a child’s needs."],
    "Spousal support": ["Write down the kinds of income in your practice case.", "Money one spouse may pay to the other after separation."],
    "Divorce": ["Find the made-up date of separation in your practice papers.", "The legal end of a marriage."],
    "Property and debt": ["List one piece of property and one debt for your example.", "Things owned and money owed."],
    "Protection orders": ["Find the date on the made-up order in your example.", "Court orders that help protect a person from harm."],
    "Guardianship": ["Find the role of each person in your practice case.", "Legal duties to care for a child and make decisions for them."],
    "Contact with a child": ["Find the dates in the made-up contact plan.", "Time a person who is not a guardian spends with a child."],
    "Changing an order": ["Put the old and new practice papers side by side.", "Asking the court to change a decision it made before."],
  };
  const choice = select("topic", Object.keys(topics));
  const result = node("div", {"aria-live": "polite"});
  const showTopic = () => {
    const [step, definition] = topics[choice.value];
    result.replaceChildren(card("Try this step", text(step), badge("steps", "unchecked"), whatThisMeans(choice.value, definition)));
  };
  choice.addEventListener("change", showTopic);
  showTopic();
  return view("Topic flows", [field("BC family case type", choice), result],
    [link("steps/form", "Start a form", "primary")]);
}

function formInterview() {
  const label = node("input", {id: "form-label", value: state.formLabel, required: true, maxlength: "100"});
  const feedback = node("p", {role: "status", class: "error"});
  return view("Form interview", [
    text("Give your made-up form a short label so you can find it later."),
    formFor(() => {
      if (!label.value.trim()) {
        feedback.textContent = "Enter a short practice label.";
        return;
      }
      save(() => { state.formLabel = label.value.trim(); }, "Form label saved.");
    }, field("Form label", label), feedback),
    whatThisMeans("Form interview", "A set of short questions to help fill in a form."),
  ], [submit("Save label")]);
}

function draftChecker() {
  const draft = node("textarea", {id: "draft-text", required: true, maxlength: "500"});
  const result = node("output", {"aria-live": "polite", for: draft.id});
  return view("Draft checker", [
    formFor(() => {
      const finding = /\bpractice\b/i.test(draft.value) ? "The draft has a practice label." : "Add the word Practice to your example draft.";
      result.replaceChildren(card("Draft check", text(finding), badge("steps", "unchecked")));
    }, field("Paste a short practice draft", draft), result),
  ], [submit("Check draft")]);
}

function checklist(title, key, items) {
  return view(title, [
    card("Practice list", badge("steps", "unchecked"), items.map((label, index) => {
      const id = `${key}-${index}`;
      const input = node("input", {type: "checkbox", id, checked: state.checks[id]});
      input.addEventListener("change", () => {
        save(() => { state.checks[id] = input.checked; }, input.checked ? "Step checked." : "Step unchecked.");
      });
      return node("label", {class: "check-row", for: id}, input, label);
    })),
  ]);
}

function courtAiRules() {
  return view("Court AI rules", [card("Rules on this phone", text("A fresh search for the court’s rules needs internet."),
    badge("steps", "missing"), whatThisMeans("Court AI rules", "Court directions about using AI in court work."))]);
}

function freeRecords() {
  return view("Free court records", [card("Courthouse libraries",
    text("Ask a courthouse library about free court records. A current list of libraries needs internet."),
    badge("steps", "unchecked"), whatThisMeans("Court record", "A document kept by a court."))]);
}

function lawLookup() {
  const source = select("law-source", ["BC Laws", "Federal law"]);
  const query = node("input", {id: "law-query", placeholder: "Practice", maxlength: "120", required: true});
  const date = node("input", {id: "law-date", type: "date", value: "2099-06-18", required: true});
  const result = node("output", {"aria-live": "polite"});
  return view("Law lookup", [formFor(() => {
    if (/^practice(?: response)?$/i.test(query.value.trim()) && date.value === "2099-06-18") {
      const key = source.value === "BC Laws" ? "notice" : "form";
      result.replaceChildren(card("Saved practice match", quote(documents[key]), badge("tools", "unchecked"), sourceActions("tools", key)));
    } else {
      result.replaceChildren(card("No saved match", text("A fresh search needs internet."), badge("tools", "missing")));
    }
  }, field("Source", source), field("Search words", query), field("On what date?", date), result)],
  [submit("Find in saved copies")]);
}

function childSupportMath() {
  const payment = node("input", {id: "payment", type: "number", inputmode: "decimal", min: "0", max: "99999", step: "0.01", required: true});
  const second = node("input", {id: "second-payment", type: "number", inputmode: "decimal", min: "0", max: "99999", step: "0.01", required: true});
  const result = node("output", {"aria-live": "polite"});
  return view("Child support math", [
    text("Information only. Add two made-up payments."),
    formFor(() => {
      const total = Math.round(payment.valueAsNumber * 100) + Math.round(second.valueAsNumber * 100);
      result.replaceChildren(card("Practice total", text(`$${(total / 100).toFixed(2)}`), badge("tools", "unchecked")));
    }, field("First payment ($)", payment), field("Second payment ($)", second), result),
    whatThisMeans("Child support", "Money paid to help cover a child’s needs."),
  ], [submit("Add payments")]);
}

function courtDays() {
  const start = node("input", {id: "count-from", type: "date", min: "2099-01-01", max: "2099-12-31", required: true});
  const amount = node("input", {id: "days-to-count", type: "number", min: "1", max: "60", required: true});
  const result = node("output", {"aria-live": "polite"});
  return view("Court-day counter", [text("Try weekdays in the 2099 practice calendar. Holidays are unchecked."),
    formFor(() => {
      const day = new Date(`${start.value}T12:00:00Z`);
      let remaining = amount.valueAsNumber;
      while (remaining > 0) {
        day.setUTCDate(day.getUTCDate() + 1);
        if (day.getUTCDay() !== 0 && day.getUTCDay() !== 6) remaining -= 1;
      }
      result.replaceChildren(day.getUTCFullYear() === 2099
        ? card("Practice date", text(dateLabel(day.toISOString().slice(0, 10))), badge("tools", "unchecked"))
        : card("Outside the practice calendar", text("Choose fewer days or an earlier date."), badge("tools", "missing")));
    }, field("Start date", start), field("Weekdays to count", amount), result),
    whatThisMeans("Court day", "A day the court rules count for a step."),
  ], [submit("Count practice days")]);
}

function citationChecker() {
  const citation = node("input", {id: "citation-code", placeholder: "PRACTICE-NOTICE", required: true, maxlength: "120"});
  const result = node("output", {"aria-live": "polite"});
  return view("Citation checker", [formFor(() => {
    const match = Object.entries(documents).find(([, document]) => citation.value.trim().toUpperCase() === document.id);
    result.replaceChildren(match
      ? card("Saved practice match", text(match[1].title), badge("tools", "unchecked"), sourceActions("tools", match[0]))
      : card("No saved match", badge("tools", "missing")));
  }, field("Practice copy ID", citation), result),
  whatThisMeans("Citation", "The name or number you use to find a source.")], [submit("Check saved copies")]);
}

function sourcesAndKeys() {
  return view("Sources and free keys", [
    card("BC Laws", text("No key needed. Get fresh copies when you have internet.")),
    card("Federal law", text("No key needed. Get fresh copies when you have internet.")),
    card("CanLII", text("Uses a free key. Get one when you have internet."),
      whatThisMeans("Key", "A private code a source may ask for before it shares results.")),
  ], [link("tools/law", "Open saved lookup", "primary")]);
}

function settings() {
  const size = select("text-size", ["18 px", "24 px"], `${state.settings.size} px`);
  const language = select("language", ["English", "French"], state.settings.language);
  const reading = select("reading-level", ["Plain language", "More detail"], state.settings.reading);
  return view("Settings", [
    formFor(() => {
      const preferences = {size: size.value.split(" ")[0], language: language.value, reading: reading.value};
      if (Object.keys(preferences).every(key => preferences[key] === state.settings[key])) return;
      save(() => { state.settings = preferences; }, "Preferences saved.");
    }, field("Text size", size), field("Answer language", language), field("Reading level", reading)),
    text("Answer preferences are saved for this practice session. The sample screens are in English.", "muted"),
  ], [submit("Apply preferences")]);
}

const tabViews = {today, ask, "my-case": myCase, steps, tools};
const detailViews = {
  today: {
    understood: () => view("Here’s what I understood", [card("Your practice case",
      text("You have two copies with different dates."), badge("today", "unchecked"), sourceActions("today", "notice")),
    jump("ask/versions", "Compare the two copies")]),
    summary: () => caseSummary("today"),
  },
  ask: {versions: () => compareVersions("ask")},
  "my-case": {timeline, documents: documentList, memory},
  steps: {
    topics: topicFlows, form: formInterview, draft: draftChecker,
    filing: () => checklist("Filing checklist", "filing", ["Add a label to the practice form", "Keep a copy of the practice notice", "Check that your practice form is complete"]),
    hearing: () => checklist("Hearing preparation", "hearing", ["Put the practice papers in date order", "Write down a question to ask", "Find the made-up hearing date"]),
    "court-ai": courtAiRules, records: freeRecords,
  },
  tools: {law: lawLookup, support: childSupportMath, days: courtDays, citation: citationChecker, sources: sourcesAndKeys, settings},
};

function currentView() {
  const parts = window.location.hash.slice(1).split("/");
  const [tab, detail] = parts;
  if (parts.length > 2 || !Object.hasOwn(tabViews, tab)) return {tab: "today", page: today()};
  if (!detail) return {tab, page: tabViews[tab]()};
  const knownViews = detailViews[tab];
  if (Object.hasOwn(knownViews, detail)) return {tab, detail, page: knownViews[detail]()};
  if (detail === "add-fact" && ["today", "ask", "my-case"].includes(tab)) return {tab, detail, page: addFact()};
  if (detail === "deadline" && ["today", "my-case"].includes(tab)) {
    return {tab, detail, page: view("Deadlines", [deadlineCard(tab, true)])};
  }
  const [action, key] = detail.split("-");
  if (action === "why" && Object.hasOwn(badgeInfo, key)) {
    const [label, , explanation] = badgeInfo[key];
    return {tab, detail, page: view("Why this label?", [card(label, text(explanation))])};
  }
  if (["source", "check"].includes(action) && Object.hasOwn(documents, key)) {
    return {tab, detail, page: sourceDocument(tab, key, action === "check")};
  }
  return {tab, page: tabViews[tab]()};
}

function backLink(tab) {
  const control = link(tab, [node("span", {"aria-hidden": "true"}, "←"), "Back"], "back");
  control.addEventListener("click", event => {
    if (window.history.state?.mockupBack) {
      event.preventDefault();
      window.history.back();
    }
  });
  return control;
}

function render({focus = false, keepScroll = false} = {}) {
  const {tab, detail, page} = currentView();
  const oldScroll = keepScroll ? screen.scrollTop : 0;
  const activeId = document.activeElement.id;
  document.documentElement.dataset.textSize = state.settings.size;
  document.title = `${page.title} · UCLRCDE phone mockup`;
  const heading = node("h1", {id: "screen-title", tabindex: "-1"}, page.title);
  const body = node("div", {class: "stack"}, ...page.content);
  screen.replaceChildren(...(detail ? [backLink(tab)] : []), heading, body);
  screen.scrollTop = oldScroll;
  const controls = [];
  if (announcement || previousStates.length) {
    controls.push(node("div", {class: "undo-row"}, node("p", {role: "status", class: "feedback"}, announcement),
      previousStates.length ? button("Undo", undo, null, {id: "undo"}) : null));
  }
  if (page.primary.length) controls.push(actions(...page.primary));
  dock.replaceChildren(...controls);
  dock.hidden = controls.length === 0;
  for (const entry of tabs) {
    if (entry.dataset.tab === tab) entry.setAttribute("aria-current", "page");
    else entry.removeAttribute("aria-current");
  }
  if (focus) heading.focus({preventScroll: true});
  else if (keepScroll && activeId) document.getElementById(activeId)?.focus({preventScroll: true});
}

window.addEventListener("hashchange", () => {
  if (window.history.state === null) window.history.replaceState({mockupBack: true}, "");
  announcement = "";
  removeMessage = null;
  render({focus: true});
});
if (window.history.state === null) window.history.replaceState({mockupBack: false}, "");
render();
