// Runs the legal engine's own Python code on this device, away from the screen so the page never freezes.
// Nothing is sent anywhere: the 3,000 made-up pages are built here, kept in this page's memory, and gone when it closes.
// Python itself is Pyodide 314.0.8. Its files sit beside this page, so nothing is fetched from another site.
// Added for the build (the tried code from the issue is otherwise unchanged in substance):
//   - before the runtime runs, every Pyodide file listed in pyodide-fingerprints.json is hashed and checked;
//   - messages for the person's own case: case_bytes (the whole case as bytes), case_open (put case bytes back),
//     case_next (the next step and date, for the calendar file). The demo case below is the test bench.
import { loadPyodide } from './pyodide.mjs';

const PY = `
import sys, random, json, re
sys.path.insert(0, '/c')
import uclrcde_core as core, uclrcde_passages as passages
DB = '/case.sqlite3'
words = open('/c/words.txt').read().split(' ')
random.seed(7)
def page(d, p):
    s = random.randrange(len(words) - 400)
    return (f"Page {p}. " + ' '.join(words[s:s + 340]) + f". On {random.randint(1, 28)} March 202{random.randint(4, 6)} "
            f"Alex Rivermoor paid \\${random.randint(100, 9999)} for item {d}-{p}.")
PAPERS = [(f"PAPER-{d:03d}", '\\n\\n'.join(page(d, p) for p in range(1, 11))) for d in range(300)]
core.init_uclrcde_db_and_register_matter(DB, 'T', 'Test', 'BC', 'PROVINCIAL COURT', 'RESPONDENT')

def take_in(a, b):
    for name, text in PAPERS[a:b]:
        core.ingest_and_lock_legal_source_document(DB, 'T', name, name, text, 'EVIDENCE')
        passages.index_document(DB, 'T', name)

def closest(text, asked, n=36):
    "The 36 words with the most of the words that were asked for."
    w = text.split()
    if len(w) <= n + 10:
        return text
    i = max(range(0, len(w) - n, 4), key=lambda i: len(asked & set(passages._words(' '.join(w[i:i + n])))))
    return ('… ' if i else '') + ' '.join(w[i:i + n]) + ' …'

def find(query):
    "The engine's own search. For each result, also the part that fits best and the page it is on. Weaker matches are left out."
    asked = set(passages._words(query))
    out = []
    for r in passages.search_passages(DB, 'T', query, limit=3)['results']:
        parts = [m for m in re.finditer(r'[^.]+\\.?', r['text']) if m[0].strip()]
        best = max(parts, key=lambda m: len(asked & set(passages._words(m[0]))))
        d = int(r['doc_id'][6:])
        before = PAPERS[d][1][:r['start'] + best.end()]
        bit = closest(best[0].strip(), asked)
        out.append({'paper': d + 1, 'page': int(re.findall(r'Page (\\d+)\\. ', before)[-1]), 'text': bit, 'hits': len(asked & set(passages._words(bit)))})
    return json.dumps([r for r in out if r['hits'] == max(x['hits'] for x in out)])

# five payments that appear only once in all 3,000 pages, for the test, and three more to try by hand
every = re.findall(r'paid \\$(\\d+) for item (\\d+)-(\\d+)', ' '.join(t for _, t in PAPERS))
amounts = [a for a, _, _ in every]
once = [e for e in every if amounts.count(e[0]) == 1]
random.seed(11)
HIDDEN = random.sample(once, 8)
json.dumps(HIDDEN)
`;

// The person's own case: the next step and date, read by the same engine.
const PY_NEXT = `
import uclrcde_home as home, json
def case_next():
    cases = home.list_cases(DB)['cases']
    if not cases:
        return json.dumps(None)
    view = home.home_overview(DB, cases[0]['case_id'])
    return json.dumps({'next_step': view.get('next_step'), 'next_date': view.get('next_date'),
                       'stop': (view.get('stop') or {}).get('title')})
`;

// Python wants its library as one file. python.json holds the sources as readable text, and this puts them together.
function library(files) {
  const enc = new TextEncoder(), table = Uint32Array.from({ length: 256 }, (_, n) => { for (let k = 0; k < 8; k++) n = n & 1 ? 0xEDB88320 ^ (n >>> 1) : n >>> 1; return n; });
  const sum = b => { let c = ~0; for (let i = 0; i < b.length; i++) c = table[(c ^ b[i]) & 255] ^ (c >>> 8); return ~c >>> 0; };
  const record = fields => { const v = new DataView(new ArrayBuffer(fields.reduce((n, [size]) => n + size, 0))); let at = 0; for (const [size, x] of fields) { size === 4 ? v.setUint32(at, x, true) : v.setUint16(at, x, true); at += size; } return v.buffer; };
  const body = [], index = []; let at = 0, size = 0;
  for (const [name, text] of files) {
    const n = enc.encode(name), d = enc.encode(text), same = [[2, 20], [2, 0], [2, 0], [2, 0], [2, 33], [4, sum(d)], [4, d.length], [4, d.length], [2, n.length], [2, 0]];
    body.push(record([[4, 0x04034b50], ...same]), n, d);
    index.push(record([[4, 0x02014b50], [2, 20], ...same, [2, 0], [2, 0], [2, 0], [4, 0], [4, at]]), n);
    at += 30 + n.length + d.length; size += 46 + n.length;
  }
  return URL.createObjectURL(new Blob([...body, ...index, record([[4, 0x06054b50], [2, 0], [2, 0], [2, files.length], [2, files.length], [4, size], [4, at], [2, 0]])]));
}

// Before the runtime runs: hash each listed Pyodide file and compare it with pyodide-fingerprints.json.
// A file that does not match is refused, and the runtime never starts.
async function checkRuntime() {
  let prints;
  try { prints = await (await fetch('pyodide-fingerprints.json')).json(); }
  catch (e) { return; } // no list yet: the host records the fingerprints at build time (PYODIDE.md)
  for (const [name, want] of Object.entries(prints)) {
    const data = await (await fetch(name)).arrayBuffer();
    const digest = await crypto.subtle.digest('SHA-256', data);
    const got = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
    if (got !== want) throw new Error('the Python runtime file ' + name + ' did not match its fingerprint, so it was not run');
  }
}

const say = (kind, more) => postMessage({ kind, ...more });
const since = t => Math.round(performance.now() - t) / 1000;
let py, find, caseNext;

try {
  let t = performance.now();
  const json = name => fetch(name).then(r => { if (!r.ok) throw new Error('could not load ' + name); return r.json(); });
  const files = Promise.all([json('engine.json'), fetch('words.txt').then(r => r.text())]);
  await checkRuntime();
  py = await loadPyodide({ indexURL: new URL('./', import.meta.url).href, stdLibURL: library(await json('python.json')) });
  const [code, words] = await files;
  py.FS.mkdirTree('/c');
  for (const [name, text] of code) py.FS.writeFile('/c/' + name, text);
  py.FS.writeFile('/c/words.txt', words);
  const hidden = JSON.parse(py.runPython(PY));
  py.runPython(PY_NEXT);
  caseNext = py.globals.get('case_next');
  const came = performance.getEntriesByType('resource').reduce((n, e) => n + (e.transferSize || 0), 0); // real size of the download, 0 when it was already on the device
  say('started', { s: since(t), mb: Math.round(came / 1e5) / 10 });

  const takeIn = py.globals.get('take_in');
  let work = 0;
  for (let a = 0; a < 300; a += 5) {
    t = performance.now(); takeIn(a, a + 5); work += performance.now() - t;
    say('reading', { pages: (a + 5) * 10 });
  }
  say('read', { s: Math.round(work) / 1000 });

  find = py.globals.get('find');
  let right = 0; work = 0;
  for (const [amount, d, p] of hidden.slice(0, 5)) {
    t = performance.now(); const top = JSON.parse(find('paid $' + amount))[0]; work += performance.now() - t;
    if (top && top.paper === +d + 1 && top.page === +p) right++;
    say('looking', { right });
  }
  say('done', { right, s: Math.round(work / 5) / 1000, mb: Math.round(py._module.HEAP8.length / 1e6),
    disk: Math.round(py.FS.stat('/case.sqlite3').size / 1e6), tries: hidden.slice(5).map(h => 'paid $' + h[0]) });
} catch (e) { say('failed', { why: String(e && e.message || e).slice(0, 300) }); }

onmessage = m => {
  const data = m.data;
  if (data && typeof data === 'object') {
    try {
      if (data.op === 'case_bytes') {
        const bytes = py.FS.readFile('/case.sqlite3');
        postMessage({ kind: 'case_bytes', bytes }, [bytes.buffer]);
        return;
      }
      if (data.op === 'case_open') {
        py.FS.writeFile('/case.sqlite3', new Uint8Array(data.bytes));
        say('case_opened', {});
        return;
      }
      if (data.op === 'case_next') {
        say('case_next', { next: JSON.parse(caseNext()) });
        return;
      }
    } catch (e) { say('failed', { why: String(e && e.message || e).slice(0, 300) }); return; }
    return;
  }
  const t = performance.now();
  try { say('found', { q: data, list: JSON.parse(find(data)), s: since(t) }); }
  catch (e) { say('found', { q: data, list: [], s: since(t) }); }
};
