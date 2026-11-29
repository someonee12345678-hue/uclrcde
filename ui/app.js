"use strict";
(function () {
  const API = "/api/legal/";
  const SCREENS_PATH = "/api/legal/screens";
  const TABS = ["main", "burner", "prep", "cases"];
  const screens = {};
  let lastGoodReply = "";

  function byId(id) { return document.getElementById(id); }

  function setStatus(text, offline) {
    const node = byId("status");
    node.textContent = text;
    node.className = offline ? "offline" : "";
  }

  function noteGoodReply() {
    lastGoodReply = new Date().toLocaleTimeString();
    setStatus("Connected. Last good reply at " + lastGoodReply + ".", false);
  }

  function noteOffline() {
    setStatus("offline - last good reply at " + (lastGoodReply || "never") + ".", true);
  }

  function callApi(path, options) {
    return fetch(API + path, options).then(function (reply) {
      return reply.json().then(function (body) {
        if (!reply.ok) {
          throw new Error(body.reason || "the request was refused");
        }
        noteGoodReply();
        return body;
      });
    });
  }

  const api = {
    get: function (path) { return callApi("app/" + path); },
    post: function (path, body) {
      return callApi("app/" + path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body)
      });
    }
  };

  function fail(error) {
    if (error instanceof TypeError) {
      noteOffline();
    } else {
      setStatus(String(error.message), false);
    }
  }

  function fillList(listId, lines) {
    const list = byId(listId);
    list.replaceChildren();
    lines.forEach(function (line) {
      const item = document.createElement("li");
      item.textContent = line;
      list.appendChild(item);
    });
  }

  function showTab(name) {
    TABS.forEach(function (tab) {
      byId("tab-" + tab).hidden = tab !== name;
      byId("tabbtn-" + tab).setAttribute("aria-selected", tab === name ? "true" : "false");
    });
  }

  function openScreen(tab, screenId) {
    if (tab === "side") {
      toggleSide(true);
    } else if (TABS.indexOf(tab) >= 0) {
      showTab(tab);
    }
    const section = screenId ? byId("screen-" + screenId) : null;
    if (section) {
      section.scrollIntoView();
    }
  }

  function toggleSide(open) {
    byId("side").hidden = !open;
    byId("more").setAttribute("aria-expanded", open ? "true" : "false");
  }

  function renderChecklist(state) {
    const list = byId("principal-checklist");
    list.replaceChildren();
    byId("checklist-count").textContent = state.done_count + " of " + state.total + " done" + (state.retired ? " (list retired)" : "");
    state.items.forEach(function (item) {
      const row = document.createElement("li");
      const label = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = item.done;
      box.addEventListener("change", function () {
        api.post("checklist", {
          scope: "APP", checklist_id: "principal",
          event: { kind: box.checked ? "TICK" : "UNTICK", item_id: item.item_id, text: "" },
          at: new Date().toISOString()
        }).then(renderChecklist).catch(fail);
      });
      label.appendChild(box);
      label.appendChild(document.createTextNode((item.done ? "Done: " : "To do: ") + item.text));
      row.appendChild(label);
      list.appendChild(row);
    });
  }

  function loadWelcome() {
    return api.get("welcome").then(function (welcome) {
      fillList("instruction-set", welcome.instruction_set);
      fillList("walkthrough", welcome.walkthrough.map(function (step) { return step.title + ". " + step.why; }));
      renderChecklist(welcome.principal_checklist);
    });
  }

  function addNote(thread, fieldId) {
    const field = byId(fieldId);
    api.post("notes", { case_id: byId("case-id").value.trim(), thread: thread, text: field.value, at: new Date().toISOString() })
      .then(function (result) {
        field.value = "";
        setStatus("Note kept (" + result.count_in_thread + " in the " + thread.toLowerCase() + " thread).", false);
      }).catch(fail);
  }

  function loadCases() {
    return api.get("cases").then(function (result) {
      const lines = [];
      result.types.forEach(function (group) {
        lines.push(group.case_type + ": " + group.cases.map(function (item) { return item.case_id + " (" + item.title + ")"; }).join(", "));
      });
      result.untyped.forEach(function (item) { lines.push("No type yet: " + item.case_id + " (" + item.title + ")"); });
      fillList("cases-list", lines);
    });
  }

  function register(screenId, mount) {
    const section = document.createElement("section");
    section.id = "screen-" + screenId;
    const info = screens[screenId];
    const heading = document.createElement("h3");
    heading.textContent = info.title;
    section.appendChild(heading);
    const host = info.tab === "side" ? byId("side") : byId("tab-" + info.tab);
    host.appendChild(section);
    mount(section, {
      get: function (path) { return callApi(screenId + "/" + path); },
      post: function (path, body) {
        return callApi(screenId + "/" + path, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
        });
      }
    });
  }

  window.uclrcdeScreens = { register: register };

  function loadScreens() {
    return fetch(SCREENS_PATH).then(function (reply) { return reply.json(); }).then(function (result) {
      result.screens.forEach(function (screen) {
        screens[screen.screen_id] = screen;
      });
      result.screens.filter(function (screen) { return screen.built; }).forEach(function (screen) {
        const script = document.createElement("script");
        script.src = "screen_" + screen.screen_id + ".js";
        document.body.appendChild(script);
      });
    });
  }

  function start() {
    TABS.forEach(function (tab) {
      byId("tabbtn-" + tab).addEventListener("click", function () { showTab(tab); if (tab === "cases") { loadCases().catch(fail); } });
    });
    byId("more").addEventListener("click", function () { toggleSide(byId("side").hidden); });
    byId("add-main").addEventListener("click", function () { addNote("MAIN", "note-main"); });
    byId("add-burner").addEventListener("click", function () { addNote("BURNER", "note-burner"); });
    byId("build-handoff").addEventListener("click", function () {
      api.post("burner_handoff", { case_id: byId("case-id").value.trim(), settings: {} }).then(function (result) {
        byId("handoff-text").textContent = result.text;
      }).catch(fail);
    });
    byId("set-type").addEventListener("click", function () {
      api.post("case_type", { case_id: byId("case-id").value.trim(), case_type: byId("case-type").value, at: new Date().toISOString() })
        .then(loadCases).catch(fail);
    });
    byId("run-slash").addEventListener("click", function () {
      api.post("slash", { text: byId("slash-input").value }).then(function (result) {
        byId("slash-output").textContent = result.text;
        openScreen(result.open_tab, result.open_screen);
      }).catch(fail);
    });
    loadWelcome().then(loadScreens).catch(fail);
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("sw.js").catch(function () { return null; });
    }
  }

  start();
})();

(function () {
  const link = document.createElement("a");
  link.href = "/keys.html";
  link.textContent = "Sources and free keys";
  document.querySelector("header").after(link);
})();
