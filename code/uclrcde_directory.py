"""The library of courts, helpers and resources (B26 job 1a, apccs #606).

The entries live in ``uclrcde_library_data.py`` and are exported, word for
word, to ``uclrcde_library_seed.json`` beside this module. The data module
is the working copy because the repo's clean-copy proof (SR-4) carries
only Python files: the library must still work in a copy that has no JSON
seed. The test in ``test_uclrcde_directory.py`` fails if the JSON file and
the data module ever differ.

Every entry was opened once, by hand, on the date in its ``checked``
field, and says who runs it (``owner``), where it lives (``url``), what
kind of thing it is (``kind``), what it does NOT cover (``not_covers``),
and what the check found (``status``: OK, REFUSED or FAILED). A site that
refused the read is marked REFUSED and was never worked around.

The loader refuses any entry with no owner, no date or no address: a
library entry nobody is responsible for, with no date on it and nowhere
to go, is worse than no entry.
"""

import json
import os

from uclrcde_library_data import LIBRARY_SEED

SEED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "uclrcde_library_seed.json")

REQUIRED_FIELDS = ("id", "name", "owner", "url", "kind", "checked", "status")
STATUSES = ("OK", "REFUSED", "FAILED")


def validate_library_entry(entry):
    """Return a list of problems with one entry ([] means it may load)."""
    problems = []
    if not isinstance(entry, dict):
        return ["entry is not an object"]
    for field in REQUIRED_FIELDS:
        value = entry.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            problems.append("missing %s" % field)
    if entry.get("status") not in STATUSES:
        problems.append("status must be one of %s" % (", ".join(STATUSES)))
    return problems


def _validated(entries):
    if not isinstance(entries, list):
        raise ValueError("library seed is not a list")
    seen = set()
    for entry in entries:
        problems = validate_library_entry(entry)
        if problems:
            raise ValueError("library entry %r refused: %s"
                             % (entry.get("id"), "; ".join(problems)))
        if entry["id"] in seen:
            raise ValueError("library entry %r refused: duplicate id"
                             % entry["id"])
        seen.add(entry["id"])
    return entries


def load_library_seed(path=None):
    """Load and validate the library. With no path, the built-in data
    module is used (this is what the clean copy runs). With a path, that
    JSON file is read instead. Raises ValueError, naming the entry and
    the problem, on the first entry that may not load."""
    if path is None:
        return _validated([dict(e) for e in LIBRARY_SEED])
    with open(path, encoding="utf-8") as fh:
        return _validated(json.load(fh))


def seed_json_text():
    """The canonical text of uclrcde_library_seed.json: the built-in
    entries, so the file and the data module can be checked for drift."""
    return json.dumps(LIBRARY_SEED, indent=1, ensure_ascii=False) + "\n"


def library_coverage(entries):
    """The numbers behind the coverage line: how many entries, how they
    checked out, and how many lists they came from."""
    listed_by = {e.get("listed_by") or "(the issue's own seed list)"
                 for e in entries}
    return {
        "entries": len(entries),
        "ok": sum(1 for e in entries if e["status"] == "OK"),
        "refused": sum(1 for e in entries if e["status"] == "REFUSED"),
        "failed": sum(1 for e in entries if e["status"] == "FAILED"),
        "lists": len(listed_by),
        "checked_dates": sorted({e["checked"] for e in entries}),
    }


def coverage_line(entries):
    cov = library_coverage(entries)
    return ("The library has %d entries, checked one at a time on %s. "
            "%d opened and were read, %d refused the read, %d could not "
            "be opened. This is not everything there is."
            % (cov["entries"], ", ".join(cov["checked_dates"]),
               cov["ok"], cov["refused"], cov["failed"]))


def entries_by_status(entries, status):
    return [e for e in entries if e["status"] == status]


def entries_by_level(entries, level):
    return [e for e in entries if e["level"] == level]
