// Plain words and one press at a time (apccs #627).
// Loaded before the app's screens on both pages. Two jobs:
// 1. No codes in front of people. Answers from the engine pass
//    through here: an answer that is not data at all (a web page, or
//    half an answer) becomes "That didn't arrive. Try again.", and
//    an error that starts with a code, or names "None", is turned
//    into plain words that say what is missing and what to do first.
// 2. One press, one job. While the answer to a press is still
//    coming, every button is off, so three quick presses on "Start a
//    practice case" make one case, not two.
'use strict';
(function () {
  const PLAIN = {
    PE_UNKNOWN_MAP: 'There is no map for this case yet. Load the route first: start from the beginning of your case.',
    PE_NO_MAP: 'There is no map for this case yet. Load the route first: start from the beginning of your case.',
  };
  function plainReason(text) {
    const s = String(text == null ? '' : text);
    if (/quota/i.test(s)) return "There's no room left on this phone. Save your case file first, then make room.";
    if (/unexpected token|not valid json|json\.parse|unexpected end/i.test(s)) return "That didn't arrive. Try again.";
    const coded = s.match(/^([A-Z][A-Z0-9_]{2,})(?::\s*|\s+—\s*|\s+-\s*)([\s\S]*)$/);
    if (coded) {
      if (PLAIN[coded[1]]) return PLAIN[coded[1]];
      const rest = coded[2].trim();
      if (rest && !/\bNone\b/.test(rest) && !/[A-Z]{2,}_[A-Z_]+/.test(rest)) {
        return rest.charAt(0).toUpperCase() + rest.slice(1);
      }
      return 'Something that step needs is not there yet. Go back one step and try again.';
    }
    if (/\bNone\b/.test(s)) {
      if (/prove sheet/i.test(s)) return "That sheet isn't there yet. It starts in Collect, under \"What do I have to prove?\".";
      return 'Something that step needs is not there yet. Go back one step and try again.';
    }
    return s;
  }
  window.__plainReason = plainReason;

  const realFetch = window.fetch.bind(window);
  // The lock tracks requests by number, so it holds exactly the
  // pressed button's own request. (An early version switched every
  // button off until the answer came; the app's own door test
  // showed what that costs: while the engine is still answering an
  // earlier press — it answers one thing at a time, and saving the
  // case after each answer is slow — a press on a different button
  // was lost for good. A person would just tap again when the
  // button came back, but the press itself should not be the thing
  // that is lost. So: the pressed button, and only it, waits for
  // its own answer.)
  const inFlightIds = new Set();
  let lastStartedId = 0;
  let lockButton = null;
  let lockOwnId = null;
  let lockTimer = null;
  let pressSnapshot = 0;
  function maybeUnlock() {
    if (lockButton && (lockOwnId === null || !inFlightIds.has(lockOwnId))) {
      lockButton.disabled = false;
      lockButton = null;
      clearTimeout(lockTimer);
    }
  }
  // Capture phase only remembers which request was last started;
  // nothing is switched off yet.
  document.addEventListener('click', () => { pressSnapshot = lastStartedId; }, true);
  // Bubble phase: the pressed button's own handler has run by now,
  // so a request it started is the newest one. That button stays
  // off until its own request settles — three quick presses on
  // "Start a practice case" are one press, and one case.
  document.addEventListener('click', event => {
    const button = event.target.closest ? event.target.closest('button') : null;
    if (!button || button.disabled || lockButton) return;
    lockButton = button;
    lockOwnId = lastStartedId !== pressSnapshot ? lastStartedId : null;
    button.disabled = true;
    lockTimer = setTimeout(() => { if (lockButton) { lockButton.disabled = false; lockButton = null; } }, 20000);
    setTimeout(maybeUnlock, 30);
    const wait = setInterval(() => { maybeUnlock(); if (!lockButton) clearInterval(wait); }, 120);
  });

  window.fetch = async function (url, options) {
    const isApi = String(url).indexOf('/api/legal/') >= 0;
    const fetchId = isApi ? ++lastStartedId : 0;
    if (isApi) inFlightIds.add(fetchId);
    try {
      const reply = await realFetch(url, options);
      if (!isApi) return reply;
      const text = await reply.clone().text();
      let parsed = null;
      try { parsed = JSON.parse(text); } catch (error) { /* not data: handled below */ }
      if (parsed === null || typeof parsed !== 'object') {
        return new Response(JSON.stringify({ reason: "That didn't arrive. Try again." }),
          { status: 400, headers: { 'Content-Type': 'application/json' } });
      }
      if (typeof parsed.reason === 'string') {
        const plain = plainReason(parsed.reason);
        if (plain !== parsed.reason) {
          parsed.reason = plain;
          return new Response(JSON.stringify(parsed),
            { status: reply.status, headers: { 'Content-Type': 'application/json' } });
        }
      }
      return reply;
    } finally {
      if (isApi) { inFlightIds.delete(fetchId); maybeUnlock(); }
    }
  };
})();
