# The Python runtime for the on-device edition (apccs #618, #625)

The engine runs on the person's own device with Pyodide, pinned to one
version: **Pyodide 314.0.8** (Python 3.14), the version tried on
25 Dec 2026.

Four files from that version's npm package sit beside `worker.js`,
committed in this folder (apccs #625 — before that, no copy was in
the repository and the page could not start):

- `pyodide.mjs`
- `pyodide.asm.mjs`
- `pyodide.asm.wasm`
- `pyodide-lock.json` (with its `packages` emptied — the engine needs
  no extra packages)

Each file's SHA-256 is recorded in `pyodide-fingerprints.json` and
matches the table in apccs #625. Before the runtime runs, the worker
hashes every one of these files and refuses any that does not match
its fingerprint; a missing file stops the page with the file's name,
never silence.

Python's own library does not travel as the runtime's archive: it
travels as readable text in `python.json` and its continuation
parts (`python2.json`, `python3.json` — one file holding the whole
library is bigger than the repository's own push route will carry,
so it travels split; `version.json` names every part), and the
worker puts it together on the device, so anyone can inspect
exactly what runs.
The text comes from that same package's own `python_stdlib.zip`
(committed beside `build_web.py`); `build_web.py` takes the files
the engine really imports out of that archive — never from the
build machine's Python, which is a different Python. The engine's
own files travel the same way in `engine.json`, and the app's
screens in `ui.json`.

Measured on 25 Dec 2026 (from the issue): download about 5 MB packed;
engine ready in about 3 seconds on a computer, 15–21 seconds on a
weak phone simulated six times slower; 3,000 typed pages taken in in
3 seconds (28 on the weak phone); one search about 0.4 seconds
(3.3 on the weak phone); memory about 136 MB. Those numbers were the
issue's, measured before this folder existed; they are NOT CHECKED
against this build. This build's own start time and download size
are measured by the door test and posted on apccs #625.
