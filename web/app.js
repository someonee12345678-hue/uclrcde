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
    'built ' + v.built + ', engine fingerprint ' + v.engine_fingerprint.slice(0, 12) +
    ' (' + v.engine_files + ' engine files, ' + v.python_files + ' library files)';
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
  localStorage.setItem('uclrcde-last-saved', when);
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
  el('practice').scrollIntoView();
});
document.querySelector('[data-v="ask"]').addEventListener('click', () => {
  document.querySelector('main').scrollIntoView();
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
  setTimeout(() => location.reload(), 800);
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
