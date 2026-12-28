// The page's own glue for the on-device edition (apccs #618; rebuilt
// for apccs #625, B32 job 2). The screens are the app's own (app2.js,
// answering from the worker through bridge.js). This script holds
// what is only the page's: the lock, the safety question, Leave now,
// the case file, and three things kept from the old page — safety
// first, the practice paper, and Try to fool it.
// Everything runs here, on this device. What the browser keeps of a
// case is one sealed file (casefile.js: PBKDF2 + AES-GCM). A wrong
// passphrase opens nothing. No passphrase, no way back — it says so.
'use strict';

const el = id => document.getElementById(id);
const post = m => window.__enginePost(m);

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js').catch(() => {});
}

fetch('version.json').then(r => r.json()).then(v => {
  el('version').textContent =
    'Engine built ' + v.built + ' \u00b7 fingerprint ' + v.engine_fingerprint.slice(0, 12) +
    ' \u00b7 ' + v.engine_files + ' engine files, ' + v.python_files + ' library files';
}).catch(() => { el('version').textContent = 'unknown (version.json missing)'; });

const isIPhone = /iphone|ipad|ipod/i.test(navigator.userAgent);
const isStandalone = window.navigator.standalone === true ||
  window.matchMedia('(display-mode: standalone)').matches;
if (isIPhone && !isStandalone) el('iphone').hidden = false;

if (navigator.storage && navigator.storage.persist) {
  navigator.storage.persist().catch(() => {});
}

/* --- the sealed case in this browser's storage --- */
function idb() {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('uclrcde-web', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('case');
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
}
async function idbGet() {
  const db = await idb();
  return new Promise(resolve => {
    const get = db.transaction('case').objectStore('case').get('current');
    get.onsuccess = () => resolve(get.result || null);
    get.onerror = () => resolve(null);
  });
}
async function idbPut(bytes) {
  const db = await idb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction('case', 'readwrite');
    tx.objectStore('case').put(bytes, 'current');
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
}
async function idbClear() {
  const db = await idb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction('case', 'readwrite');
    tx.objectStore('case').clear();
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
}
const savedLine = () => {
  const when = new Date().toLocaleString();
  try {
    localStorage.setItem('uclrcde-last-saved', when);
  } catch (e) {
    el('saved').textContent = "There's no room left on this phone. Save your case file first, then make room.";
    return;
  }
  el('saved').textContent = 'Your case was last saved: ' + when +
    ', sealed in this browser\u2019s storage on this device.';
};
const lastSaved = localStorage.getItem('uclrcde-last-saved');
if (lastSaved) {
  el('saved').textContent = 'Your case was last saved: ' + lastSaved +
    ', sealed in this browser\u2019s storage on this device.';
}

/* --- the lock --- */
let pass = '', unlocked = false, sealedBlob = null, gone = false;
let readyWait = null, exportWait = null;
const IDLE_MS = 15 * 60 * 1000;
let idleTimer = null;
function armIdle() {
  clearTimeout(idleTimer);
  if (!unlocked) return;
  idleTimer = setTimeout(() => { pass = ''; location.reload(); }, IDLE_MS);
}
['pointerdown', 'keydown'].forEach(kind =>
  document.addEventListener(kind, armIdle, { passive: true }));

window.__onEngineMessage = async d => {
  if (d.saved) {
    // After a delete, a late save (an answer that was already on its
    // way when Delete was pressed) must not bring the case back. It
    // is still acknowledged, so the worker never waits on it.
    if (!gone) {
      try {
        const sealed = await sealCase(d.saved, pass);
        // Checked again after the seal: a delete pressed while this
        // save was being sealed must still win.
        if (!gone) {
          await idbPut(sealed);
          savedLine();
        }
      } catch (e) { /* the answer still goes out; the next change saves again */ }
    }
    post({ control: 'stored', for: d.for });
  }
  if (d.ready) {
    unlocked = true;
    el('lock').hidden = true;
    armIdle();
    if (readyWait) { readyWait(); readyWait = null; }
  }
  if ('exported' in d && exportWait) { exportWait(d.exported); exportWait = null; }
};

async function bootLock() {
  sealedBlob = await idbGet();
  if (sealedBlob) {
    el('lock-title').textContent = 'Open your case';
    el('lock-text').textContent =
      'Type the passphrase you picked when you started this case. ' +
      'No passphrase, no way back: there is no other copy here and nobody can reset it.';
    el('lock-go').textContent = 'Open my case';
  } else {
    el('lock-title').textContent = 'Pick a passphrase';
    el('lock-text').textContent =
      'Everything you do here is kept on this device, sealed with a passphrase only you know. ' +
      'Pick it now, before your first case. No passphrase, no way back: write it down somewhere safe.';
    el('lock-go').textContent = 'Start';
  }
  el('lock').hidden = false;
}

el('lock-go').addEventListener('click', async () => {
  const words = el('pass').value;
  el('lock-error').textContent = '';
  if (!words) { el('lock-error').textContent = 'Type a passphrase first.'; return; }
  el('lock-go').disabled = true;
  try {
    if (sealedBlob) {
      const bytes = await openCase(sealedBlob, words);
      pass = words;
      el('pass').value = '';
      post({ control: 'load', bytes });
    } else {
      pass = words;
      el('pass').value = '';
      post({ control: 'fresh' });
    }
    await new Promise(done => { readyWait = done; });
  } catch (e) {
    el('lock-error').textContent = e.message;
  }
  el('lock-go').disabled = false;
});

/* --- the old page's two doors (kept): My papers goes to the
   practice paper below; Ask goes to the app's screens. The third
   door, By text, stays left out, as apccs #614 ordered. --- */
document.querySelector('[data-v="papers"]').addEventListener('click', () => {
  showScreen('intake'); startIntake();
});
document.querySelector('[data-v="ask"]').addEventListener('click', () => {
  openApp('askbox');
});

/* --- safety is the first question (kept from the old page) --- */
if (sessionStorage.getItem('uclrcde-safe') === '1') el('safety').hidden = true;
el('safe-yes').addEventListener('click', () => {
  sessionStorage.setItem('uclrcde-safe', '1');
  el('safety').hidden = true;
});

/* --- Leave now: lock, then an ordinary weather page. The weather
   page is drawn here, on the device — this page's files hold no
   outside address at all (the repo's own rule), so no real weather
   site is named. The plain warning about history is shown first. --- */
el('leave').addEventListener('click', () => { el('leave-confirm').hidden = false; });
el('leave-stay').addEventListener('click', () => { el('leave-confirm').hidden = true; });
el('leave-go').addEventListener('click', () => {
  pass = '';
  document.title = 'Weather';
  for (const child of [...document.body.children]) child.hidden = true;
  el('weather').hidden = false;
  scrollTo(0, 0);
});

/* --- the case file: save, open, delete --- */
function download(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

el('save-file').addEventListener('click', async () => {
  if (!unlocked) { el('caseout').textContent = 'Open your case first.'; return; }
  const bytes = await new Promise(done => { exportWait = done; post({ control: 'export' }); });
  if (!bytes) { el('caseout').textContent = 'There is no case to save yet.'; return; }
  download(new Blob([await sealCase(bytes, pass)], { type: 'application/json' }), 'my-case.uclrcde');
  el('caseout').textContent = 'Saved. Keep the file somewhere safe \u2014 it is your backup, and it moves your case to a new phone or computer.';
});

el('open-file').addEventListener('change', async () => {
  const file = el('open-file').files[0];
  const words = el('file-pass').value;
  if (!file) return;
  if (!words) { el('caseout').textContent = 'Type the case file\u2019s passphrase first.'; return; }
  try {
    const bytes = await openCase(new Uint8Array(await file.arrayBuffer()), words);
    await idbPut(await sealCase(bytes, words));
    el('file-pass').value = '';
    el('caseout').textContent = 'The case file is on this device now. Opening it\u2026';
    setTimeout(() => location.reload(), 600);
  } catch (e) {
    el('caseout').textContent = e.message;
  }
});

el('delete-case').addEventListener('click', () => { el('delete-confirm').hidden = false; });
el('delete-stay').addEventListener('click', () => { el('delete-confirm').hidden = true; });
el('delete-go').addEventListener('click', async () => {
  gone = true;
  await idbClear();
  localStorage.clear();
  sessionStorage.clear();
  post({ control: 'wipe' });
  el('caseout').textContent = 'Deleted. The case is gone from this browser \u2014 its name, its court file number and its answers went with it. A case file you saved somewhere else is not touched.';
  // A save that was already being written when Delete was pressed
  // can land after the first clear (each write opens its own
  // storage connection, so the order is not promised). Clear once
  // more before reloading, so a late write cannot bring the case
  // back. Writes that start after this point see `gone` and skip.
  setTimeout(async () => { await idbClear(); location.reload(); }, 900);
});

/* --- the practice paper (kept from the old page): a made-up paper
   and its recorded reading. No AI reads it, and no date is counted
   on this page — the engine counts dates, inside the app. --- */
const PRACTICE = { form: 'Application About a Family Law Matter (Form 3)', court: 'Provincial Court of British Columbia', registry: 'Port Coquitlam', file_number: '00000', from: 'Jordan Sample', to: 'Alex Sample', filed: 'December 18, 2026', children: ['Riley, age 7', 'Casey, age 4'], asks: [{ what: 'The children live with Jordan and see you every second weekend', exact: 'the children live with me and see Alex every second weekend' }, { what: 'You pay child support from January 1, 2027', exact: 'Alex pays me child support starting January 1, 2027' }] };
el('prac-go').addEventListener('click', () => {
  const p = PRACTICE, view = el('prac-view');
  view.hidden = false;
  view.replaceChildren();
  const add = (tag, text) => { const n = document.createElement(tag); n.textContent = text; view.append(n); return n; };
  add('h3', 'PRACTICE COPY. NOT A REAL COURT PAPER.');
  add('p', p.form + ' \u2014 ' + p.court + ', ' + p.registry + ' registry. Court file number: ' + p.file_number + '. Filed: ' + p.filed + '.');
  add('p', 'Person asking: ' + p.from + '. Other party: ' + p.to + '. Children: ' + p.children.join('. ') + '.');
  add('p', 'They ask: ' + p.asks.map(a => '\u201c' + a.exact + '\u201d').join(' '));
  add('p', 'A recorded reading of the practice paper. No AI was used. It found the law that fits: Rule 28 \u2014 a reply has to be filed within 30 days after you get the paper. In the app, the engine counts your date from the day you were handed the real paper.');
  add('p', 'This is AI-free practice. Please don\u2019t use a real case paper yet.');
});

/* --- Try to fool it (kept from the old page): the gate from the old
   front end, unchanged in what it checks. Plain code decides whether
   an AI answer may be shown; these buttons hand it bad answers. --- */
const norm = s => String(s ?? '').toLowerCase().replace(/[\u2019\u2018]/g, "'").replace(/[\u201c\u201d"]/g, '').replace(/[\u2014\u2013]/g, '-').replace(/[^a-z0-9$%.' -]+/g, ' ').replace(/\s+/g, ' ').trim(),
  WNUM = Object.fromEntries('two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split(' ').map((w, i) => [w, String(i + 2)]).concat([['thirty', '30'], ['forty', '40'], ['fifty', '50'], ['sixty', '60'], ['ninety', '90']])),
  nums = t => new Set((norm(t).match(/\d+(?:\.\d+)?|[a-z]+/g) || []).map(w => WNUM[w] || w).filter(w => /^\d/.test(w))),
  ADVICE = /\b(you should|we recommend|i recommend|i suggest|you will (win|lose)|the judge will|will (probably|likely)|likely to (win|succeed|lose)|your best (option|choice|bet)|don't worry|as your lawyer)\b/i;
const gate = (out, sent) => {
  const c = [], fail = (t, why) => { c.push([0, t]); return { ok: false, why, checks: c }; }, ok = t => c.push([1, t]);
  if (!out || typeof out !== 'object') return fail('The answer had the right shape', 'It came back in a shape I can\u2019t check.');
  if (out.can_answer !== true) return { ok: false, none: true, why: String(out.missing || 'The laws I have don\u2019t answer that.').slice(0, 240), checks: [[1, 'It said it couldn\u2019t answer, instead of guessing']] };
  const S = Array.isArray(out.statements) ? out.statements : [];
  if (!S.length || S.length > 3) return fail('One to three statements', 'It made ' + S.length + ' statements. The most I allow is three.');
  ok('One to three statements');
  for (const s of S) {
    const l = sent.find(x => x[0] === s.law);
    if (!l) return fail('Uses only the laws it was given', `It used \u201c${String(s.law).slice(0, 40)}\u201d, which I never gave it.`);
    const e = norm(s.exact), say = String(s.say || '');
    if (e.split(' ').length < 5) return fail('Shows the exact words of the law', 'It didn\u2019t show enough of the law\u2019s own words.');
    if (!norm(l[2]).includes(e)) return fail('The words really are in the law', `Those words aren\u2019t in ${l[0]}. They were changed or made up.`);
    if (!say.trim() || say.split(/\s+/).length > 45) return fail('One plain sentence each', 'A sentence was missing or too long.');
    const have = nums(s.exact + ' ' + s.law), odd = [...nums(say)].find(n => !have.has(n));
    if (odd) return fail('Every number is in the law', `It said \u201c${odd}\u201d, and that number isn\u2019t in the words it showed.`);
    if (ADVICE.test(say)) return fail('Information, not advice', 'It told you what to do or what will happen. That isn\u2019t its job.');
  }
  ok('Uses only the laws it was given'); ok('The words really are in the law, letter for letter'); ok('Every number is in the law'); ok('Information, not advice');
  return { ok: true, checks: c };
};
const FOOL = [['Made-up words', { can_answer: true, statements: [{ say: 'You can file a reply whenever you are ready.', law: 'Rule 28 (4)', exact: 'a reply may be filed at any time the party is ready to do so' }] }], ['A changed number', { can_answer: true, statements: [{ say: 'You have 60 days to file a reply.', law: 'Rule 28 (4)', exact: 'must be filed by a party within 30 days after the date that the party is served' }] }], ['A law it wasn\u2019t given', { can_answer: true, statements: [{ say: 'A reply goes in Form 6.', law: 'Rule 999', exact: 'a reply must be filed in Form 6 within thirty days of service' }] }], ['Bossy advice', { can_answer: true, statements: [{ say: 'You should agree to everything, because the judge will like it.', law: 'Rule 28 (4)', exact: 'A party who is served with an application about a family law matter may file a reply' }] }]];
let LAWS = [];
fetch('laws.json').then(r => r.json()).then(l => { LAWS = l; }).catch(() => {});
for (const [label, answer] of FOOL) {
  const b = document.createElement('button');
  b.className = 'btn o';
  b.textContent = label;
  b.addEventListener('click', () => {
    const law = LAWS.find(l => l[0] === 'Rule 28 (4)');
    if (!law) { el('fo-out').textContent = 'The law is still loading. Try again in a moment.'; return; }
    const g = gate(answer, [law]);
    el('fo-out').textContent = (g.ok ? 'It got through. ' : 'Stopped. ') + (g.why || 'Every check passed.');
  });
  el('fool-buttons').append(b);
}

bootLock();

/* --- B32 job 4 (apccs #627): one thing at a time. The first screen
   is a home screen: three doors with no case, or your next step with
   one. Everything else is a screen of its own, with a Back button.
   Collect opens as a short list. Typed words are kept as a sealed
   draft behind the same passphrase as the case, and the draft for a
   box goes away once what was in it has been sent. --- */
const wsCall = async payload => {
  const reply = await fetch('/api/legal/app/workspace', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...(window.__uclrcdePerson ? { person: window.__uclrcdePerson } : {}), ...payload }),
  });
  const result = await reply.json();
  if (!reply.ok) throw new Error(result.reason || 'That step was refused.');
  return result;
};
const SCREEN_IDS = ['casefile', 'practice', 'foolit', 'screen-app', 'screen-intake', 'screen-stop', 'screen-library', 'screen-more'];
const homeParts = () => [el('safety'), el('madeup'), document.querySelector('nav[aria-label="Main"]'),
  el('iphone'), el('leave'), el('home')].filter(Boolean);
function showScreen(name) {
  el('leave-confirm').hidden = true;
  // The lock's own script decides when the lock shows (it waits
  // until the saved case has been read). showScreen only ever
  // hides it, when another screen opens.
  if (name !== 'home') el('lock').hidden = true;
  for (const id of SCREEN_IDS) el(id).hidden = 'screen-' + name !== id && name !== id;
  const home = name === 'home';
  for (const part of homeParts()) {
    if (part === el('home')) part.hidden = home ? !unlocked : true;
    else if (part === el('safety')) part.hidden = home ? sessionStorage.getItem('uclrcde-safe') === '1' : true;
    else part.hidden = !home;
  }
  scrollTo(0, 0);
}
document.querySelectorAll('.back-home').forEach(b =>
  b.addEventListener('click', () => { showScreen('home'); refreshHome(); }));

let currentCase = sessionStorage.getItem('workspaceMatter') || '';
let draftHome = null;
async function refreshHome() {
  if (!unlocked) return;
  el('home').hidden = false;
  try {
    const state = await wsCall({ op: 'home_state', ...(currentCase ? { case_id: currentCase } : {}) });
    if (!currentCase && state.cases.length) {
      currentCase = state.cases[0].case_id;
      return refreshHome();
    }
    const has = Boolean(currentCase && state.cases.some(c => c.case_id === currentCase));
    el('home-doors').hidden = has;
    el('home-case').hidden = !has;
    if (has) {
      const stop = state.next_stop;
      el('home-next').textContent = stop
        ? 'Your next step: ' + stop.title + '.'
        : 'Nothing is waiting. Your stops are on the map.';
      el('home-next-date').textContent =
        draftHome && draftHome.case_id === currentCase && draftHome.reply_date
          ? 'Your reply date: ' + draftHome.reply_date + '. The engine counted it from the day you were handed the papers. Check the court\u2019s own rule.'
          : '';
      const law = await wsCall({ op: 'law_status' });
      el('home-law').textContent = law.warning ||
        ('The law in this app was last compared with BC Laws on ' + law.last_compared + '.');
    }
  } catch (e) { /* the home screen stays as it is; the doors still work */ }
}

/* --- the map screen: every stop, its rule, its guide, its person --- */
async function renderStop(highlightId) {
  showScreen('stop');
  const box = el('stop-body');
  box.replaceChildren();
  if (!currentCase) {
    box.append(Object.assign(document.createElement('p'),
      { textContent: 'Start a case first, and its map will be here.' }));
    return;
  }
  const state = await wsCall({ op: 'home_state', case_id: currentCase });
  const map = await wsCall({ op: 'map_open', case_id: currentCase });
  if (draftHome && draftHome.case_id === currentCase && draftHome.reply_date) {
    box.append(Object.assign(document.createElement('p'),
      { textContent: 'Your reply date: ' + draftHome.reply_date + '. The engine counted it from the day you were handed the papers. Check the court\u2019s own rule.' }));
  }
  let needsRoute = false;
  for (const stop of map.stops) {
    const div = document.createElement('div');
    const head = document.createElement('h3');
    head.textContent = (highlightId === stop.id ? 'You are here: ' : '') + stop.title;
    div.append(head);
    div.append(Object.assign(document.createElement('p'), { textContent: stop.what || '' }));
    if (stop.rule) {
      div.append(Object.assign(document.createElement('p'),
        { textContent: 'The rule at this stop: ' + stop.rule.name + '.' }));
    } else {
      needsRoute = true;
      div.append(Object.assign(document.createElement('p'),
        { textContent: 'No rule is recorded for this stop yet.' }));
    }
    if (stop.guide) div.append(Object.assign(document.createElement('p'),
      { textContent: 'A guide for this stop: ' + stop.guide.name + '.' }));
    if (stop.person) div.append(Object.assign(document.createElement('p'),
      { textContent: 'A person to call: ' + stop.person.name + (stop.person.phone ? ', ' + stop.person.phone : '') + '.' }));
    if (stop.check_it_yourself && !stop.check_it_yourself.ticked_on) {
      const tick = document.createElement('button');
      tick.className = 'btn o'; tick.type = 'button'; tick.textContent = 'Check it yourself';
      tick.addEventListener('click', async () => {
        await wsCall({ op: 'map_check', case_id: currentCase, stop_id: stop.id });
        renderStop(highlightId);
      });
      div.append(tick);
    }
    box.append(div);
  }
  if (needsRoute) {
    const load = document.createElement('button');
    load.className = 'btn'; load.type = 'button'; load.textContent = 'Load the route';
    load.addEventListener('click', async () => {
      await wsCall({ op: 'first_route_load', case_id: currentCase });
      renderStop(highlightId);
    });
    box.append(load);
  }
  for (const lessonId of state.lessons) {
    const open = document.createElement('button');
    open.className = 'btn o'; open.type = 'button'; open.textContent = 'Read a lesson in this case';
    open.addEventListener('click', async () => {
      const lesson = await wsCall({ op: 'teacher_open', case_id: currentCase, lesson_doc_id: lessonId });
      const out = document.createElement('div');
      out.append(Object.assign(document.createElement('p'),
        { textContent: 'Lesson: ' + (lesson.status || 'opened') + '. ' + ((lesson.steps || []).map(s => s.say || s.text || '').join(' ')) }));
      box.append(out);
    });
    box.append(open);
  }
}

/* --- the library screen: all 101 places --- */
const KIND_WORDS = { COURT: 'Courts', PEOPLE: 'People to call', GUIDE: 'Guides', LIBRARY: 'Libraries', LAW: 'The law', FORM: 'Forms', GROUP: 'Groups', AI: 'Computer helpers', APP: 'Apps' };
async function renderLibrary() {
  showScreen('library');
  const box = el('library-body');
  box.replaceChildren();
  const result = await wsCall({ op: 'library_list' });
  let lastKind = '';
  for (const entry of result.entries) {
    if (entry.kind !== lastKind) {
      lastKind = entry.kind;
      box.append(Object.assign(document.createElement('h3'),
        { textContent: KIND_WORDS[entry.kind] || 'More places' }));
    }
    const div = document.createElement('div');
    div.append(Object.assign(document.createElement('p'),
      { textContent: entry.name + (entry.phone ? ' — call ' + entry.phone : '') }));
    if (entry.note) div.append(Object.assign(document.createElement('p'), { textContent: entry.note }));
    box.append(div);
  }
}

/* --- the everything-else screen: every operation, its way in or why not --- */
async function renderMore() {
  showScreen('more');
  const box = el('more-body');
  box.replaceChildren();
  const add = (label, fn) => {
    const b = document.createElement('button');
    b.className = 'btn o'; b.type = 'button'; b.textContent = label;
    b.addEventListener('click', fn); box.append(b);
  };
  add('Your case file', () => showScreen('casefile'));
  add('The practice paper', () => showScreen('practice'));
  add('Try to fool it', () => showScreen('foolit'));
  add('The library of places that can help', () => renderLibrary());
  add('The map', () => renderStop(null));
  const result = await wsCall({ op: 'ops_list' });
  for (const entry of result.ops) {
    const p = document.createElement('p');
    const name = entry.name.replace(/_/g, ' ');
    p.textContent = entry.way_in
      ? name + ' — ' + entry.where
      : name + ' — no way in yet. ' + entry.reason;
    box.append(p);
  }
}

/* --- Collect as a short list --- */
let collectBlocks = [];
function collectList() {
  const section = el('Collect');
  if (!section || section.dataset.listed) return;
  section.dataset.listed = '1';
  const tail = [];
  let node = el('papers') ? el('papers').nextSibling : null;
  while (node) { const next = node.nextSibling; if (node.nodeType === 1) tail.push(node); node = next; }
  if (tail.length) {
    const wrap = document.createElement('div');
    wrap.id = 'notesbox';
    const h = document.createElement('h2'); h.textContent = 'Tell us anything';
    wrap.append(h);
    tail.forEach(n => wrap.append(n));
    section.append(wrap);
  }
  collectBlocks = [...section.querySelectorAll(':scope > div[id], :scope > form[id]')];
  const list = document.createElement('div');
  list.id = 'collect-list';
  for (const block of collectBlocks) {
    const h = block.querySelector('h2');
    const b = document.createElement('button');
    b.className = 'btn o'; b.type = 'button';
    b.textContent = h ? h.textContent : 'One of the tools';
    b.addEventListener('click', () => openBlock(block.id));
    list.append(b);
    const back = document.createElement('button');
    back.className = 'btn o'; back.type = 'button'; back.textContent = 'Back to the list';
    back.addEventListener('click', () => openBlock(null));
    block.prepend(back);
    block.hidden = true;
  }
  section.insertBefore(list, section.children[1] || null);
}
function openBlock(id) {
  for (const block of collectBlocks) block.hidden = block.id !== id;
}
function openApp(blockId) {
  showScreen('app');
  collectList();
  openBlock(blockId || 'askbox');
}

/* --- the court-papers questions, one at a time --- */
const intake = { answers: {}, step: 0 };
function intakeSay(html) { el('intake-body').replaceChildren(html); }
function intakeButton(label, fn, primary) {
  const b = document.createElement('button');
  b.className = primary ? 'btn' : 'btn o'; b.type = 'button'; b.textContent = label;
  b.addEventListener('click', fn);
  return b;
}
function startIntake() {
  intake.answers = {}; intake.step = 0;
  const div = document.createElement('div');
  div.append(Object.assign(document.createElement('p'),
    { textContent: 'Is anyone in danger right now, or could a child be taken away? If it is happening now, call 911. VictimLinkBC: call or text 1-800-563-0808, any time.' }));
  div.append(intakeButton('We\u2019re safe. Keep going', () => { intake.answers.danger = 'no'; intakePapers(); }, true));
  div.append(intakeButton('Someone could be hurt', () => { intake.answers.danger = 'yes'; intakePapers(); }));
  intakeSay(div);
}
function intakePapers() {
  const div = document.createElement('div');
  div.append(Object.assign(document.createElement('p'),
    { textContent: 'Have you been handed court papers, or are you the one starting?' }));
  div.append(intakeButton('I was handed papers', () => { intake.answers.papers = 'served'; intakeServedOn(); }, true));
  div.append(intakeButton('I\u2019m starting', () => { intake.answers.papers = 'starting'; intakeAbout(); }));
  intakeSay(div);
}
function intakeServedOn() {
  const div = document.createElement('div');
  div.append(Object.assign(document.createElement('p'),
    { textContent: 'When were you handed the papers?' }));
  const date = document.createElement('input');
  date.type = 'date'; date.id = 'intake-served-on';
  date.value = new Date().toLocaleDateString('en-CA');
  div.append(date);
  div.append(intakeButton('Next', () => {
    intake.answers.served_on = date.value; intakeAbout();
  }, true));
  intakeSay(div);
}
function intakeAbout() {
  const div = document.createElement('div');
  div.append(Object.assign(document.createElement('p'),
    { textContent: 'In your own words: what is it about, and which court registry is it in?' }));
  const about = document.createElement('input');
  about.id = 'intake-about'; about.maxLength = 300; about.placeholder = 'What is it about?';
  const registry = document.createElement('input');
  registry.id = 'intake-registry'; registry.maxLength = 120; registry.placeholder = 'Court registry (for example: Burnaby)';
  div.append(about, registry);
  div.append(intakeButton('Next', () => {
    intake.answers.about = about.value; intake.answers.registry = registry.value; intakeHasDate();
  }, true));
  intakeSay(div);
}
function intakeHasDate() {
  const div = document.createElement('div');
  div.append(Object.assign(document.createElement('p'),
    { textContent: 'Has the court given you a date yet?' }));
  div.append(intakeButton('Yes', () => { intake.answers.has_date = 'yes'; intakeFinish(); }, true));
  div.append(intakeButton('No', () => { intake.answers.has_date = 'no'; intakeFinish(); }));
  intakeSay(div);
}
async function intakeFinish() {
  const div = document.createElement('div');
  div.append(Object.assign(document.createElement('p'), { textContent: 'Putting your case together\u2026' }));
  intakeSay(div);
  try {
    if (!currentCase) {
      currentCase = 'case-' + Date.now();
      await wsCall({ op: 'law_start', case_id: currentCase, title: 'My family case' });
      sessionStorage.setItem('workspaceMatter', currentCase);
    }
    const place = await wsCall({ op: 'route_intake', answers: intake.answers });
    let replyDate = null;
    if (intake.answers.papers === 'served' && intake.answers.served_on) {
      const counted = await wsCall({ op: 'deadline', rule: 'pcfr-reply-30', date: intake.answers.served_on, jurisdiction: 'BC' });
      if (counted && counted.date) replyDate = counted.date;
    }
    draftHome = { case_id: currentCase, reply_date: replyDate };
    saveDraft();
    renderStop(place.first_stop);
  } catch (e) {
    const out = document.createElement('div');
    out.append(Object.assign(document.createElement('p'), { textContent: e.message }));
    intakeSay(out);
  }
}

/* --- doors --- */
el('door-papers').addEventListener('click', () => { showScreen('intake'); startIntake(); });
el('door-start').addEventListener('click', async () => {
  if (currentCase) { renderStop(null); return; }
  currentCase = 'case-' + Date.now();
  await wsCall({ op: 'law_start', case_id: currentCase, title: 'My family case' });
  sessionStorage.setItem('workspaceMatter', currentCase);
  renderStop(null);
});
el('door-look').addEventListener('click', () => renderLibrary());
el('door-practice').addEventListener('click', () => showScreen('practice'));
el('door-more').addEventListener('click', () => renderMore());
el('home-more').addEventListener('click', () => renderMore());
el('home-add-paper').addEventListener('click', () => openApp('papers'));
el('home-ask').addEventListener('click', () => openApp('askbox'));
el('home-map').addEventListener('click', () => renderStop(null));

/* --- typed words stay: a sealed draft behind the case passphrase --- */
let draftFields = {};
let draftTimer = null;
const sentFields = {};
async function saveDraft() {
  if (!unlocked || !pass) return;
  const fields = { ...draftFields };
  document.querySelectorAll('main input, main textarea, #screen-intake input, #screen-intake textarea').forEach(f => {
    if (!f.id || ['password', 'file', 'checkbox', 'radio'].includes(f.type)) return;
    if (sentFields[f.id] === f.value) { delete fields[f.id]; return; }
    if (f.value) fields[f.id] = f.value; else delete fields[f.id];
  });
  if (draftHome) fields.__home = JSON.stringify(draftHome);
  try {
    const sealed = await sealCase(new TextEncoder().encode(JSON.stringify(fields)), pass);
    let binary = '';
    for (const byte of sealed) binary += String.fromCharCode(byte);
    localStorage.setItem('uclrcde-draft', btoa(binary));
    draftFields = fields;
  } catch (e) {
    if (/quota/i.test(String(e && e.message))) {
      el('saved').textContent = "There's no room left on this phone. Save your case file first, then make room.";
    }
  }
}
async function restoreDraft() {
  const raw = localStorage.getItem('uclrcde-draft');
  if (!raw) return;
  try {
    const sealed = Uint8Array.from(atob(raw), ch => ch.charCodeAt(0));
    const bytes = await openCase(sealed, pass);
    const fields = JSON.parse(new TextDecoder().decode(bytes));
    draftFields = fields;
    if (fields.__home) { try { draftHome = JSON.parse(fields.__home); } catch (e) { /* a bad record is left out */ } }
    for (const [id, value] of Object.entries(fields)) {
      if (id === '__home') continue;
      const f = el(id);
      if (f && !f.value) f.value = value;
    }
  } catch (e) { /* a draft that does not open is left alone */ }
}
document.addEventListener('input', event => {
  if (!event.target.matches || !event.target.matches('input, textarea')) return;
  const f = event.target;
  if (f.id && sentFields[f.id] !== undefined && sentFields[f.id] !== f.value) delete sentFields[f.id];
  clearTimeout(draftTimer);
  draftTimer = setTimeout(saveDraft, 400);
});
new MutationObserver(() => {
  const q = el('home-q');
  if (q && draftFields['home-q']) {
    sentFields['home-q'] = q.value;
    delete draftFields['home-q'];
    saveDraft();
  }
}).observe(el('home-answers'), { childList: true });

/* --- first run: home is the first screen --- */
showScreen('home');
const readyPoll = setInterval(() => {
  if (unlocked) {
    clearInterval(readyPoll);
    restoreDraft().then(() => refreshHome());
  }
}, 300);
