"use strict";

const documents = {
  notice: {
    title: "Practice notice", id: "PRACTICE-NOTICE", date: "15 June 2099",
    text: "The practice visit was set for 18 June 2099.",
    sha256: "74765e3c12a8689f9227cb5320cc2e4a6e052a1cd06c3117e561042a013b909a",
  },
  copy: {
    title: "Practice copy", id: "PRACTICE-COPY", date: "16 June 2099",
    text: "The practice visit was set for 19 June 2099.",
    sha256: "e97edc6c2fc32813774e1b22a5d85f9847f4d560cedabb46c2c4c9139b4a2d5c",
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
  {id: "sample-fact", kind: "fact", text: documents.notice.text, source: "notice", happened: "2099-06-18", recorded: "2099-06-15"},
  {id: "sample-correction", kind: "correction", text: documents.copy.text, source: "copy", happened: "2099-06-19", recorded: "2099-06-16"},
  {id: "sample-question", kind: "question", text: "Which date is in the practice notice?"},
  {id: "sample-more", kind: "more", text: "More coming. I’ll send the practice copy."},
  {id: "sample-side", kind: "fact", kept: true, text: "Side thought: I should find a bigger folder."},
  {id: "sample-unsorted", kind: null, text: "Actually, which copy did I put in the folder?"},
];
const fullNotice = "Notice: this is procedural legal information, not legal advice. Check every step and deadline against the court's own rules, and speak to a lawyer, duty counsel or legal aid where you can.";
const datesNotice = "You are responsible for your own dates";
const sampleDateRule = "Count weekdays after the start date. Leave out Saturday and Sunday.";
const practiceInstructions = "Use the saved practice copies. Quote their exact words. Mark any gaps as not checked.";
const memoryExamples = [
  {title: "Visit date", text: documents.notice.text, status: "supported", source: "notice"},
  {title: "Spare copy", text: "A note mentions a third copy.", status: "unsupported"},
  {title: "Old date note", text: "The practice case first used 19 June 2099.", status: "superseded"},
];

let state = {
  messages: initialMessages,
  questionId: "sample-question",
  confirmed: {record: false, summary: false},
  approved: null,
  sent: null,
  advanced: false,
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
const noticeLink = document.querySelector("#notice-link");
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

function view(title, content, primary = [], secondary = []) {
  return {title, content, primary, secondary};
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

function unsortedCount() {
  return state.messages.filter(message => !message.kind).length;
}

function changeCollection(mutate, message) {
  save(() => {
    mutate();
    state.confirmed = {record: false, summary: false};
    state.approved = null;
  }, message);
}

function collect() {
  const input = node("textarea", {id: "collected-item", rows: "3", required: true, maxlength: "400",
    placeholder: "Tell us anything: questions, facts, worries, corrections"});
  const hint = node("p", {id: "dictation-hint", class: "muted", role: "status"});
  const dictate = button("Dictate", () => {
    hint.textContent = "Use the microphone on your phone keyboard.";
    input.focus();
  }, null, {"aria-describedby": "dictation-hint"});
  const form = formFor(() => {
    const value = input.value.trim();
    if (!value) {
      hint.textContent = "Enter a made-up note first.";
      input.focus();
      return;
    }
    const entry = {
      id: `entry-${++nextMessageId}`, text: value, kind: messageType(value),
      kept: /^(?:side thought|worry|reminder to myself)\s*:/i.test(value),
      recorded: new Date().toISOString().slice(0, 10),
    };
    changeCollection(() => { state.messages.push(entry); }, "Item collected.");
  }, node("div", {class: "question-heading"}, node("label", {for: input.id}, "Your note"), dictate), input, hint);
  const sorting = unsortedCount();
  const ordered = [...state.messages].reverse().sort((left, right) => Number(Boolean(left.kind)) - Number(Boolean(right.kind)));
  return view("Collect", [
    form,
    node("p", {class: "progress", role: "status"}, `${state.messages.length} items collected, ${sorting} ${sorting === 1 ? "needs" : "need"} sorting`),
    ...ordered.map(messageCard),
  ], [submit("Collect item"), link("prepare", "Move to Prepare")]);
}

function messageType(value) {
  const words = value.replaceAll("’", "'");
  const matches = [
    ["correction", /\b(?:actually|correction|i meant|that's wrong)\b|\bnot\s+.+?\s+but\s+\S/i],
    ["question", /\?\s*$|^(?:who|whom|what|when|where|why|how|which|whose|am|is|are|was|were|can|could|should|would|will|do|does|did|have|has|may)\b/i],
    ["more", /\b(?:more coming|wait|i'll send|part 1 of)\b/i],
  ].filter(([, rule]) => rule.test(words));
  if (matches.length > 1) return null;
  return matches.length === 1 ? matches[0][0] : "fact";
}

function messageCard(message) {
  const title = message.kind ? messageKinds[message.kind] : "Needs sorting";
  const keep = message.kind === "more" ? text("Stays in Collect.", "muted")
    : button(message.kept ? "Include in Prepare" : "Keep in Collect", () => {
      changeCollection(() => { message.kept = !message.kept; }, message.kept ? "Item can be reviewed in Prepare." : "Item stays in Collect.");
    }, null, {"aria-pressed": String(Boolean(message.kept))});
  const removal = removeMessage === message.id
    ? node("div", {class: "stack"}, text("Remove this item?"),
      actions(button("Keep item", () => { removeMessage = null; render({keepScroll: true}); }),
        button("Confirm removal", () => {
          removeMessage = null;
          changeCollection(() => { state.messages = state.messages.filter(entry => entry.id !== message.id); }, "Item removed.");
        })))
    : button("Remove item", () => { removeMessage = message.id; render({keepScroll: true}); });
  return card(title, text(message.text), typeChoices(message), actions(keep, removal));
}

function typeChoices(message) {
  return node("div", {class: "two-up", role: "group", "aria-label": "Choose a message type"},
    Object.entries(messageKinds).map(([kind, label]) => button(label, () => {
      if (message.kind !== kind) {
        changeCollection(() => { message.kind = kind; }, `Message marked ${label.toLowerCase()}.`);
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

function dateLabel(value) {
  if (!value) return "Not recorded";
  return new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "long", year: "numeric", timeZone: "UTC"})
    .format(new Date(`${value}T12:00:00Z`));
}

function factsInOrder() {
  return state.messages.filter(message => !message.kept && ["fact", "correction"].includes(message.kind))
    .sort((left, right) => (left.happened || "9999").localeCompare(right.happened || "9999"));
}

function openQuestions() {
  return state.messages.filter(message => !message.kept && message.kind === "question");
}

function chosenQuestion() {
  const questions = openQuestions();
  return questions.find(message => message.id === state.questionId) || questions[0];
}

function questionPicker() {
  const questions = openQuestions();
  if (questions.length === 0) return text("Add a question in Collect.");
  if (questions.length === 1) return text(questions[0].text);
  const control = node("select", {id: "packet-question"},
    questions.map(message => node("option", {value: message.id}, message.text)));
  control.value = chosenQuestion().id;
  control.addEventListener("change", () => {
    save(() => {
      state.questionId = control.value;
      state.confirmed.summary = false;
      state.approved = null;
    }, "Question selected.");
  });
  return field("Question to send", control);
}

function readyToAsk() {
  return unsortedCount() === 0 && Boolean(chosenQuestion()) && state.confirmed.record && state.confirmed.summary;
}

function confirmPart(key, title) {
  const confirmed = state.confirmed[key];
  return button(confirmed ? `${title} confirmed` : `Confirm ${title.toLowerCase()}`, () => {
    save(() => {
      state.confirmed[key] = !confirmed;
      state.approved = null;
    }, confirmed ? "Confirmation removed." : `${title} confirmed.`);
  }, confirmed ? "selected" : null, {id: `confirm-${key}`, "aria-pressed": String(confirmed)});
}

function prepare() {
  const pending = unsortedCount();
  return view("Prepare", [
    pending ? text(`${pending} ${pending === 1 ? "item needs" : "items need"} sorting in Collect.`, "progress") : null,
    card("Case record", jump("prepare/timeline", "Facts in time order"),
      node("div", {class: "two-up"}, link("prepare/documents", "Documents"), link("prepare/memory", "Memory"))),
    card("Summary and question", questionPicker(), jump("prepare/summary", "Case summary"),
      jump("prepare/versions", "Other possible versions")),
  ], [button("Ready to ask", () => {
    if (!readyToAsk()) return;
    save(() => { state.approved = buildPracticePacket(); }, "Clean packet ready.");
    window.location.hash = "ask";
  }, "primary", {disabled: !readyToAsk()})], [confirmPart("record", "Record"), confirmPart("summary", "Summary")]);
}

function buildPracticePacket() {
  const question = chosenQuestion();
  const facts = factsInOrder();
  const included = new Set([question.id, ...facts.map(message => message.id)]);
  return {
    payload: {
      rules: practiceInstructions,
      cleanCase: [
        "Practice parenting case. Court file number not recorded.",
        "Applicant and respondent.",
        ...facts.map(message => `${message.text} [${message.source ? documents[message.source].title : "Collected note"}]`),
        "Locked copies: Practice notice, Practice copy, Practice form sheet.",
        ...memoryExamples.filter(item => item.status === "supported").map(item => `Supported memory: ${item.text}`),
      ],
      question: question.text,
    },
    receipt: [
      ...state.messages.filter(message => !included.has(message.id)).map(message => ({
        text: message.text,
        reason: message.kept ? "Kept in Collect" : message.kind === "more" ? "More coming" : "Unselected question",
      })),
      ...memoryExamples.filter(item => item.status !== "supported").map(item => ({
        text: item.text, reason: `${badgeInfo[item.status][0]} memory`,
      })),
    ],
  };
}

function packetPreview(payload) {
  return node("section", {id: "packet-preview", class: "stack", "aria-label": "Packet preview"},
    card("Rules", text(payload.rules)),
    card("Clean case", ...payload.cleanCase.map(line => text(line))),
    card("Question", text(payload.question)));
}

function packetReceipt(receipt) {
  return node("details", {class: "card"}, node("summary", {}, `Packet receipt · ${receipt.length} left out`),
    receipt.length ? receipt.map(item => text(`${item.reason}: ${item.text}`)) : text("No collected items were left out."));
}

function ask() {
  const packet = state.approved || state.sent;
  if (!packet) {
    return view("Ask", [card("Clean packet", text("Confirm your case in Prepare to see what will be sent."))],
      [link("prepare", "Go to Prepare", "primary")]);
  }
  const preview = packetPreview(packet.payload);
  const receipt = packetReceipt(packet.receipt);
  if (state.approved) {
    return view("Ask", [preview, receipt], [button("Send clean question", () => {
      if (state.approved !== packet) return;
      save(() => { state.sent = packet; state.approved = null; }, "Practice answer ready.");
    }, "primary")]);
  }
  return view("Ask", [
    card("Practice answer", text("The saved notice gives the practice visit as 18 June 2099."),
      badge("ask", "coverage"), sourceActions("ask", "notice")),
    card("Different date in the copy", text("The copy says 19 June 2099."), badge("ask", "wrong"), sourceActions("ask", "copy")),
    card("Practice form quote", badge("ask", "stale"), badge("ask", "missing"), sourceActions("ask", "form")),
    node("details", {class: "card"}, node("summary", {}, "Sent practice packet"), preview), receipt,
  ], [link("collect", "Collect a follow-up", "primary")]);
}

function timeline() {
  const entries = factsInOrder();
  return view("Facts in time order", entries.length ? entries.map(message => card(messageKinds[message.kind],
    text(message.text), text(`Happened: ${dateLabel(message.happened)}`), text(`Recorded: ${dateLabel(message.recorded)}`),
    message.source ? link(`prepare/source-${message.source}`, "Source quote") : link(`prepare/note-${message.id}`, "Source note"),
  )) : [text("No facts recorded.")]);
}

function documentList() {
  return view("Locked documents", Object.entries(documents).map(([key, document]) => card(document.title,
    text(`Locked ${document.date}.`), jump(`prepare/source-${key}`, "Evidence details"))));
}

function memory() {
  return view("Memory", memoryExamples.map(item => card(item.title, item.source ? quote(item) : text(item.text),
    badge("prepare", item.status), item.source ? link(`prepare/source-${item.source}`, "Source quote") : null)));
}

function caseSummary() {
  const questions = openQuestions();
  return view("Case summary", [
    card("Court and file", text("Practice parenting case. File number not recorded."),
      whatThisMeans("File number", "A label the court uses to find your case.")),
    card("Parties", text("Applicant and respondent."),
      whatThisMeans("Applicant", "A person who asks the court to do something."),
      whatThisMeans("Respondent", "A person who replies to a request made to the court.")),
    card("Orders made", text("None recorded."), whatThisMeans("Order", "A written court decision or direction.")),
    card("Documents filed", text("No filing recorded."), whatThisMeans("Filing", "Giving a document to the court to keep.")),
    card("Facts in time order", ...factsInOrder().map(message => text(message.text))),
    card("Open questions", ...(questions.length ? questions.map(message => text(message.text)) : [text("None recorded.")])),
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
  ["deadlines", "Deadline rules"], ["citation", "Citation checker"], ["settings", "Settings"],
];

function steps() {
  return view("Steps", [
    card("Choose your next step", text("Start from your type of family case."), jump("steps/topics", "Topic flows")),
    ...stepRoutes.map(([route, label]) => jump(`steps/${route}`, label)),
  ], [link("steps/form", "Start a form", "primary")]);
}

function tools() {
  const toggle = button(["Advanced", node("span", {class: "switch-state", "aria-hidden": "true"}, state.advanced ? "On" : "Off")], () => {
    save(() => { state.advanced = !state.advanced; }, state.advanced ? "Advanced off." : "Advanced on.");
  }, "switch", {id: "advanced-switch", role: "switch", "aria-checked": String(state.advanced)});
  return view("Tools", [
    toggle,
    state.advanced ? node("div", {class: "stack", id: "advanced-fields"},
      card("Matter id", text("MATTER-SYNTH-0001")),
      card("Procedure map id", text("PRACTICE-PARENTING")),
      card("Chatbot instructions", text(practiceInstructions))) : null,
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
  return view("Court-day counter", [dateRuleCard(), text("Try weekdays in the 2099 practice calendar. Holidays are unchecked."),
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

function dateRuleCard() {
  return card("Practice counting rule", text(datesNotice), quote({text: sampleDateRule}), badge("tools", "unchecked"));
}

function deadlineRules() {
  return view("Deadline rules", [dateRuleCard()], [link("tools/days", "Court-day counter", "primary")]);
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

const tabViews = {collect, prepare, ask, steps, tools};
const detailViews = {
  prepare: {timeline, documents: documentList, memory, summary: caseSummary, versions: () => compareVersions("prepare")},
  steps: {
    topics: topicFlows, form: formInterview, draft: draftChecker,
    filing: () => checklist("Filing checklist", "filing", ["Add a label to the practice form", "Keep a copy of the practice notice", "Check that your practice form is complete"]),
    hearing: () => checklist("Hearing preparation", "hearing", ["Put the practice papers in date order", "Write down a question to ask", "Find the made-up hearing date"]),
    "court-ai": courtAiRules, records: freeRecords,
  },
  tools: {law: lawLookup, support: childSupportMath, days: courtDays, deadlines: deadlineRules,
    citation: citationChecker, sources: sourcesAndKeys, settings},
};

function currentView() {
  const parts = window.location.hash.slice(1).split("/");
  const [tab, detail] = parts;
  if (parts.length > 2 || !Object.hasOwn(tabViews, tab)) return {tab: "collect", page: collect()};
  if (!detail) return {tab, page: tabViews[tab]()};
  const knownViews = detailViews[tab];
  if (knownViews && Object.hasOwn(knownViews, detail)) return {tab, detail, page: knownViews[detail]()};
  if (detail === "notice") return {tab, detail, page: view("Legal information notice", [text(fullNotice)])};
  if (tab === "prepare" && detail.startsWith("note-")) {
    const fact = factsInOrder().find(message => message.id === detail.slice(5));
    if (fact) return {tab, detail, page: view("Source note", [card("What you collected", quote(fact),
      text(`Recorded: ${dateLabel(fact.recorded)}`))])};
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
  if (page.secondary.length) controls.push(actions(...page.secondary));
  if (page.primary.length) controls.push(actions(...page.primary));
  dock.replaceChildren(...controls);
  dock.hidden = controls.length === 0;
  noticeLink.href = `#${tab}/notice`;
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
