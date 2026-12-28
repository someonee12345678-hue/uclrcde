// The screens ask "/api/legal/..." exactly as they do in Termux. Here the engine answers from a worker on this device. There is no server.
// Loaded before app2.js (apccs #625). Two additions to the bridge as
// designed: window.__enginePost sends the worker a control message
// (the lock, the case file), and every worker message is also handed
// to window.__onEngineMessage, which the page's own script sets.
const engine = new Worker('worker.js', { type: 'module' }), waiting = new Map(), realFetch = window.fetch.bind(window); let asked = 0;
window.__enginePost = m => engine.postMessage(m);
engine.onmessage = m => { if (window.__onEngineMessage) window.__onEngineMessage(m.data);
  if (m.data.stopped) { document.body.prepend(Object.assign(document.createElement('p'), { textContent: 'The engine could not start: ' + m.data.stopped, role: 'alert' })); return; }
  const done = waiting.get(m.data.id); if (done) { if (m.data.status >= 400) console.error('engine said', m.data.status, typeof m.data.body === 'string' ? m.data.body : new TextDecoder().decode(m.data.body).slice(-220)); waiting.delete(m.data.id); done(new Response(m.data.body, { status: m.data.status, headers: m.data.headers })); } };
engine.onerror = e => document.body.prepend(Object.assign(document.createElement('p'), { textContent: 'The engine could not start: ' + (e.message || 'unknown'), role: 'alert' }));
window.fetch = async (url, o = {}) => {
  const at = new URL(url, location.href), i = at.pathname.indexOf('/api/legal/');
  if (at.origin !== location.origin || i < 0) return realFetch(url, o);
  const body = o.body instanceof Blob ? new Uint8Array(await o.body.arrayBuffer()) : o.body, id = ++asked;
  return new Promise(done => { waiting.set(id, done); engine.postMessage({ id, method: o.method || 'GET', path: at.pathname.slice(i) + at.search, headers: Object.fromEntries(new Headers(o.headers || {})), body }); });
};
