// One file holds the whole case (apccs #618, point 6).
// The case bytes are locked with a passphrase using the browser's own
// encryption (WebCrypto): PBKDF2 turns the passphrase into a key, and
// AES-GCM seals the bytes. A wrong passphrase opens nothing — AES-GCM
// refuses the file whole. Nothing here sends anything anywhere.
// In a browser these are page functions; under Node they are exports,
// so the tests run the very same code.
'use strict';

const CASE_FORMAT = 'uclrcde-case';
const CASE_ITERATIONS = 210000;

function toB64(bytes) {
  let out = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    out += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(out);
}

function fromB64(text) {
  const bin = atob(text);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function caseKey(passphrase, salt) {
  const base = await crypto.subtle.importKey(
    'raw', new TextEncoder().encode(passphrase), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', salt, iterations: CASE_ITERATIONS, hash: 'SHA-256' },
    base, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
}

async function sealCase(bytes, passphrase) {
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await caseKey(passphrase, salt);
  const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, bytes));
  const envelope = {
    format: CASE_FORMAT, version: 1, kdf: 'PBKDF2-SHA-256',
    iterations: CASE_ITERATIONS, salt: toB64(salt), iv: toB64(iv), data: toB64(sealed),
  };
  return new TextEncoder().encode(JSON.stringify(envelope));
}

async function openCase(fileBytes, passphrase) {
  let envelope;
  try {
    envelope = JSON.parse(new TextDecoder().decode(fileBytes));
  } catch (e) {
    throw new Error('that is not a case file');
  }
  if (!envelope || envelope.format !== CASE_FORMAT) {
    throw new Error('that is not a case file');
  }
  const key = await caseKey(passphrase, fromB64(envelope.salt));
  try {
    const opened = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: fromB64(envelope.iv) }, key, fromB64(envelope.data));
    return new Uint8Array(opened);
  } catch (e) {
    throw new Error('those words did not open the case file. Nothing was opened.');
  }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { sealCase, openCase, CASE_FORMAT };
}
