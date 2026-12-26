# The Python runtime for the on-device edition (apccs #618)

The engine runs on the person's own device with Pyodide, pinned to one
version: **Pyodide 314.0.8**, the version tried on 25 Dec 2026.

Four files from that version's npm package sit beside `worker.js`:

- `pyodide.mjs`
- `pyodide.asm.mjs`
- `pyodide.asm.wasm`
- `pyodide-lock.json` (with its `packages` emptied — the engine needs
  no extra packages)

They are **not in this repository**. Together they are about 15 MB
unpacked (about 5 MB packed), and the machine that built this folder
could not fetch the pinned version, so no copy is committed here and
no fingerprint is recorded yet. Whoever hosts the page places the
four files in this folder and runs `python3 build_web.py`, which
records each file's SHA-256 in `pyodide-fingerprints.json`. From then
on the worker checks every listed file's fingerprint before the
runtime runs, and refuses a file that does not match.

Python's own library does not travel as the runtime's archive: it
travels as readable text in `python.json` (the library files the
engine really imports, listed by `build_web.py`), and the worker puts
it together on the device, so anyone can inspect exactly what runs.
The engine's own files travel the same way in `engine.json`.

Measured on 25 Dec 2026 (from the issue): download about 5 MB packed;
engine ready in about 3 seconds on a computer, 15–21 seconds on a
weak phone simulated six times slower; 3,000 typed pages taken in in
3 seconds (28 on the weak phone); one search about 0.4 seconds
(3.3 on the weak phone); memory about 136 MB. Those numbers were the
issue's, measured before this folder existed; they are NOT CHECKED
against this build.
