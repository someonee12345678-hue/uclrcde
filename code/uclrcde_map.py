"""The map (B26 job 1b, apccs #606): one screen, two views, built from
the library in uclrcde_directory.

View one is the whole system, top to bottom: the Supreme Court of Canada
down to the registry counter and the people who can help. View two is
"Your case, start to finish": a BC Provincial Court family case in
twelve stops. Every stop shows the rule that matters there, the court's
own page, a guide, and a person to call. A slot with nothing in it is
shown as empty, never filled in from memory.

The rule at a stop comes from a procedure map recorded in the case
database (uclrcde_procedure). With no route loaded, every stop says it
has no rule yet, and the map says which stops those are. Everything here
is read from the phone's own files: the map works with the network off.
"""

import json
import re
import sqlite3

from uclrcde_directory import load_library_seed

LEVEL_PURPOSE = {
    "1 Supreme Court of Canada": "The last court in Canada. Almost every family case never goes here.",
    "2 Federal courts and national guides": "Federal courts and Canada-wide guides. Most family cases stay in BC courts.",
    "3 BC Court of Appeal": "Where a BC court order can be appealed to.",
    "4 BC Supreme Court": "The BC court for divorce, adoption and dividing property, and for appeals from Provincial Court.",
    "5 BC Provincial Court, family": "Where most BC family cases about children and support are heard. This map's twelve stops are this court.",
    "6 Tribunals": "Boards that decide some disputes without a court, like tenancy and human rights.",
    "7 Counters you can walk up to": "Registry counters and access centres where you file papers and ask how things work.",
    "8 Libraries of resources": "Guides, forms and libraries of legal information you can read for free.",
    "9 People who can help": "Lawyers, advocates, counsellors and clinics who can help, many for free.",
    "10 Groups and courses": "Courses and support groups for people going through a family case.",
    "11 AI helpers and apps": "Computer programs that help you organize. They are not lawyers, and their answers are not checked.",
}

STOPS = [
    {"n": 1, "id": "safety", "title": "Safety first",
     "what": "If anyone is in danger, that comes before every form and every date.",
     "court_page": "pc-ready", "guide": "bcfl-open", "person": "fjc",
     "match": ("safety", "protection", "urgent")},
    {"n": 2, "id": "which-court", "title": "Which court and which law",
     "what": "Work out which court hears your case and which law applies to it.",
     "court_page": "pc-ready", "guide": "jpboyd", "person": "counter",
     "match": ("which court", "choose the court", "start the case")},
    {"n": 3, "id": "before-you-file", "title": "Before you file",
     "what": "In many registries you must try to resolve things first, and take a parenting course.",
     "court_page": "early", "guide": "clicklaw-fc", "person": "fjc",
     "match": ("before you file", "early resolution", "resolve")},
    {"n": 4, "id": "file-or-reply", "title": "File, or reply to what you were given",
     "what": "Start your case with an application, or reply to the other side's application in time.",
     "court_page": "pc-forms", "guide": "bcfl-open", "person": "counter",
     "match": ("file", "reply", "apply", "application")},
    {"n": 5, "id": "serve", "title": "Serve it",
     "what": "The other side must be given the papers the way the rules say, and you must be able to prove it.",
     "court_page": "pc-forms", "guide": "jpboyd", "person": "duty",
     "match": ("serve", "service")},
    {"n": 6, "id": "first-meeting", "title": "First meeting with a judge",
     "what": "A family management conference: a judge helps sort out what is agreed and what is not.",
     "court_page": "pc-fmc", "guide": "bcfl-open", "person": "duty",
     "match": ("conference", "first meeting", "management")},
    {"n": 7, "id": "settle", "title": "Settle — this stop is at every stop",
     "what": "You and the other side can agree at any time, and an agreement can become an order.",
     "court_page": "pc-fsc", "guide": "clicklaw", "person": "fjc",
     "match": ("settle", "agreement", "consent")},
    {"n": 8, "id": "get-ready", "title": "Get ready for trial",
     "what": "File your trial readiness statement on time and get your papers in order.",
     "court_page": "pc-trial", "guide": "form22", "person": "duty",
     "match": ("trial readiness", "get ready", "preparation conference")},
    {"n": 9, "id": "proof", "title": "Proof and witnesses",
     "what": "Work out what you have to prove and who can say it first-hand.",
     "court_page": "pc-hearsay", "guide": "cjc-family", "person": "apb",
     "match": ("proof", "witness", "evidence")},
    {"n": 10, "id": "hearing", "title": "The hearing",
     "what": "The trial itself: what happens in the room, and what the judge can and cannot do.",
     "court_page": "pc-room", "guide": "cjc-family", "person": "duty",
     "match": ("hearing", "trial")},
    {"n": 11, "id": "order", "title": "The order",
     "what": "What the judge decides is written down as an order. Read it carefully.",
     "court_page": "pc-orders", "guide": "bcfl-open", "person": "counter",
     "match": ("order",)},
    {"n": 12, "id": "after", "title": "After: enforce, change or appeal",
     "what": "An order can be enforced, changed when things change, or appealed — each in its own time limit.",
     "court_page": "pc-enforce", "guide": "bcfl-open", "person": "legalaid",
     "match": ("enforce", "change the order", "appeal", "after the order")},
]

WHAT_IF = [
    {"situation": "You never reply",
     "rule_ref": "Provincial Court Family Rules 31 and 32",
     "line": "The case can go ahead without you, and orders can be made in your absence."},
    {"situation": "You miss a date",
     "rule_ref": "Provincial Court Family Rules 148",
     "line": "The judge can make orders without you, or dismiss your application."},
    {"situation": "You can't find them to serve the papers",
     "rule_ref": "Provincial Court Family Rules 182",
     "line": "You can ask the court for another way to serve, called alternative service."},
    {"situation": "You left something out",
     "rule_ref": "Provincial Court Family Rules 188",
     "line": "You can ask to change a document you filed."},
    {"situation": "You need more time",
     "rule_ref": "Provincial Court Family Rules 114",
     "line": "Ask for an adjournment. The judge decides, and it can affect costs."},
    {"situation": "A witness won't come",
     "rule_ref": "Provincial Court Family Rules 118 and 119",
     "line": "A subpoena can require a witness to come. If they still do not come, the court can act."},
]

_CHECK_TABLE = ("CREATE TABLE IF NOT EXISTS b26_map_checks ("
                "case_id TEXT NOT NULL, stop_id TEXT NOT NULL, "
                "checked_on TEXT NOT NULL, PRIMARY KEY (case_id, stop_id))")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _library_by_id():
    return {e["id"]: e for e in load_library_seed()}


def system_view(entries=None):
    """View one: the whole system, level by level, from the library."""
    entries = load_library_seed() if entries is None else entries
    view = []
    for level, purpose in LEVEL_PURPOSE.items():
        view.append({
            "level": level, "purpose": purpose,
            "entries": [
                {"id": e["id"], "name": e["name"], "what": e["note"],
                 "does_not_cover": e["not_covers"], "url": e["url"],
                 "status": e["status"]}
                for e in entries if e["level"] == level],
        })
    return view


def recorded_route_steps(db_path):
    """The steps of the newest procedure map recorded in this database,
    or [] when no route is loaded. Read-only; a missing table is []."""
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    except sqlite3.Error:
        return []
    try:
        row = conn.execute(
            "SELECT map_json FROM pe_procedure_maps "
            "ORDER BY version DESC LIMIT 1").fetchone()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    if row is None:
        return []
    try:
        steps = json.loads(row[0]).get("steps", [])
    except (ValueError, AttributeError):
        return []
    return [s for s in steps if isinstance(s, dict) and s.get("name")]


def _self_checks(db_path, case_id):
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            "SELECT stop_id, checked_on FROM b26_map_checks "
            "WHERE case_id = ?", (case_id,)).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return dict(rows)


def build_case_map(db_path, case_id):
    """View two: the twelve stops for one case, with the rule, the
    court's own page, a guide and a person to call at each stop. A slot
    with nothing in it comes back as None and is shown as empty."""
    library = _library_by_id()
    steps = list(recorded_route_steps(db_path))
    checks = _self_checks(db_path, case_id)
    stops = []
    without_rule = []
    for stop in STOPS:
        rule = None
        for step in list(steps):
            name = step["name"].lower()
            if any(word in name for word in stop["match"]):
                rule = {"name": step["name"],
                        "needs": step.get("needs", [])}
                steps.remove(step)
                break
        if rule is None:
            without_rule.append(stop["id"])
        court_page = library.get(stop["court_page"])
        guide = library.get(stop["guide"])
        stops.append({
            "n": stop["n"], "id": stop["id"], "title": stop["title"],
            "what": stop["what"], "rule": rule,
            "court_page": court_page, "guide": guide,
            "person": library.get(stop["person"]),
            "check_it_yourself": {
                "sources": [s["name"] for s in (court_page, guide) if s],
                "ticked_on": checks.get(stop["id"]),
            },
        })
    return {"stops": stops, "stops_without_rule": without_rule,
            "what_if": WHAT_IF}


def record_self_check(db_path, case_id, stop_id, checked_on):
    """Tick one stop's 'Check it yourself' with the date it was checked.
    Raises ValueError for an unknown stop or a date that is not
    YYYY-MM-DD."""
    if stop_id not in {s["id"] for s in STOPS}:
        raise ValueError("unknown stop %r" % stop_id)
    if not _DATE.match(checked_on or ""):
        raise ValueError("checked_on must be a date written YYYY-MM-DD")
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.execute(_CHECK_TABLE)
            conn.execute(
                "INSERT OR REPLACE INTO b26_map_checks "
                "(case_id, stop_id, checked_on) VALUES (?, ?, ?)",
                (case_id, stop_id, checked_on))
    finally:
        conn.close()
    return {"case_id": case_id, "stop_id": stop_id,
            "checked_on": checked_on}


def _slot(label, entry):
    if entry is None:
        return ('<p class="map-slot"><strong>%s:</strong> '
                'Nothing here yet.</p>' % label)
    return ('<p class="map-slot"><strong>%s:</strong> '
            '<a href="%s">%s</a> — %s</p>'
            % (label, entry["url"], entry["name"], entry["note"]))


def map_page_html(model):
    """The map as one phone-size page fragment: both views, empty slots
    shown as empty, buttons at least 48 px tall, nothing wider than the
    screen."""
    parts = ['<section class="map" style="max-width:100%">',
             "<h2>Your case, start to finish</h2>"]
    for stop in model["stops"]:
        parts.append('<article class="map-stop">')
        parts.append("<h3>Stop %d: %s</h3>" % (stop["n"], stop["title"]))
        parts.append("<p>%s</p>" % stop["what"])
        if stop["rule"] is None:
            parts.append('<p class="map-slot"><strong>The rule:</strong> '
                         "Nothing here yet — no rule is loaded for this "
                         "stop.</p>")
        else:
            parts.append('<p class="map-slot"><strong>The rule:</strong> '
                         "%s</p>" % stop["rule"]["name"])
        parts.append(_slot("The court's own page", stop["court_page"]))
        parts.append(_slot("A guide", stop["guide"]))
        parts.append(_slot("A person to call", stop["person"]))
        check = stop["check_it_yourself"]
        ticked = ("Ticked on %s." % check["ticked_on"] if check["ticked_on"]
                  else "Not ticked yet.")
        parts.append('<p class="map-slot"><strong>Check it yourself:'
                     "</strong> %s. %s</p>"
                     % (" and ".join(check["sources"]), ticked))
        parts.append('<button type="button" data-stop="%s" '
                     'style="min-height:48px;min-width:48px">'
                     "Tick: I checked this stop</button>" % stop["id"])
        parts.append("</article>")
    parts.append("<h2>What if…</h2>")
    for item in model["what_if"]:
        parts.append("<p><strong>%s</strong> (%s): %s</p>"
                     % (item["situation"], item["rule_ref"], item["line"]))
    parts.append("<h2>The whole system</h2>")
    for level in system_view():
        parts.append("<h3>%s</h3><p>%s</p><ul>" % (level["level"],
                                                    level["purpose"]))
        for e in level["entries"]:
            parts.append('<li><a href="%s">%s</a> — %s</li>'
                         % (e["url"], e["name"], e["what"]))
        parts.append("</ul>")
    parts.append("</section>")
    return "".join(parts)


# ---------------------------------------------------------------- B26 job 1c: step assignment by earliest match (apccs #606)
# The first real route has more than one step for some stops (apply and
# reply both belong to stop 4; witnesses and experts both belong to
# stop 9). A step now goes to the stop whose match word appears earliest
# in the step's name, and a stop with several steps shows them together.
# The function below replaces build_case_map; the original stays above.

def _assign_steps(stops, steps):
    """Assign each recorded step to one stop: the stop whose match word
    appears earliest in the step's name (ties go to the earlier stop).
    Returns {stop_id: [step, ...]} in route order."""
    assigned = {stop["id"]: [] for stop in stops}
    for step in steps:
        name = step["name"].lower()
        best = None
        for stop in stops:
            hits = [name.find(word) for word in stop["match"]]
            hits = [h for h in hits if h >= 0]
            if hits and (best is None or min(hits) < best[0]):
                best = (min(hits), stop["id"])
        if best is not None:
            assigned[best[1]].append(step)
    return assigned


def build_case_map(db_path, case_id):
    """View two, with the 1c step assignment: the twelve stops for one
    case, each stop's rules combined from every recorded step that
    belongs to it."""
    library = _library_by_id()
    steps = recorded_route_steps(db_path)
    assigned = _assign_steps(STOPS, steps)
    checks = _self_checks(db_path, case_id)
    stops = []
    without_rule = []
    for stop in STOPS:
        mine = assigned[stop["id"]]
        if mine:
            rule = {"name": " · ".join(s["name"] for s in mine),
                    "needs": [need for s in mine
                              for need in s.get("needs", [])]}
        else:
            rule = None
            without_rule.append(stop["id"])
        court_page = library.get(stop["court_page"])
        guide = library.get(stop["guide"])
        stops.append({
            "n": stop["n"], "id": stop["id"], "title": stop["title"],
            "what": stop["what"], "rule": rule,
            "court_page": court_page, "guide": guide,
            "person": library.get(stop["person"]),
            "check_it_yourself": {
                "sources": [s["name"] for s in (court_page, guide) if s],
                "ticked_on": checks.get(stop["id"]),
            },
        })
    return {"stops": stops, "stops_without_rule": without_rule,
            "what_if": WHAT_IF}
