// The page's own glue for the on-device edition (apccs #618).
// Everything runs here, on this device. After the first visit the
// service worker keeps the page's files, so it works with no internet.
// The case is kept in this browser's own storage (IndexedDB) after
// every change the worker reports, and the page asks the browser to
// keep that storage for good. The page always says when the case was
// last saved, and where.
'use strict';

const el = id => document.getElementById(id);
const progress = line => { el('progress').textContent += line + '\n'; };
let worker = null;
let pendingSave = null;

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js').catch(() => {});
}

fetch('version.json').then(r => r.json()).then(v => {
  el('version').textContent =
    'built ' + v.built + ', engine fingerprint ' + v.engine_fingerprint.slice(0, 12) +
    ' (' + v.engine_files + ' engine files, ' + v.python_files + ' library files)';
}).catch(() => { el('version').textContent = 'unknown (version.json missing)'; });

// Safari on an iPhone erases a site's storage after seven days without
// a visit, unless the page was added to the Home Screen.
const isIPhone = /iphone|ipad|ipod/i.test(navigator.userAgent);
const isStandalone = window.navigator.standalone === true ||
  window.matchMedia('(display-mode: standalone)').matches;
if (isIPhone && !isStandalone) el('iphone').hidden = false;

function idb() {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('uclrcde-web', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('case');
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
}

async function storeCase(bytes) {
  const db = await idb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction('case', 'readwrite');
    tx.objectStore('case').put(bytes, 'current');
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  const when = new Date().toLocaleString();
  localStorage.setItem('uclrcde-last-saved', when);
  el('saved').textContent = 'Your case was last saved: ' + when +
    ', in this browser\u2019s storage on this device.';
}

async function storedCase() {
  const db = await idb();
  return new Promise(resolve => {
    const get = db.transaction('case').objectStore('case').get('current');
    get.onsuccess = () => resolve(get.result || null);
    get.onerror = () => resolve(null);
  });
}

if (navigator.storage && navigator.storage.persist) {
  navigator.storage.persist().catch(() => {});
}
const lastSaved = localStorage.getItem('uclrcde-last-saved');
if (lastSaved) {
  el('saved').textContent = 'Your case was last saved: ' + lastSaved +
    ', in this browser\u2019s storage on this device.';
}

el('start').addEventListener('click', () => {
  el('start').disabled = true;
  worker = new Worker('worker.js', { type: 'module' });
  worker.onmessage = async m => {
    const d = m.data;
    if (d.kind === 'started') progress('Engine ready in ' + d.s + 's. Download on this visit: ' + d.mb + ' MB.');
    if (d.kind === 'reading') progress('Reading papers: ' + d.pages + ' of 3,000…');
    if (d.kind === 'read') progress('All 3,000 pages in, in ' + d.s + 's.');
    if (d.kind === 'looking') progress('Test searches right so far: ' + d.right + ' of 5.');
    if (d.kind === 'done') {
      progress('Test searches: ' + d.right + ' of 5 right, about ' + d.s + 's each. Memory ' + d.mb + ' MB, case ' + d.disk + ' MB.');
      progress('Try by hand: ' + (d.tries || []).join(', '));
      el('search').disabled = false;
      el('save').disabled = false;
      el('ics').disabled = false;
      worker.postMessage({ op: 'case_bytes' });
    }
    if (d.kind === 'found') {
      el('found').textContent = d.list.length
        ? d.list.map(r => 'Paper ' + r.paper + ', page ' + r.page + ': ' + r.text).join('\n')
        : 'Nothing strong enough to show.';
      progress('Search took ' + d.s + 's.');
    }
    if (d.kind === 'case_bytes') {
      const bytes = new Uint8Array(d.bytes);
      if (pendingSave) {
        const save = pendingSave;
        pendingSave = null;
        save(bytes);
      }
      storeCase(bytes).catch(() => {});
    }
    if (d.kind === 'case_opened') {
      el('caseout').textContent = 'Your case is open.';
      worker.postMessage({ op: 'case_bytes' });
    }
    if (d.kind === 'case_next') {
      const next = d.next;
      if (!next || !next.next_date) {
        el('caseout').textContent = 'No next date is recorded yet.';
        return;
      }
      const day = String(next.next_date).replace(/-/g, '');
      const ics = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'BEGIN:VEVENT',
        'UID:uclrcde-' + day + '@this-device', 'DTSTART;VALUE=DATE:' + day,
        'SUMMARY:' + (next.next_step || next.stop || 'Next court step'),
        'END:VEVENT', 'END:VCALENDAR'].join('\r\n');
      download(new Blob([ics], { type: 'text/calendar' }), 'next-court-date.ics');
    }
    if (d.kind === 'failed') progress('Stopped: ' + d.why);
  };
});

function download(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

el('search').addEventListener('click', () => {
  if (worker) worker.postMessage(el('q').value);
});

el('save').addEventListener('click', () => {
  if (!worker) return;
  const pass = el('pass').value;
  if (!pass) { el('caseout').textContent = 'Type a passphrase first.'; return; }
  pendingSave = async bytes => {
    const sealed = await sealCase(bytes, pass);
    el('pass').value = '';
    download(new Blob([sealed], { type: 'application/json' }), 'my-case.uclrcde');
    el('caseout').textContent = 'Saved. Keep the file somewhere safe — it is your backup.';
  };
  worker.postMessage({ op: 'case_bytes' });
});

el('open').addEventListener('change', async () => {
  const file = el('open').files[0];
  const pass = el('pass').value;
  if (!file || !worker) return;
  if (!pass) { el('caseout').textContent = 'Type the passphrase first.'; return; }
  try {
    const bytes = await openCase(new Uint8Array(await file.arrayBuffer()), pass);
    el('pass').value = '';
    worker.postMessage({ op: 'case_open', bytes: bytes.buffer }, [bytes.buffer]);
  } catch (e) {
    el('caseout').textContent = e.message;
  }
});

el('delete').addEventListener('click', async () => {
  const db = await idb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction('case', 'readwrite');
    tx.objectStore('case').clear();
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  localStorage.removeItem('uclrcde-last-saved');
  el('saved').textContent = 'Your case was last saved: never yet, on this device.';
  el('caseout').textContent = 'Deleted. The case is gone from this browser\u2019s storage. A case file you saved somewhere else is not touched.';
});

el('ics').addEventListener('click', () => {
  if (worker) worker.postMessage({ op: 'case_next' });
});

storedCase().then(bytes => {
  if (bytes) progress('A saved case is in this browser\u2019s storage. Start the engine, then it can be reopened from your case file, or ask to have it loaded.');
}).catch(() => {});
