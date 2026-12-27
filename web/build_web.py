"""Build the web/ folder for the on-device edition (apccs #618, B27).

Run from anywhere:  python3 web/build_web.py

It writes, beside this script:
- engine.json — [file name, source text] for every engine file in
  code/, so the worker can put the engine together on the device.
- python.json — the same for the Python library files the engine
  really imports (found with modulefinder, not guessed), as readable
  text anyone can inspect.
- words.txt — the word list for the worker's made-up test pages,
  taken from the engine's own plain-word entries.
- version.json — the build date and one fingerprint over the engine
  files: the version number the first screen shows.
- pyodide-fingerprints.json — SHA-256 of each Pyodide runtime file
  that sits in this folder at build time. The worker checks these
  before the runtime runs; a file whose fingerprint differs is refused.
- sw.js — the service worker, with the folder's file list written in,
  so the page works with no internet after the first visit.

The Pyodide runtime files themselves (pyodide.mjs, pyodide.asm.mjs,
pyodide.asm.wasm, pyodide-lock.json, pinned to one version — see
PYODIDE.md) are placed in this folder by whoever hosts the page, and
fingerprinted by this script when present. Nothing is fetched.
"""

from __future__ import annotations

import hashlib
import json
import sys

from pathlib import Path

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
CODE = ROOT / "code"
PYODIDE_FILES = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm",
                 "pyodide-lock.json")
STAMP_FILES = ("index.html", "app.js", "worker.js", "casefile.js",
               "front.js", "laws.json",
               "engine.json", "python.json", "words.txt", "version.json",
               "pyodide-fingerprints.json", "PYODIDE.md")


def engine_files() -> list[list[str]]:
    """Every engine file in code/, by name, with its source text."""
    return [[path.name, path.read_text(encoding="utf-8")]
            for path in sorted(CODE.glob("*.py"))]


def python_files(engine: list[list[str]]) -> list[list[str]]:
    """The Python library files the engine really imports.

    The issue's own method: import every engine module in a fresh
    process, then list sys.modules — the library files that were
    really loaded, not everything static analysis can reach."""
    import subprocess

    runner = WEB / "_list_modules.py"
    runner.write_text(
        "import json, sys\n"
        f"sys.path.insert(0, {str(CODE)!r})\n"
        + "\n".join(f"import {name[:-3]}" for name, _ in engine) + "\n"
        "out = {}\n"
        "for mod in list(sys.modules.values()):\n"
        "    path = getattr(mod, '__file__', None)\n"
        "    if path and path.endswith('.py'):\n"
        "        out[path] = True\n"
        "print(json.dumps(sorted(out)))\n",
        encoding="utf-8")
    try:
        result = subprocess.run(
            [sys.executable, str(runner)], capture_output=True, text=True,
            check=True, timeout=300)
        loaded = json.loads(result.stdout.strip().splitlines()[-1])
    finally:
        runner.unlink(missing_ok=True)
    stdlib = Path(sysconfig_stdlib())
    found: dict[str, Path] = {}
    for raw in loaded:
        file = Path(raw)
        if stdlib in file.parents:
            found[file.relative_to(stdlib).as_posix()] = file
    return [[name, path.read_text(encoding="utf-8", errors="strict")]
            for name, path in sorted(found.items())]


def sysconfig_stdlib() -> str:
    import sysconfig

    return sysconfig.get_paths()["stdlib"]


def words() -> str:
    """The word list for made-up pages, from the engine's own words."""
    sys.path.insert(0, str(CODE))
    import uclrcde_home as home

    seen: list[str] = []
    for entry in home.PLAIN_WORD_ENTRIES:
        for word in str(entry.get("words", "")).replace(",", " ").split():
            word = word.strip(".'").lower()
            if word.isalpha() and len(word) > 2 and word not in seen:
                seen.append(word)
    for term in home.glossary().get("terms", []):
        for word in str(term.get("term", "")).split():
            word = word.strip(".'").lower()
            if word.isalpha() and len(word) > 2 and word not in seen:
                seen.append(word)
    return " ".join(seen)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprints() -> dict[str, str]:
    """SHA-256 of each Pyodide runtime file present in this folder."""
    out: dict[str, str] = {}
    existing = WEB / "pyodide-fingerprints.json"
    if existing.is_file():
        try:
            out = json.loads(existing.read_text(encoding="utf-8"))
        except ValueError:
            out = {}
    for name in PYODIDE_FILES:
        path = WEB / name
        if path.is_file():
            out[name] = sha256(path.read_bytes())
    return out


def service_worker(files: list[str]) -> str:
    """The service worker with the folder's file list written in."""
    listing = json.dumps(files, indent=1)
    return (
        "// Service worker for the on-device edition (apccs #618).\n"
        "// After the first visit the page works with no internet: every\n"
        "// file below is kept on the device and served from there.\n"
        "// Generated by build_web.py — the list is the folder's files.\n"
        f"const FILES = {listing};\n"
        "const CACHE = 'uclrcde-web-v1';\n"
        "self.addEventListener('install', e => {\n"
        "  e.waitUntil(caches.open(CACHE).then(c => c.addAll(FILES)).then(() => self.skipWaiting()));\n"
        "});\n"
        "self.addEventListener('activate', e => { e.waitUntil(self.clients.claim()); });\n"
        "self.addEventListener('fetch', e => {\n"
        "  e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request)));\n"
        "});\n")


def laws() -> list:
    """The law the front end searches and quotes: the engine's own
    stored extracts (uclrcde_route), split per rule. No rule text is
    written by hand here — one copy, in the engine."""
    import re

    sys.path.insert(0, str(CODE))
    import uclrcde_route as route

    out = []
    for part in re.split(r"\n(?=Rule \d+)", route.PCFR_EXTRACT_TEXT):
        part = part.strip()
        m = re.match(r"Rule (\d+)(?: \((\d+)\))?", part)
        if m:
            name = f"Rule {m.group(1)}"
            if m.group(2):
                name += f" ({m.group(2)})"
            out.append([name, "Provincial Court Family Rules", part])
    out.append(["Family Law Act s. 233", "Family Law Act",
                route.FLA_EXTRACT_TEXT.strip()])
    return out


def build() -> dict:
    import datetime

    engine = engine_files()
    library = python_files(engine)
    (WEB / "laws.json").write_text(json.dumps(laws(), ensure_ascii=False),
                                   encoding="utf-8")
    (WEB / "engine.json").write_text(json.dumps(engine), encoding="utf-8")
    (WEB / "python.json").write_text(json.dumps(library), encoding="utf-8")
    (WEB / "words.txt").write_text(words(), encoding="utf-8")
    engine_fp = sha256(json.dumps(
        [[name, sha256(text.encode("utf-8"))] for name, text in engine]
    ).encode("utf-8"))
    version = {"built": datetime.date.today().isoformat(),
               "engine_fingerprint": engine_fp,
               "engine_files": len(engine),
               "python_files": len(library),
               "python": f"{sys.version_info.major}.{sys.version_info.minor}"}
    (WEB / "version.json").write_text(json.dumps(version, indent=1),
                                      encoding="utf-8")
    (WEB / "pyodide-fingerprints.json").write_text(
        json.dumps(fingerprints(), indent=1), encoding="utf-8")
    files = [name for name in STAMP_FILES if (WEB / name).is_file()]
    files += [name for name in PYODIDE_FILES if (WEB / name).is_file()]
    (WEB / "sw.js").write_text(service_worker(sorted(set(files))),
                               encoding="utf-8")
    return version


if __name__ == "__main__":
    print(json.dumps(build(), indent=1))
