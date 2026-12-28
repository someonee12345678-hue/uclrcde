// The whole legal engine, on this device. It answers the same requests as the Termux edition, with the same Python, through the same one function.
// apccs #625: the engine starts locked. The page holds the passphrase
// and the sealed case; this worker holds the working copy in memory
// only, and hands the page the case bytes after every change — the
// page seals and stores them, and says so back, before the answer
// goes out (save before answering). Nothing readable is stored here.
import { loadPyodide } from './pyodide.mjs';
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


const PY = `
import sys, os, json
sys.path.insert(0, '/app/code')
import uclrcde_ui as ui, uclrcde_core as core
DB = '/ws/uclrcde.sqlite3'
config = {'db_path': DB, 'ui_dir': '/app/ui', 'port': 8530}
handlers = ui.build_screen_handlers()
def answer(method, path, headers, body):
    headers = dict(headers.to_py()); headers['host'] = '127.0.0.1:8530'
    if hasattr(body, 'to_py'): body = bytes(body.to_py())
    elif body is None: body = b''
    else: body = str(body).encode()
    r = ui.handle_legal_request(config, {'method': method, 'path': path, 'headers': headers, 'body': body, 'client_ip': '127.0.0.1'}, handlers)
    b = r['body'] if isinstance(r['body'], bytes) else str(r['body']).encode()
    return [r['http_status'], json.dumps(r['headers']), b]
def settle():
    import sqlite3
    if os.path.exists(DB):
        conn = sqlite3.connect(DB)
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        conn.close()
`;

const DB = '/ws/uclrcde.sqlite3';
const queue = []; const savers = new Map(); let answer, py, unlocked = false, first = null;
const ready = new Promise(ok => first = ok);
onmessage = m => {
  const d = m.data;
  if (d && d.control === 'stored') { const done = savers.get(d.for); if (done) { savers.delete(d.for); done(); } return; }
  if (d && d.control === 'load') { begin(d.bytes); return; }
  if (d && d.control === 'fresh') { begin(null); return; }
  if (d && d.control === 'export') { settleDb(); postMessage({ exported: unlocked ? py.FS.readFile(DB) : null }); return; }
  if (d && d.control === 'import') { py.FS.writeFile(DB, d.bytes); postMessage({ imported: true }); return; }
  if (d && d.control === 'wipe') { for (const p of files('/ws')) py.FS.unlink(p); postMessage({ wiped: true }); return; }
  queue.push(d); if (answer && unlocked) work();
};
const files = (d, out = []) => { for (const n of py.FS.readdir(d)) if (n !== '.' && n !== '..') { const p = d + '/' + n; py.FS.isDir(py.FS.stat(p).mode) ? files(p, out) : out.push(p); } return out; };
function settleDb() { try { py.runPython('settle()'); } catch (e) { /* no database yet */ } }
async function begin(bytes) {
  await ready;
  if (bytes) py.FS.writeFile(DB, bytes);
  py.runPython("getattr(ui,'_b25b_load_bc_court_days',lambda d:None)(DB)");
  unlocked = true;
  postMessage({ ready: true });
  work();
}
let busy = false;
async function work() { if (busy) return; busy = true; while (queue.length) { const q = queue.shift(); try { const r = answer(q.method, q.path, q.headers, q.body ?? null), [status, headers, body] = r.toJs(); r.destroy(); if (q.method === 'POST' && status < 400) { settleDb(); await new Promise(done => { savers.set(q.id, done); postMessage({ saved: py.FS.readFile(DB), for: q.id }); }); } postMessage({ id: q.id, status, headers: JSON.parse(headers), body }); } catch (e) { postMessage({ id: q.id, status: 500, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason: String(e).slice(-300) }) }); } } busy = false; }
try {
  const json = n => fetch(n).then(r => { if (!r.ok) throw new Error('missing ' + n); return r.json(); });
  const prints = await json('pyodide-fingerprints.json');
  for (const name of ['pyodide.mjs', 'pyodide.asm.mjs', 'pyodide.asm.wasm', 'pyodide-lock.json']) {
    const r = await fetch(name); if (!r.ok) throw new Error('missing ' + name);
    const digest = await crypto.subtle.digest('SHA-256', await r.arrayBuffer());
    const hex = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
    if (prints[name] && prints[name] !== hex) throw new Error(name + ' did not match its fingerprint, so it was refused.');
  }
  const version = await json('version.json');
  const partNames = version.python_parts || ['python.json'];
  const [eng, uiFiles, ...libParts] = await Promise.all([json('engine.json'), json('ui.json'), ...partNames.map(n => json(n))]);
  const lib = libParts.flat();
  py = await loadPyodide({ indexURL: new URL('./', import.meta.url).href, stdLibURL: library(lib) });
  for (const [name, text] of eng) { const p = '/app/code/' + name; py.FS.mkdirTree(p.slice(0, p.lastIndexOf('/'))); py.FS.writeFile(p, text); }
  for (const [name, text] of uiFiles) { const p = '/app/' + name; py.FS.mkdirTree(p.slice(0, p.lastIndexOf('/'))); py.FS.writeFile(p, text); }
  py.FS.mkdirTree('/ws'); py.FS.chmod('/ws', 0o700);
  py.runPython(PY); answer = py.globals.get('answer'); first();
} catch (e) { postMessage({ stopped: String(e && e.message || e).slice(-400) }); }
