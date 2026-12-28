"""Build the web/ folder for the on-device edition (apccs #618, B27;
rebuilt for apccs #625, B32 job 2).

Run from anywhere:  python3 web/build_web.py

It writes, beside this script:
- engine.json — [file name, source text] for every engine file in
  code/, so the worker can put the engine together on the device.
- ui.json — [path, source text] for the app's own screens in ui/, so
  the worker's engine sees the same ui/ folder the Termux edition
  serves. The page itself loads the screen files from this folder's
  own copies (below), so there is one set of screens, in ui/.
- python.json — the Python library files the engine really imports,
  as readable text. The file SET is found by importing the engine
  here; the TEXT comes from the pinned runtime's own
  python_stdlib.zip (committed beside this script, from the npm
  package `pyodide`), never from the build machine's Python — the
  page runs that runtime's Python (see version.json), not this
  machine's. Python 3.14 moved some files; RENAMED below maps the
  moved ones, and a name that cannot be found in the archive fails
  the build loudly instead of shipping a page that cannot start.
- words.txt — the word list for the worker's made-up test pages,
  taken from the engine's own plain-word entries.
- version.json — the build date, one fingerprint over the engine
  files, and the Python the library text came from.
- pyodide-fingerprints.json — SHA-256 of each Pyodide runtime file
  in this folder. The worker checks these before the runtime runs;
  a file whose fingerprint differs is refused.
- sw.js — the service worker, with the folder's file list written
  in, so the page works with no internet after the first visit.
  The list holds the folder's files; the install step also caches
  "./" itself, because "./" is the address people open.
- copies of the ui/ screen files the page loads (app2.js, app2.css,
  the screen_*.js files and their companions), so this folder is
  complete on its own.

The Pyodide runtime files (pyodide.mjs, pyodide.asm.mjs,
pyodide.asm.wasm, pyodide-lock.json with its packages emptied,
pinned to 314.0.8 — see PYODIDE.md) are committed in this folder,
taken from that version's npm package and checked against the
fingerprints in apccs #625.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import zipfile

from pathlib import Path

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
CODE = ROOT / "code"
UI = ROOT / "ui"
PYODIDE_FILES = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm",
                 "pyodide-lock.json")
UI_FILES = ("app2.js", "app2.css", "plain.js", "screen_creator.js", "screen_forms.js",
            "screen_guide.js", "screen_review.js", "screen_route.js",
            "style.css", "keys.html", "keys.js", "vault.html", "vault.js",
            "icon.svg", "manifest.webmanifest")
STAMP_FILES = ("index.html", "app.js", "bridge.js", "worker.js",
               "casefile.js", "front.js", "laws.json", "python2.json",
               "python3.json",
               "engine.json", "python.json", "ui.json", "words.txt",
               "version.json", "pyodide-fingerprints.json",
               "PYODIDE.md") + UI_FILES
# Python 3.14 moved these library files; the set the engine imports is
# found on the build machine, whose Python may name them the old way.
RENAMED = {
    "collections/abc.py": "_collections_abc.py",
    "pathlib.py": "pathlib/__init__.py",
    "string.py": "string/__init__.py",
    "sysconfig.py": "sysconfig/__init__.py",
    "_compression.py": "compression/__init__.py",
}
# On the build machine only: this machine's own site customisation is
# not part of the runtime and is never shipped.
DROPPED = {"sitecustomize.py", "usercustomize.py",
           # The build machine's own platform data (Debian x86-64). The
           # runtime's zip carries its own platform's file instead;
           # the host's values would be wrong on the device.
           "_sysconfigdata__x86_64-linux-gnu.py"}


def engine_files() -> list[list[str]]:
    """Every engine file in code/, by name, with its source text."""
    return [[path.name, path.read_text(encoding="utf-8")]
            for path in sorted(CODE.glob("*.py"))]


def ui_files() -> list[list[str]]:
    """The app's screens: ui/ files the worker's engine and the page
    both use, as [path, text] with the path rooted at the repo."""
    names = list(UI_FILES) + ["app2.html"]
    return [[f"ui/{name}", (UI / name).read_text(encoding="utf-8")]
            for name in names if (UI / name).is_file()]


def _loaded_library_paths(engine: list[list[str]]) -> list[str]:
    """The library files the engine really imports, as paths relative
    to the standard library. Found the issue's own way: import every
    engine module in a fresh process, then list sys.modules. The test
    files are left out: the browser never runs them, and their own
    imports (the test harness, the local server) are not the app's
    library — carrying them once made python.json too big to commit."""
    import subprocess

    runner = WEB / "_list_modules.py"
    runner.write_text(
        "import json, sys\n"
        f"sys.path.insert(0, {str(CODE)!r})\n"
        + "\n".join(f"import {name[:-3]}" for name, _ in engine
                    if not name.startswith("test_")) + "\n"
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
    return [Path(raw).relative_to(stdlib).as_posix()
            for raw in loaded if stdlib in Path(raw).parents]


def python_files(engine: list[list[str]]) -> list[list[str]]:
    """The library files the engine imports, with their text taken
    from the pinned runtime's own python_stdlib.zip."""
    archive = zipfile.ZipFile(WEB / "python_stdlib.zip")
    in_zip = set(archive.namelist())
    found: dict[str, str] = {}

    def take(zip_name: str, whole_package: bool = True) -> None:
        if zip_name in found:
            return
        found[zip_name] = archive.read(zip_name).decode("utf-8")
        if whole_package and zip_name.endswith("/__init__.py"):
            folder = zip_name[: -len("__init__.py")]
            for other in sorted(in_zip):
                if other.startswith(folder) and other.endswith(".py"):
                    take(other)

    for relative in _loaded_library_paths(engine):
        if relative in DROPPED:
            continue
        target = RENAMED.get(relative, relative)
        if target not in in_zip:
            raise SystemExit(
                f"build_web: the engine imports {relative}, which is "
                f"not in python_stdlib.zip as {target}; the page "
                "would not start, so the build stops here.")
        take(target)
    # The runtime's own machinery: Pyodide itself imports this package
    # while it starts, before any engine code runs, so no engine
    # import ever names it. Without it the runtime cannot start at
    # all (found by the door test: No module named '_pyodide'). The
    # sibling 'pyodide' package is shipped only in the files its
    # start actually imports (found by the door test, one at a time:
    # No module named 'pyodide.code', then 'pyodide._package_loader'):
    # the package init, its state and event loop, code, and the
    # package loader. The rest of that package (console, http) is a
    # toolkit for pages that ask, and its import chain — pdb, pydoc,
    # doctest — once doubled this file for nothing the app runs.
    for package in ("_pyodide/__init__.py",):
        if package in in_zip:
            take(package)
    for single in ("pyodide/__init__.py", "pyodide/_state.py",
                   "pyodide/webloop.py", "pyodide/code.py",
                   "pyodide/_package_loader.py"):
        if single in in_zip:
            take(single, whole_package=False)
    # The runtime platform's own sysconfig data: sysconfig looks for
    # the file named for the platform it runs on, which is never the
    # build machine's platform, so the closure can never name it.
    for other in sorted(in_zip):
        if other.startswith("_sysconfigdata__emscripten"):
            take(other)
    # The library's own pure-Python fallbacks (_py_warnings and its
    # kin): on the build machine the C versions load instead, so the
    # closure never names these either — but the runtime has no C
    # version of some of them and cannot start without them (found
    # by the door test: No module named '_py_warnings').
    for other in sorted(in_zip):
        if "/" not in other and other.startswith("_py") and other.endswith(".py"):
            take(other)
    # Close over the imports of the runtime's own seed files only,
    # read from the archive itself: Pyodide's start-up imports library
    # modules the engine never does (its error handling pulls in
    # traceback, which pulls in codeop, and so on), and only the
    # archive knows that chain. Closing over the engine's set as well
    # dragged in every conditional and platform import in the library
    # and made python.json too big to commit; the engine's own set
    # stays exactly what the import test found, guarded by the loud
    # failure above. Names not in the archive (C modules, other
    # platforms) are skipped here.
    import ast

    def resolve(dotted: str) -> str | None:
        parts = dotted.split(".")
        for cut in range(len(parts), 0, -1):
            base = "/".join(parts[:cut])
            for candidate in (base + ".py", base + "/__init__.py"):
                if candidate in in_zip:
                    return candidate
        return None

    def imports_of(zip_name: str, text: str):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return
        pkg_dir = zip_name.split("/")[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield alias.name
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = pkg_dir[: len(pkg_dir) - (node.level - 1)]
                    root = ".".join(base + ([node.module] if node.module else []))
                else:
                    root = node.module or ""
                if root:
                    yield root
                    for alias in node.names:
                        yield root + "." + alias.name

    seeds = [name for name in found
             if name.startswith(("_pyodide/", "pyodide/"))]
    frontier = list(seeds)
    walked = set()
    while frontier:
        zip_name = frontier.pop()
        if zip_name in walked or zip_name not in found:
            continue
        walked.add(zip_name)
        for dotted in imports_of(zip_name, found[zip_name]):
            target = resolve(dotted)
            if target is None:
                continue
            if target not in found:
                before = set(found)
                take(target)
                frontier.extend(set(found) - before)
            else:
                # Already shipped (the engine imports it too): its own
                # imports still have to be walked — the runtime may
                # reach further than the engine ever does.
                frontier.append(target)
    return [[name, found[name]] for name in sorted(found)]


def sysconfig_stdlib() -> str:
    import sysconfig

    return sysconfig.get_paths()["stdlib"]


def runtime_python() -> str:
    """The Python the pinned runtime runs, from its lock file."""
    lock = json.loads((WEB / "pyodide-lock.json").read_text(encoding="utf-8"))
    version = str(lock["info"]["python"])
    return ".".join(version.split(".")[:2])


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
        "// \"./\" is the address people open; it is cached too, on top of\n"
        "// the file list above (apccs #625).\n"
        "const ALSO = [\"./\"];\n"
        "const CACHE = 'uclrcde-web-v2';\n"
        "self.addEventListener('install', e => {\n"
        "  e.waitUntil(caches.open(CACHE).then(c => c.addAll(FILES.concat(ALSO))).then(() => self.skipWaiting()));\n"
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


PART_LIMIT = 3_200_000  # bytes of JSON per library part


def python_parts(library: list[list[str]]) -> list[tuple[str, list]]:
    """The library in a few readable parts, in name order. One file
    holding the whole library is bigger than the repository's own
    push route will carry, so it travels split; version.json names
    every part, and the worker reads exactly those, never a guess.
    The first part carries the stable core the web tests name
    (sqlite3, json, hashlib, unittest) — python.json must stand as a
    real library bundle on its own."""
    core = ("sqlite3/__init__.py", "json/__init__.py", "hashlib.py",
            "unittest/__init__.py")
    ordered = [entry for name in core for entry in library
               if entry[0] == name]
    ordered += [entry for entry in library if entry[0] not in core]
    parts, current, size = [], [], 2
    for entry in ordered:
        entry_size = len(json.dumps(entry).encode("utf-8")) + 1
        if current and size + entry_size > PART_LIMIT:
            parts.append(current)
            current, size = [], 2
        current.append(entry)
        size += entry_size
    if current:
        parts.append(current)
    names = ["python.json"] + [f"python{i}.json"
                               for i in range(2, len(parts) + 1)]
    if len(names) > 3:
        raise SystemExit(
            "build_web: the library needs more than three parts; add "
            "the next part name to STAMP_FILES before building again.")
    return list(zip(names, parts))


def build() -> dict:
    import datetime

    for name in UI_FILES:
        source = UI / name
        if source.is_file():
            shutil.copyfile(source, WEB / name)
    engine = engine_files()
    library = python_files(engine)
    (WEB / "laws.json").write_text(json.dumps(laws(), ensure_ascii=False),
                                   encoding="utf-8")
    (WEB / "engine.json").write_text(json.dumps(engine), encoding="utf-8")
    (WEB / "ui.json").write_text(json.dumps(ui_files(), ensure_ascii=False),
                                 encoding="utf-8")
    for stale in ("python2.json", "python3.json"):
        (WEB / stale).unlink(missing_ok=True)
    parts = python_parts(library)
    for name, part in parts:
        (WEB / name).write_text(json.dumps(part), encoding="utf-8")
    (WEB / "words.txt").write_text(words(), encoding="utf-8")
    engine_fp = sha256(json.dumps(
        [[name, sha256(text.encode("utf-8"))] for name, text in engine]
    ).encode("utf-8"))
    version = {"built": datetime.date.today().isoformat(),
               "engine_fingerprint": engine_fp,
               "engine_files": len(engine),
               "python_files": len(library),
               "python_parts": [name for name, _ in parts],
               "python": runtime_python()}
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
