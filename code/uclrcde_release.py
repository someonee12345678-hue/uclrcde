"""Releases: what people get is a release, not whatever merged last
(apccs #628, bundle B32 job 5).

Jobs merge by themselves when the tests are green. That is right for
building and wrong for people with a court date, so nothing here changes
when code merges. A release is made by the Owner, in one tap (one call
to make_release): it copies the page folder exactly as it stands into
releases/<number>/, stamps the number into that copy's version.json —
the page shows its release number from there — and writes down the
number, the date and a plain list of what changed in releases/index.json
and in the copy's own release.json. Merging a change afterwards cannot
touch a release that is already made: the release is a copy, and this
module never writes into a release folder after making it.

A way back: every release folder stays where it was made, so the
release before is always still there. previous_release() names it and
checks it is byte-for-byte the release that was made.

Old cases always open: each release keeps one made-up case file in
releases/cases/, sealed by that release's own casefile.js. The kept
files are never rewritten. check_kept_case() reads a kept file's
envelope and reports what it is without changing a byte; opening itself
is the page's casefile.js work, and the tests open the oldest kept case
with the newest casefile.js to prove nothing was lost. A case that
cannot be opened is reported, and its file is left exactly as it was —
nothing in this module ever writes to a kept case file.

One address, ready but switched off: releases/<number>/ is the folder
GitHub Pages would serve for that release. It sits in the repository,
ready; turning Pages on is the Owner's step, in the repository settings,
and no code here pretends otherwise.

Standard library only. Made-up data only.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

CASE_FORMAT = "uclrcde-case"
INDEX_NAME = "index.json"
RELEASE_NAME = "release.json"
CASES_NAME = "cases"


class ReleaseError(ValueError):
    """A release step refused, in plain words."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def page_fingerprint(page_dir: Path) -> str:
    """One fingerprint over a page folder: every file's name and bytes,
    release.json itself left out (it carries the fingerprint)."""
    rows = []
    for path in sorted(page_dir.rglob("*")):
        if path.is_file() and path.name != RELEASE_NAME:
            rows.append([path.relative_to(page_dir).as_posix(),
                         _sha256(path.read_bytes())])
    return _sha256(json.dumps(rows).encode("utf-8"))


def load_index(releases_dir: Path) -> dict:
    """The release index: {"releases": [entry, ...]}, oldest first.
    A folder with no index yet is a folder with no releases."""
    path = releases_dir / INDEX_NAME
    if not path.is_file():
        return {"releases": []}
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReleaseError(f"the release index cannot be read: {exc}") from exc
    if not isinstance(index, dict) or not isinstance(index.get("releases"), list):
        raise ReleaseError("the release index is not in the expected shape")
    return index


def _save_index(releases_dir: Path, index: dict) -> None:
    (releases_dir / INDEX_NAME).write_text(
        json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")


def case_envelope_info(data: bytes) -> dict:
    """What a sealed case file says about itself, without opening it:
    its format, format version, key recipe and rounds. This is the same
    refusal the page's casefile.js gives: anything that is not a case
    file is refused, in plain words. The bytes are never changed."""
    try:
        envelope = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ReleaseError("that is not a case file") from exc
    if not isinstance(envelope, dict) or envelope.get("format") != CASE_FORMAT:
        raise ReleaseError("that is not a case file")
    return {"format": envelope["format"],
            "version": envelope.get("version"),
            "kdf": envelope.get("kdf"),
            "iterations": envelope.get("iterations")}


def kept_cases(releases_dir: Path) -> list[Path]:
    """Every kept case file, oldest first. Kept files are the sealed
    ones (case_<number>.json); their expected records sit beside them
    as case_<number>_expected.json and are not case files."""
    folder = releases_dir / CASES_NAME
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("case_*.json")
                  if not p.name.endswith("_expected.json"))


def check_kept_case(path: Path) -> dict:
    """Read a kept case file and report what it is — envelope and
    fingerprint — without changing a single byte of it. A file that is
    not a case file is reported by refusal (ReleaseError), and is still
    left exactly as it was."""
    data = path.read_bytes()
    info = case_envelope_info(data)
    info["sha256"] = _sha256(data)
    info["bytes"] = len(data)
    return info


def make_release(web_dir: Path, releases_dir: Path, number: int,
                 date: str, changes: list[str],
                 case_file: bytes | None = None) -> dict:
    """Make one release, the Owner's one tap.

    Copies the page folder web_dir into releases_dir/<number>/, stamps
    the release number into the copy's version.json (the page shows its
    number), and records the release — number, date, plain list of what
    changed, and a fingerprint of the copied page — in the copy's
    release.json and in releases/index.json. If case_file is given (a
    case file saved by this release's own page), it is checked and kept
    in releases/cases/ under this release's number; a kept case is never
    overwritten.

    Refuses, changing nothing: a number that is not the next one, an
    empty change list, a date that is not YYYY-MM-DD, a case file that
    is not a case file, or a release folder that already exists.
    """
    if not isinstance(number, int) or number < 1:
        raise ReleaseError("a release number is a whole number from 1 up")
    parts = date.split("-")
    if (len(parts) != 3 or len(parts[0]) != 4 or len(parts[1]) != 2
            or len(parts[2]) != 2 or not all(p.isdigit() for p in parts)):
        raise ReleaseError("a release date is written YYYY-MM-DD")
    if not changes or not all(isinstance(c, str) and c.strip() for c in changes):
        raise ReleaseError("a release needs a plain list of what changed")
    if not (web_dir / "index.html").is_file():
        raise ReleaseError("that folder is not the page folder (no index.html)")
    index = load_index(releases_dir)
    done = [entry["number"] for entry in index["releases"]]
    if done and number != max(done) + 1:
        raise ReleaseError(
            f"release {number} is not next; release {max(done) + 1} is")
    if not done and number != 1:
        raise ReleaseError("the first release is release 1")
    target = releases_dir / str(number)
    if target.exists():
        raise ReleaseError(f"release {number} is already made; it never changes")
    if case_file is not None:
        case_envelope_info(case_file)  # refuse a non-case before copying

    releases_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(web_dir, target,
                    ignore=shutil.ignore_patterns("__pycache__"))
    version_path = target / "version.json"
    version = json.loads(version_path.read_text(encoding="utf-8"))
    version["release"] = number
    version_path.write_text(json.dumps(version, indent=1), encoding="utf-8")
    entry = {"number": number, "date": date, "changes": list(changes),
             "fingerprint": page_fingerprint(target)}
    (target / RELEASE_NAME).write_text(
        json.dumps(entry, indent=1, ensure_ascii=False), encoding="utf-8")

    if case_file is not None:
        folder = releases_dir / CASES_NAME
        folder.mkdir(exist_ok=True)
        kept = folder / f"case_{number:03d}.json"
        if kept.exists():
            raise ReleaseError(
                f"a case is already kept for release {number}; kept cases never change")
        kept.write_bytes(case_file)
        entry["case_kept"] = kept.name

    index["releases"].append(entry)
    _save_index(releases_dir, index)
    return entry


def release_intact(releases_dir: Path, number: int) -> bool:
    """True when a made release's folder still matches the fingerprint
    recorded when it was made — the released page has not changed."""
    index = load_index(releases_dir)
    for entry in index["releases"]:
        if entry["number"] == number:
            folder = releases_dir / str(number)
            return folder.is_dir() and page_fingerprint(folder) == entry["fingerprint"]
    raise ReleaseError(f"there is no release {number}")


def previous_release(releases_dir: Path, number: int) -> dict | None:
    """The way back: the release before `number`, with its folder
    checked intact. None when `number` is the first release. A previous
    release whose folder no longer matches its fingerprint is reported
    (ReleaseError), never silently used."""
    index = load_index(releases_dir)
    numbers = [entry["number"] for entry in index["releases"]]
    if number not in numbers:
        raise ReleaseError(f"there is no release {number}")
    earlier = [n for n in numbers if n < number]
    if not earlier:
        return None
    before = max(earlier)
    if not release_intact(releases_dir, before):
        raise ReleaseError(
            f"release {before} has changed since it was made; the way back is not safe")
    for entry in index["releases"]:
        if entry["number"] == before:
            return entry
    raise ReleaseError(f"there is no release {before}")  # pragma: no cover
