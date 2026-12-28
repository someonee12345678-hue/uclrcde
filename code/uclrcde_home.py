"""A home page for the case (B26 job 2a, apccs #607): "Ask in your own
words", the court-word list and who's who.

The Ask box takes everyday words and finds the rule that governs them:

  - the person's question is matched against the 40 plain-word entries
    below (copied word for word from apccs #607), which translate
    everyday words into the law's words;
  - the law's words are searched over the case's locked passages with
    uclrcde_passages.search_passages, and the passages the matched
    entries point at are put first;
  - the answer shows the top three: the rule in its own words with its
    number and date, what it means in plain words (which everyday words
    led to which legal words), the guide that explains it, and a person
    who can help;
  - the list is loaded into the passage term catalog (add_term) as
    UNCERTIFIED: every match is shown as "not checked" until a person
    certifies it with certify_term. Software never certifies;
  - a question that asks what a judge will decide, or what the person
    should choose, is refused in plain words;
  - a question that finds nothing is answered with "nothing fits", the
    map and a person to call — never a guess — and the question is kept
    on the phone so the person can send it through the feedback link,
    with names taken out first. That is how the list grows.

The corpus this searches is whatever locked law the case database
holds (today: the route extracts loaded by uclrcde_route). The 40
questions in QUESTIONS_40 are the issue's own test set; the test file
builds its corpus from the issue's data plus the real extracts in
uclrcde_route, and says so.
"""

from __future__ import annotations

import datetime
import re
import sqlite3
from contextlib import closing

import uclrcde_core as core
import uclrcde_passages as passages
from uclrcde_directory import load_library_seed

_FAMILY_NAMES = {
    "pcfr": ("Provincial Court Family Rules", "Rule"),
    "fla": ("Family Law Act", "Section"),
}
_GUIDE_ID = {"pcfr": "jpboyd", "fla": "jpboyd"}
_PERSON_ID = {"pcfr": "duty", "fla": "duty"}
_NO_MATCH_PERSON_ID = "fjc"

# Questions that ask for a prediction or a choice are refused in plain
# words: the app shows rules, it does not decide cases and it does not
# tell a person what to choose (batch rule 8; apccs #607 test list).
_OUTCOME_PATTERNS = (
    r"\bwhat will the judge decide\b",
    r"\bwill the judge\b.*\b(decide|rule|order|give|let|make)\b",
    r"\bwill i (win|lose)\b.*\b(case|trial|hearing|custody|kids|children)\b",
    r"\bshould i\b",
    r"\bwhat should i do\b",
    r"\bdo you think\b.*\b(judge|court)\b",
)

_STOPWORDS = {
    "what", "when", "where", "which", "who", "how", "can", "could", "do",
    "does", "did", "is", "are", "was", "were", "the", "a", "an", "to",
    "of", "in", "on", "for", "and", "or", "my", "me", "i", "you", "it",
    "its", "this", "that", "with", "from", "at", "be", "been", "have",
    "has", "will", "would", "should", "there", "here", "about", "into",
    "if", "but", "not", "no", "yes", "so", "than", "then", "them",
    "they", "he", "she", "we", "our", "your", "his", "her", "their",
    "get", "got", "make", "made", "take", "go", "going", "want", "need",
    "know", "like", "just", "out", "up", "down", "over", "after",
    "before", "now", "back", "one", "two",
}

_UNANSWERED_TABLE = """
CREATE TABLE IF NOT EXISTS home_unanswered (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    question TEXT NOT NULL,
    kind TEXT NOT NULL,
    recorded_on TEXT NOT NULL
)
"""


def _ref_parts(ref: str) -> tuple[str, str]:
    """'pcfr-163_1' -> ('pcfr', '163.1'); 'fla-003' -> ('fla', '3')."""
    family, _, section = ref.partition("-")
    section = section.replace("_", ".")
    if section.isdigit():
        section = str(int(section))
    return family, section


def _passage_ref(doc_id: str, section: str) -> str | None:
    """The question-table ref for a passage, or None when the document
    is not one of the two laws the table names."""
    doc = doc_id.upper()
    if doc.startswith("PCFR"):
        family = "pcfr"
    elif doc.startswith("FLA"):
        family = "fla"
    else:
        return None
    section = (section or "").strip()
    if not section:
        return None
    number = section.split()[0].rstrip(".,")
    if number.replace(".", "").isdigit():
        if "." in number:
            return f"{family}-{number.replace('.', '_')}"
        return f"{family}-{int(number):03d}"
    return None


def _library_entry(entry_id: str) -> dict | None:
    for entry in load_library_seed():
        if entry.get("id") == entry_id:
            return {"id": entry_id, "name": entry.get("name"),
                    "kind": entry.get("kind"), "url": entry.get("url"),
                    "phone": entry.get("phone") or ""}
    return None


def _normalize_words(text: str) -> str:
    """Apostrophes removed, so words typed the way people type them on a
    phone ('wont', 'cant', 'dont') meet patterns written with them
    (\"won't\", \"can't\", \"don't\") — both sides are normalized."""
    return text.replace("'", "").replace("’", "")


def match_entries(question: str) -> list[dict]:
    """The plain-word entries whose pattern matches the question, in
    list order. Each comes back with its list position as 'index'."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be non-empty text")
    plain = _normalize_words(question)
    found = []
    for index, entry in enumerate(PLAIN_WORD_ENTRIES):
        if re.search(_normalize_words(entry["pattern"]), plain, re.IGNORECASE):
            found.append({**entry, "index": index})
    return found


def _entry_certified(db_path, entry: dict) -> bool:
    """True only when a person has certified this entry's term in the
    passage catalog. The list ships uncertified, so this is False until
    certify_term is called by a person."""
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT MAX(certified) FROM psg_terms WHERE term = ?",
            (entry["words"],)).fetchone()
        return bool(row and row[0])
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def load_plain_word_list(db_path, case_id: str) -> dict:
    """Load the 40 entries into the passage term catalog as uncertified
    terms (uclrcde_passages.add_term), tied to the passages the entries
    point at. Entries whose rules are not in this case's locked passages
    are counted and skipped, never invented. Loading twice loads nothing
    the second time."""
    conn = core.open_uclrcde_db(db_path)
    try:
        rows = conn.execute(
            "SELECT passage_id, doc_id, section FROM psg_passages WHERE case_id = ?",
            (case_id,)).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    by_ref: dict[str, list[int]] = {}
    for passage_id, doc_id, section in rows:
        ref = _passage_ref(doc_id, section)
        if ref:
            by_ref.setdefault(ref, []).append(passage_id)
    loaded = 0
    already = 0
    skipped = []
    for entry in PLAIN_WORD_ENTRIES:
        targets = [ref for ref in entry["targets"] if ref in by_ref]
        if not targets:
            skipped.append(entry["everyday"])
            continue
        for ref in targets:
            for passage_id in by_ref[ref]:
                conn = core.open_uclrcde_db(db_path)
                try:
                    found = conn.execute(
                        "SELECT 1 FROM psg_terms WHERE term = ? AND passage_id = ?",
                        (entry["words"], passage_id)).fetchone()
                except sqlite3.Error:
                    found = True
                finally:
                    conn.close()
                if found:
                    already += 1
                    continue
                passages.add_term(db_path, entry["words"], [entry["everyday"]], passage_id)
                loaded += 1
    return {"status": "LOADED", "terms_added": loaded, "already_loaded": already,
            "entries_without_passages": skipped, "certified": False,
            "shown_as": "not checked"}


def _record_unanswered(db_path, case_id: str, question: str, kind: str, on: str) -> None:
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.executescript(_UNANSWERED_TABLE)
            conn.execute(
                "INSERT INTO home_unanswered (case_id, question, kind, recorded_on)"
                " VALUES (?, ?, ?, ?)", (case_id, question, kind, on))
    finally:
        conn.close()


def unanswered_questions(db_path, case_id: str) -> dict:
    """The questions that found nothing, kept on the phone (apccs #607,
    2a point 4)."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_UNANSWERED_TABLE)
        rows = conn.execute(
            "SELECT question, kind, recorded_on FROM home_unanswered"
            " WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()
        return {"status": "OK", "questions": [
            {"question": q, "kind": kind, "recorded_on": on} for q, kind, on in rows]}
    finally:
        conn.close()


def feedback_payload(db_path, case_id: str) -> dict:
    """The kept questions, ready to send through the feedback link.
    A question the privacy check flags is left out, with the reason:
    names and private details come out first (apccs #607, 2a point 4)."""
    import uclrcde_privacy as privacy

    settings = privacy.load_privacy_settings("{}")
    kept = unanswered_questions(db_path, case_id)["questions"]
    send, left_out = [], []
    for item in kept:
        check = privacy.find_personal_information(item["question"], settings)
        if check["clean"]:
            send.append(item["question"])
        else:
            left_out.append({"question": item["question"],
                             "reason": "Take names and private details out first, then send it."})
    return {"status": "OK", "send": send, "left_out": left_out}


def _map_offer(db_path, case_id: str) -> dict:
    """The map, offered when nothing fits: the twelve stop titles from
    the case map (uclrcde_map), which works with no route loaded."""
    try:
        import uclrcde_map as cmap

        model = cmap.build_case_map(db_path, case_id)
        return {"stops": [stop["title"] for stop in model["stops"]],
                "stops_without_rule": model["stops_without_rule"]}
    except Exception:
        return {"stops": [], "stops_without_rule": []}


def _stem_words(text: str) -> set[str]:
    """Crude stems for the no-guess check: the passage index stems
    words (porter), so the check does too, roughly — 'changed' in a
    question must be able to meet 'changing' in a rule."""
    stems = set()
    for word in passages._words(text):
        for suffix in ("ing", "ed", "es", "d", "s"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[: -len(suffix)]
                break
        stems.add(word)
    return stems


def ask_in_your_own_words(db_path, case_id: str, question: str, *,
                          today: str | None = None) -> dict:
    """One question in everyday words -> the top three rules, or a
    plain refusal, or an honest 'nothing fits' with the map and a
    person to call. See the module docstring for the whole flow."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be non-empty text")
    on = today or datetime.date.today().isoformat()
    person = _library_entry(_NO_MATCH_PERSON_ID)
    for pattern in _OUTCOME_PATTERNS:
        if re.search(pattern, question, re.IGNORECASE):
            _record_unanswered(db_path, case_id, question, "refused_outcome", on)
            return {
                "status": "REFUSED",
                "message": ("I can't say what a judge will decide, and I can't tell you "
                            "what to choose. No app can. What I can do is show you the "
                            "rules that are stored on this phone, in the law's own words, "
                            "and point you to a person who can help."),
                "map": _map_offer(db_path, case_id), "person": person,
                "recorded": True}
    entries = match_entries(question)
    load_plain_word_list(db_path, case_id)
    query = " ".join(entry["words"] for entry in entries) if entries else question
    found = passages.search_passages(db_path, case_id, query, limit=25)
    conn = core.open_uclrcde_db(db_path)
    try:
        case_of = {pid: cid for pid, cid in conn.execute(
            "SELECT passage_id, case_id FROM psg_passages").fetchall()}
    finally:
        conn.close()
    hits = []
    for hit in found["results"]:
        if case_of.get(hit["passage_id"]) != case_id:
            continue
        ref = _passage_ref(hit["doc_id"], hit["section"])
        if ref:
            hits.append({**hit, "ref": ref})
    if not entries:
        # No entry matched, so nothing translated the question: a bare
        # word overlap is a guess, and the app never guesses. A rule is
        # only shown when its text shares at least two of the
        # question's own content words.
        content = _stem_words(question) - _STOPWORDS
        hits = [hit for hit in hits
                if len(content & _stem_words(hit["text"])) >= 2]
    # Order: a rule several matched entries point at comes first (the
    # entries agree on it), then the search's own order. Rules no entry
    # points at keep their search order, after the pointed-at rules.
    backing: dict[str, int] = {}
    for entry in entries:
        for ref in entry["targets"]:
            backing[ref] = backing.get(ref, 0) + 1
    hits.sort(key=lambda hit: (0, -backing[hit["ref"]]) if hit["ref"] in backing
              else (1, 0))
    seen: set[str] = set()
    top = []
    for hit in hits:
        if hit["ref"] in seen:
            continue
        seen.add(hit["ref"])
        top.append(hit)
        if len(top) == 3:
            break
    matched = [{"everyday": entry["everyday"], "laws_words": entry["words"],
                "certified": _entry_certified(db_path, entry),
                "shown_as": "certified" if _entry_certified(db_path, entry) else "not checked"}
               for entry in entries]
    if not top:
        _record_unanswered(db_path, case_id, question, "no_match", on)
        return {
            "status": "NO_MATCH",
            "message": ("Nothing in the rules stored on this phone fits that question. "
                        "I won't guess. The map shows the whole case, and a person can "
                        "help. Your question is kept on this phone, so you can send it "
                        "through the feedback link — with names taken out first — and "
                        "that is how the word list grows."),
            "matched": matched, "answers": [],
            "map": _map_offer(db_path, case_id), "person": person,
            "recorded": True}
    answers = []
    for hit in top:
        family, _section = _ref_parts(hit["ref"])
        law_name, kind_word = _FAMILY_NAMES[family]
        number = hit["section"].split()[0].rstrip(".,") if hit["section"] else ""
        via = None
        for entry, shown in zip(entries, matched):
            if hit["ref"] in entry["targets"]:
                via = shown
                break
        answers.append({
            "ref": hit["ref"],
            "rule": f"{law_name}, {kind_word.lower()} {number}",
            "pinpoint": hit["pinpoint"],
            "text": hit["text"],
            "date": hit["in_force_from"] or "date not recorded",
            "in_force_to": hit["in_force_to"],
            "matched_via": via,
            "guide": _library_entry(_GUIDE_ID[family]),
            "person": _library_entry(_PERSON_ID[family]),
        })
    return {"status": "OK", "question": question, "matched": matched,
            "answers": answers, "notice": core.LEGAL_INFORMATION_NOTICE}
# ------------------------------------------------------------------
# Data from apccs #607, copied word for word from the issue: the 40
# plain-word entries (pattern -> the law's words) and the 40 questions
# with the right rules written down before any search was run. Each
# entry's targets are the right rules of the questions its pattern
# matches in that table (an entry can serve several questions).
# Entry 39 (punish / fine / jail) matches no question in the table, so
# it has no targets; it still translates words for the search.
PLAIN_WORD_ENTRIES = [
    {"pattern": '\\banswer(ed|ing|s)?\\b|\\breply|\\brespond', "words": 'reply application about a family law matter file a reply form 6 30 days no reply filed',
     "everyday": 'answer the papers', "targets": ['fla-200', 'pcfr-028', 'pcfr-031', 'pcfr-032', 'pcfr-038', 'pcfr-054']},
    {"pattern": '\\b(got|given|handed|received|gave)\\b.*\\b(papers|documents)|\\b(papers|documents)\\b.*\\b(got|given|handed|received)', "words": 'served service certificate of service proving service',
     "everyday": 'got the papers', "targets": ['pcfr-027', 'pcfr-028', 'pcfr-183', 'pcfr-184']},
    {"pattern": '\\b(hand|give|deliver|drop off|send|mail)\\b.*\\b(papers|documents|them|to)\\b', "words": 'personal service ordinary service serve serving',
     "everyday": 'hand the papers over', "targets": ['pcfr-027', 'pcfr-176', 'pcfr-177', 'pcfr-182']},
    {"pattern": '\\bemail|\\btext\\b|\\bfacebook|\\bmessage', "words": 'alternative methods of service ordinary service email',
     "everyday": 'text the papers', "targets": ['pcfr-176', 'pcfr-182']},
    {"pattern": "\\b(can't|cannot|can not) (find|reach|locate)", "words": 'alternative methods of service unable to serve',
     "everyday": "can't find the other parent", "targets": ['pcfr-182']},
    {"pattern": '\\bprove (they|he|she|it).*(got|served|received)|\\bproof (of|they)', "words": 'proving service certificate of service',
     "everyday": 'prove they got', "targets": ['pcfr-027', 'pcfr-183', 'pcfr-184']},
    {"pattern": '\\bcourthouse|\\bwhich court|\\bwhere do i (go|file)|\\bwhat city', "words": 'registry which registry to use nearest child resides',
     "everyday": 'which courthouse', "targets": ['pcfr-007']},
    {"pattern": '\\bparenting (class|course)|\\bclass\\b|\\bcourse\\b', "words": 'parenting education program completing',
     "everyday": 'parenting class', "targets": ['pcfr-010', 'pcfr-017', 'pcfr-100']},
    {"pattern": '\\bsettle|\\bdeal\\b|\\bagree|\\bcompromise|\\bwork it out|\\bmediat', "words": 'agreement or resolution consent order consensual dispute resolution',
     "everyday": 'try to settle', "targets": ['fla-219', 'pcfr-008', 'pcfr-010', 'pcfr-018', 'pcfr-052', 'pcfr-081', 'pcfr-082', 'pcfr-084', 'pcfr-085']},
    {"pattern": '\\bofficial\\b|\\bboth agree|\\bwe agree', "words": 'applying for consent orders filing agreements',
     "everyday": 'make it official', "targets": ['fla-219', 'pcfr-052', 'pcfr-081', 'pcfr-082', 'pcfr-084']},
    {"pattern": '\\bscared|\\bafraid|\\bfear|\\bviolen|\\babus|\\bthreat|\\bsafe', "words": 'protection order family violence protection orders without notice',
     "everyday": 'get protection', "targets": ['fla-183', 'fla-186', 'pcfr-012', 'pcfr-014', 'pcfr-019', 'pcfr-066', 'pcfr-067', 'pcfr-068']},
    {"pattern": '\\bsame room|\\bin a room|\\bsit (with|across|in)|\\bface to face', "words": 'consensual dispute resolution not required to comply family violence',
     "everyday": 'sit in a room', "targets": ['pcfr-012', 'pcfr-019']},
    {"pattern": "\\bmiss(ed)?\\b|\\bdidn't show|\\bnot show|\\bforgot (my|the) (date|court)|\\bdon't go\\b", "words": 'failure of party to attend court appearance orders made in absence of a party',
     "everyday": 'miss my court date', "targets": ['fla-200', 'pcfr-054', 'pcfr-148', 'pcfr-149']},
    {"pattern": "\\bignore|\\bdo nothing|\\bdon't (answer|reply|respond)|\\bnever (answered|replied|responded)", "words": 'if no reply filed orders made in the absence of a party',
     "everyday": "don't answer", "targets": ['fla-200', 'pcfr-031', 'pcfr-032', 'pcfr-038', 'pcfr-054']},
    {"pattern": '\\bphone\\b|\\bvideo|\\bzoom|\\bteams\\b|\\bremote|\\bfrom home', "words": 'method of attendance different method of attendance electronic communication',
     "everyday": 'by phone', "targets": ['pcfr-163_1', 'pcfr-164']},
    {"pattern": '\\blawyer', "words": "party's lawyer lawyer for limited purpose",
     "everyday": 'bring a lawyer', "targets": ['pcfr-044', 'pcfr-163']},
    {"pattern": '\\bfix\\b|\\bforgot to (put|add|say)|\\bleft (it )?out|\\bmade a mistake in|\\badd something', "words": 'changing filed application reply change',
     "everyday": 'fix my papers', "targets": ['pcfr-188', 'pcfr-189']},
    {"pattern": '\\bdrop\\b|\\bcancel the (case|whole)|\\bstop the case|\\bwithdraw|\\bgive up', "words": 'discontinuing an application notice of discontinuance',
     "everyday": 'drop the case', "targets": ['pcfr-191']},
    {"pattern": '\\bwitness', "words": 'attendance of witnesses subpoena witness does not comply',
     "everyday": "witness won't come", "targets": ['pcfr-118', 'pcfr-119']},
    {"pattern": '\\bmore time|\\bdelay|\\bpostpone|\\bput off|\\bnot ready|\\bpush back', "words": 'adjourning trial date adjourn',
     "everyday": 'more time', "targets": ['pcfr-114']},
    {"pattern": '\\bbefore (the )?trial|\\bget ready|\\bprepare', "words": 'trial readiness statement trial preparation conference',
     "everyday": 'more time', "targets": ['pcfr-110', 'pcfr-112', 'pcfr-114']},
    {"pattern": '\\bdoctor|\\bcounsell?or|\\btherapist|\\bappraiser|\\bexpert|\\breport', "words": "expert's report requirements section 211 reports",
     "everyday": "doctor's report", "targets": ['pcfr-116', 'pcfr-120']},
    {"pattern": '\\bchild\\b.*\\b(talk|say|speak|want|ask)|\\b(talk|speak|listen) to (my|the|our) (child|kid|son|daughter)', "words": "child's views child's evidence how child's evidence is received",
     "everyday": 'talk to my child', "targets": ['fla-202', 'fla-211', 'pcfr-115', 'pcfr-161']},
    {"pattern": '\\boriginal|\\bcopy\\b|\\bcopies', "words": 'copies permissible instead of originals additional copies',
     "everyday": 'use copies', "targets": ['pcfr-165']},
    {"pattern": '\\bincome|\\bearn|\\bmoney|\\bpay ?stub|\\btax return|\\bsalary|\\bbank', "words": 'financial statement financial information duty to disclose disclosure',
     "everyday": 'hiding money', "targets": ['fla-005', 'fla-212', 'fla-213', 'pcfr-003', 'pcfr-020']},
    {"pattern": "\\bhid(e|ing|den)|\\blying about (money|income)|\\bwon't (show|tell)", "words": 'duty to disclose full and true information orders respecting disclosure enforcing disclosure',
     "everyday": 'hiding money', "targets": ['fla-005', 'fla-212', 'fla-213']},
    {"pattern": '\\bkids? live|\\bcustody|\\bwho gets|\\bwhere (do )?the (kids|children)|\\blook at to decide', "words": 'best interests of child parenting arrangements parenting time guardian',
     "everyday": 'where the kids live', "targets": ['fla-037', 'fla-038', 'fla-045']},
    {"pattern": '\\bmov(e|ing) (away|out|to)|\\brelocat|\\bleave (town|the province)', "words": 'relocation notice of relocation change residence of child',
     "everyday": 'move away', "targets": ['fla-046', 'fla-065', 'fla-066', 'fla-067', 'fla-068', 'fla-069', 'pcfr-080']},
    {"pattern": "\\bwon't let (me|us)|\\bkeep(s|ing)? (the kids|my kids|them) from|\\brefus\\w* (me|to let)", "words": 'denial of parenting time or contact wrongful denial',
     "everyday": 'let me see the kids', "targets": ['fla-061', 'fla-062', 'fla-063']},
    {"pattern": '\\bchange (the|an|my) order|\\border be changed|\\bthings (have )?changed|\\bchanged later', "words": 'changing suspending or terminating orders change in circumstances',
     "everyday": 'order be changed', "targets": ['fla-047', 'fla-060', 'fla-152', 'fla-167', 'fla-215']},
    {"pattern": '\\bnot (following|obeying|doing)|\\bbreak(s|ing)? the order|\\bignor\\w* the order|\\bwhat the order says', "words": 'enforcing orders enforcement non-compliance failure to comply with order',
     "everyday": 'what the order says', "targets": ['fla-061', 'fla-188', 'fla-228', 'fla-230', 'fla-231', 'pcfr-135']},
    {"pattern": '\\border\\b.*\\bwrong|\\bwrong\\b.*\\border|\\btypo|\\bspelling', "words": 'correction of orders clerical mistake omission',
     "everyday": 'order is wrong', "targets": ['pcfr-170']},
    {"pattern": '\\border (start|begin|take effect)|\\bwhen (does|do|is) (the|an) order', "words": 'effective date of orders',
     "everyday": 'order start', "targets": ['pcfr-167']},
    {"pattern": '\\bjudge\\b.*\\b(wrong|mistake|unfair)|\\bdisagree with the (judge|decision)|\\bappeal', "words": 'appeals from provincial court orders appeal to the supreme court 40 days',
     "everyday": 'judge got it wrong', "targets": ['fla-233']},
    {"pattern": '\\b(who|can) .*\\b(see|look|read|access)\\b.*\\b(file|papers|records)', "words": 'who can search court files search a registry file',
     "everyday": 'look at my court file', "targets": ['pcfr-174']},
    {"pattern": '\\bwithout (the other|them|him|her|telling|my ex).*know|\\bwithout (telling|notice)|\\bsecret|\\bbehind', "words": 'without notice order without notice or attendance',
     "everyday": 'without the other person knowing', "targets": ['fla-186', 'pcfr-065', 'pcfr-067', 'pcfr-078']},
    {"pattern": '\\bfirst (meeting|appearance|time in front)|\\bwhat happens (at|when i)', "words": 'family management conference purpose of family management conference',
     "everyday": 'first meeting', "targets": ['pcfr-036', 'pcfr-046', 'pcfr-048', 'pcfr-050', 'pcfr-052', 'pcfr-053']},
    {"pattern": '\\blived together|\\bliving together|\\bcommon[- ]law|\\bmarried', "words": 'spouses marriage-like relationship lived with another person continuous period',
     "everyday": 'lived together', "targets": ['fla-003']},
    {"pattern": '\\bfor nothing|\\bwast(e|ing)|\\bharass\\w* .*court|\\bover and over|\\bdragging|\\bkeeps? taking me', "words": 'misuse of court process frivolous trivial vexatious',
     "everyday": 'dragging me back', "targets": ['fla-221']},
    {"pattern": '\\bpunish|\\bfine\\b|\\bjail|\\bconsequence', "words": 'extraordinary remedies expenses fine imprisonment',
     "everyday": 'punish / fine / jail', "targets": []},
]

QUESTIONS_40 = [
    {"set": 'dev', "question": 'How long do I have to answer the papers I got?', "typed": 'answer the papers', "right": ['pcfr-028']},
    {"set": 'dev', "question": 'Do I have to hand the papers over myself?', "typed": 'hand the papers over', "right": ['pcfr-027', 'pcfr-177', 'pcfr-176']},
    {"set": 'dev', "question": 'Which courthouse do I go to?', "typed": 'which courthouse', "right": ['pcfr-007']},
    {"set": 'dev', "question": 'Do I have to try to settle before going to court?', "typed": 'try to settle', "right": ['pcfr-018', 'pcfr-010']},
    {"set": 'dev', "question": "I'm scared of my ex. Can I get protection quickly?", "typed": 'get protection', "right": ['pcfr-066', 'pcfr-067', 'pcfr-068', 'pcfr-014', 'fla-183', 'fla-186']},
    {"set": 'dev', "question": 'What if I miss my court date?', "typed": 'miss my court date', "right": ['pcfr-148', 'pcfr-054', 'pcfr-149', 'fla-200']},
    {"set": 'dev', "question": 'Can I bring a lawyer just for one day?', "typed": 'bring a lawyer', "right": ['pcfr-163', 'pcfr-044']},
    {"set": 'dev', "question": 'I want to drop the whole thing', "typed": 'drop the case', "right": ['pcfr-191']},
    {"set": 'dev', "question": 'I need more time before the trial', "typed": 'more time', "right": ['pcfr-114']},
    {"set": 'dev', "question": "Can a doctor's or counsellor's report be used?", "typed": "doctor's report", "right": ['pcfr-120', 'pcfr-116']},
    {"set": 'dev', "question": 'Can I use copies or do I need the originals?', "typed": 'use copies', "right": ['pcfr-165']},
    {"set": 'dev', "question": 'He is hiding money', "typed": 'hiding money', "right": ['fla-005', 'fla-212', 'fla-213']},
    {"set": 'dev', "question": 'My ex wants to move away with the kids', "typed": 'move away', "right": ['fla-066', 'fla-069', 'fla-065', 'fla-067', 'fla-046', 'fla-068', 'pcfr-080']},
    {"set": 'dev', "question": 'Can the order be changed later?', "typed": 'order be changed', "right": ['fla-047', 'fla-215', 'fla-152', 'fla-060', 'fla-167']},
    {"set": 'dev', "question": 'The paper with the order on it is wrong', "typed": 'order is wrong', "right": ['pcfr-170']},
    {"set": 'dev', "question": 'I think the judge got it wrong', "typed": 'judge got it wrong', "right": ['fla-233']},
    {"set": 'dev', "question": 'Can I get an order without the other person knowing?', "typed": 'without the other person knowing', "right": ['pcfr-067', 'pcfr-078', 'pcfr-065', 'fla-186']},
    {"set": 'dev', "question": 'Do we count as married if we just lived together?', "typed": 'lived together', "right": ['fla-003']},
    {"set": 'dev', "question": 'How do I prove they got the papers?', "typed": 'prove they got', "right": ['pcfr-183', 'pcfr-027', 'pcfr-184']},
    {"set": 'dev', "question": 'Do I have to take a parenting class first?', "typed": 'parenting class', "right": ['pcfr-017', 'pcfr-100', 'pcfr-010']},
    {"set": 'test', "question": "What happens if I don't answer?", "typed": "don't answer", "right": ['pcfr-031', 'pcfr-032', 'pcfr-054', 'fla-200']},
    {"set": 'test', "question": 'The other side never answered. What now?', "typed": 'never answered', "right": ['pcfr-031', 'pcfr-032', 'pcfr-038']},
    {"set": 'test', "question": 'Can I just email or text the papers to them?', "typed": 'text the papers', "right": ['pcfr-182', 'pcfr-176']},
    {"set": 'test', "question": "I can't find the other parent to give them the papers", "typed": "can't find the other parent", "right": ['pcfr-182']},
    {"set": 'test', "question": 'Can we still make a deal after the case has started?', "typed": 'make a deal', "right": ['pcfr-008', 'pcfr-085', 'pcfr-081']},
    {"set": 'test', "question": 'Do I have to sit in a room with my ex if there was violence?', "typed": 'sit in a room', "right": ['pcfr-019', 'pcfr-012']},
    {"set": 'test', "question": 'What happens at the first meeting with the judge?', "typed": 'first meeting', "right": ['pcfr-036', 'pcfr-046', 'pcfr-048', 'pcfr-050', 'pcfr-053', 'pcfr-052']},
    {"set": 'test', "question": 'Can I go to court by phone or video?', "typed": 'by phone', "right": ['pcfr-163_1', 'pcfr-164']},
    {"set": 'test', "question": 'I forgot to put something in my papers. Can I fix it?', "typed": 'fix my papers', "right": ['pcfr-188', 'pcfr-189']},
    {"set": 'test', "question": "My witness won't come", "typed": "witness won't come", "right": ['pcfr-118', 'pcfr-119']},
    {"set": 'test', "question": 'What do I have to hand in before the trial?', "typed": 'hand in before the trial', "right": ['pcfr-110', 'pcfr-112']},
    {"set": 'test', "question": 'Will the judge talk to my child?', "typed": 'talk to my child', "right": ['pcfr-161', 'pcfr-115', 'fla-202', 'fla-211']},
    {"set": 'test', "question": 'Do I have to show how much I earn?', "typed": 'how much I earn', "right": ['pcfr-003', 'pcfr-020', 'fla-005', 'fla-212']},
    {"set": 'test', "question": 'What does the judge look at to decide where the kids live?', "typed": 'where the kids live', "right": ['fla-037', 'fla-038', 'fla-045']},
    {"set": 'test', "question": "My ex won't let me see the kids", "typed": 'let me see the kids', "right": ['fla-061', 'fla-062', 'fla-063']},
    {"set": 'test', "question": 'They are not doing what the order says', "typed": 'what the order says', "right": ['pcfr-135', 'fla-230', 'fla-231', 'fla-061', 'fla-228', 'fla-188']},
    {"set": 'test', "question": 'When does the order start?', "typed": 'order start', "right": ['pcfr-167']},
    {"set": 'test', "question": 'Who can look at my court file?', "typed": 'look at my court file', "right": ['pcfr-174']},
    {"set": 'test', "question": 'We both agree. How do we make it official?', "typed": 'make it official', "right": ['pcfr-081', 'pcfr-084', 'pcfr-082', 'pcfr-052', 'fla-219']},
    {"set": 'test', "question": 'Can they keep dragging me back to court for nothing?', "typed": 'dragging me back', "right": ['fla-221']},
]

# Twenty more questions, written for this build by a writer who had
# not seen the list above or the 40 questions (a separate worker was
# given only the topic area). The right rules were assigned from each
# question's plain meaning before any search was run. Three questions
# (child support amounts, texts as evidence, help with fees) have no
# rule in the 40 questions' rule set; their right list is empty and
# the honest answer for them is the no-match reply.
HELD_OUT_QUESTIONS = [
    {"question": 'my ex wont let me see my kids this weekend what can i do', "right": ['fla-061', 'fla-062', 'fla-063']},
    {"question": 'how much child support should he be paying for 2 kids', "right": []},
    {"question": 'my ex keeps threatening me can i get a protection order fast', "right": ['pcfr-066', 'pcfr-067', 'pcfr-068', 'pcfr-014', 'fla-183', 'fla-186']},
    {"question": 'i cant find my ex to give him the court papers now what', "right": ['pcfr-182']},
    {"question": 'i got served papers and it says i have to reply, how long do i have', "right": ['pcfr-028']},
    {"question": 'i cant make my court date can i change it or will i lose', "right": ['pcfr-114', 'pcfr-148']},
    {"question": 'the other parent keeps ignoring our court order and bringing the kids back late', "right": ['pcfr-135', 'fla-230', 'fla-231', 'fla-061', 'fla-228', 'fla-188']},
    {"question": 'i lost my job can i get my support order changed to pay less', "right": ['fla-047', 'fla-215', 'fla-152', 'fla-060', 'fla-167']},
    {"question": 'i want to move to alberta with my daughter does her dad have to agree', "right": ['fla-066', 'fla-069', 'fla-065', 'fla-067', 'fla-046', 'fla-068', 'pcfr-080']},
    {"question": 'how do i get a copy of everything in my court file', "right": ['pcfr-174']},
    {"question": 'can my mom come to court and tell the judge what shes seen', "right": ['pcfr-118', 'pcfr-119']},
    {"question": 'can i show the judge texts and screenshots from my phone', "right": []},
    {"question": 'my ex wont show me his pay stubs how do i know what he makes', "right": ['fla-005', 'fla-212', 'fla-213', 'pcfr-003', 'pcfr-020']},
    {"question": 'we agree on everything now do we still have to go to court', "right": ['pcfr-081', 'pcfr-084', 'pcfr-082', 'fla-219']},
    {"question": 'the judge made a decison i think is wrong can i appeal it', "right": ['fla-233']},
    {"question": 'i need to start a family case where do i even begin what papers do i fill out', "right": ['pcfr-007']},
    {"question": 'does my ex have to help pay me too not just the kids we were together 9 years', "right": ['fla-003']},
    {"question": 'my ex took the kids and wont bring them back can i get an urgent hearing', "right": ['fla-061', 'fla-062', 'pcfr-067', 'fla-186']},
    {"question": 'i have no money for a lawyer or court fees is there help or a way to pay less', "right": []},
    {"question": 'my son is 13 and refuses to go to his dads what am i suposed to do', "right": ['fla-202', 'fla-211', 'pcfr-161']},
]


# ------------------------------------------------------------------
# The word list (apccs #607, 2a point 5): tap a court word to see what
# it means. "Served", "applicant" and "hearsay" come first. The plain
# meanings are the app's own words; the court's own glossary is linked
# on every entry for the checked wording, and every entry is marked
# NOT CHECKED against that page.
_GLOSSARY_SOURCE = {
    "name": "Glossary and court jargon — BC Provincial Court",
    "url": "https://provincialcourt.bc.ca/navigating-court-case/information-all-types-cases/courtroom-basics/glossary-and-court-jargon",
}

GLOSSARY = [
    {"word": "served",
     "meaning": "The papers were given to the other person in the way the rules say, so the court counts them as delivered."},
    {"word": "applicant",
     "meaning": "The person who starts a case, or who asks the court for an order."},
    {"word": "hearsay",
     "meaning": "Words from a person who is not there to be questioned, offered as proof they are true. A letter from someone who is not in court is usually hearsay."},
    {"word": "respondent",
     "meaning": "The person who is answering a case or an application started by someone else."},
    {"word": "application",
     "meaning": "Asking the court for an order, in the court's form, before or during a case."},
    {"word": "reply",
     "meaning": "The written answer to an application, in the court's form, filed within the time the rules give."},
    {"word": "order",
     "meaning": "What the judge decides, written down. An order must be followed until a court changes it."},
    {"word": "affidavit",
     "meaning": "A written statement the person swears or affirms is true. It can be used as evidence."},
    {"word": "subpoena",
     "meaning": "A court paper that requires a witness to come to a hearing or trial."},
    {"word": "adjournment",
     "meaning": "Putting a court date off to another day. Only the court can grant one."},
    {"word": "registry",
     "meaning": "The court office that receives and keeps the papers in a case, and stamps them as filed."},
    {"word": "consent order",
     "meaning": "An order both sides agree to, which the court records. It has the same force as any other order."},
]


def glossary() -> dict:
    """The word list, each word with its plain meaning and the court's
    own glossary linked. Meanings are NOT CHECKED against that page."""
    return {"status": "OK", "source": _GLOSSARY_SOURCE, "words": [
        {**entry, "source_name": _GLOSSARY_SOURCE["name"],
         "source_url": _GLOSSARY_SOURCE["url"], "status": "NOT CHECKED"}
        for entry in GLOSSARY]}


# ------------------------------------------------------------------
# Who's who (apccs #607, 2a point 6): for each person in a case, what
# they can tell you and what they can't. General information in plain
# words, not a description of any one real person.
WHOS_WHO = [
    {"role": "judge",
     "can_tell_you": "The decision in your case and the reasons for it, and how the hearing will run.",
     "cannot_tell_you": "Legal advice, or what you should ask for. A judge can't meet you alone about the case."},
    {"role": "clerk",
     "can_tell_you": "Whether your papers are filed, your court dates, and what is in the court file.",
     "cannot_tell_you": "What the judge will decide, or what you should write in your forms."},
    {"role": "registry",
     "can_tell_you": "How filing works: which form, what it costs, where and by when to file it.",
     "cannot_tell_you": "Legal advice, or whether your case is a good one."},
    {"role": "sheriff",
     "can_tell_you": "How papers are served and how some orders are carried out.",
     "cannot_tell_you": "Advice about your case, or a change to any order. Only a judge can change an order."},
    {"role": "duty counsel",
     "can_tell_you": "Free, short legal advice at the courthouse for people without a lawyer, and what your options are.",
     "cannot_tell_you": "Usually they can't be your lawyer for the whole case."},
    {"role": "family justice counsellor",
     "can_tell_you": "Free help with parenting and support questions, and mediation, at a Family Justice Centre.",
     "cannot_tell_you": "They can't make court orders or speak for you in court."},
    {"role": "the other side's lawyer",
     "can_tell_you": "What their client is asking for, and offers to settle.",
     "cannot_tell_you": "Advice for you. They work for the other side only, never for you."},
]


def whos_who() -> dict:
    """Who's who in a case: what each person can and can't tell you."""
    return {"status": "OK", "people": WHOS_WHO}


# ------------------------------------------------------------------
# The rest of the home page (apccs #607, 2b): you are here, the case
# list with close and reopen, the restart file, the chat-length
# warning, and research branches.
#
# "You are here" is composed from pieces that already keep the truth:
# the case map (uclrcde_map) for the twelve stops, the route view
# (uclrcde_ui_route.build_route_view) for where the person is on the
# loaded route, and the case summary (uclrcde_packet.case_summary) for
# the next date and what is missing. Nothing here keeps a second copy
# of any of that; close/reopen and research branches are home-page
# records of their own, and closing a case deletes nothing.

_CASE_EVENTS_TABLE = """
CREATE TABLE IF NOT EXISTS home_case_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    on_date TEXT NOT NULL
)
"""

_FINDINGS_TABLE = """
CREATE TABLE IF NOT EXISTS home_findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    branch_id TEXT NOT NULL UNIQUE,
    finding TEXT NOT NULL,
    source TEXT NOT NULL,
    recorded_on TEXT NOT NULL
)
"""

_BRANCHES_TABLE = """
CREATE TABLE IF NOT EXISTS home_branches (
    branch_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    note TEXT NOT NULL,
    created_on TEXT NOT NULL
)
"""

# A chat on a phone screen holds only so much before its start is
# forgotten. The warning comes early, well before the packet itself
# would stop fitting: 24,000 characters is roughly 6,000 words.
CHAT_WARN_CHARS = 24000


def _today(today: str | None) -> str:
    return today or datetime.date.today().isoformat()


def _matter_row(db_path, case_id: str) -> dict:
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT matter_id, title, jurisdiction, court_level, filing_role,"
            " registered_at FROM matters WHERE matter_id = ?",
            (case_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"unknown case: {case_id}")
    return {"case_id": row[0], "title": row[1], "jurisdiction": row[2],
            "court_level": row[3], "filing_role": row[4], "registered_at": row[5]}


def case_closed(db_path, case_id: str) -> bool:
    """The latest close/reopen event decides. No event means open."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_CASE_EVENTS_TABLE)
        row = conn.execute(
            "SELECT kind FROM home_case_events WHERE case_id = ? ORDER BY id DESC"
            " LIMIT 1", (case_id,)).fetchone()
        return bool(row and row[0] == "CLOSED")
    finally:
        conn.close()


def close_case(db_path, case_id: str, *, today: str | None = None) -> dict:
    """Close a case. Nothing is deleted: the case, its papers and its
    record all stay, and reopening is the same door back."""
    _matter_row(db_path, case_id)
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.executescript(_CASE_EVENTS_TABLE)
            conn.execute(
                "INSERT INTO home_case_events (case_id, kind, on_date) VALUES (?, 'CLOSED', ?)",
                (case_id, _today(today)))
    finally:
        conn.close()
    return {"status": "CLOSED", "case_id": case_id, "closed": True}


def reopen_case(db_path, case_id: str, *, today: str | None = None) -> dict:
    """Open a closed case again. The close event stays in the record."""
    _matter_row(db_path, case_id)
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.executescript(_CASE_EVENTS_TABLE)
            conn.execute(
                "INSERT INTO home_case_events (case_id, kind, on_date) VALUES (?, 'REOPENED', ?)",
                (case_id, _today(today)))
    finally:
        conn.close()
    return {"status": "REOPENED", "case_id": case_id, "closed": False}


def _route_position(db_path, case_id: str) -> dict:
    """Where the person is on the loaded route, and the map stop that
    holds it. No route loaded is a normal answer, not an error."""
    import uclrcde_route as route
    import uclrcde_ui_route as ui_route

    stops = []
    try:
        import uclrcde_map as cmap

        stops = cmap.build_case_map(db_path, case_id)["stops"]
    except Exception:
        stops = []
    try:
        view = ui_route.build_route_view(db_path, case_id, route.MAP_ID)
    except Exception:
        return {"stop": None, "next_step": None,
                "line": "No route is loaded for this case yet. The map still works."}
    where = view["where_you_are"]
    if not isinstance(where, dict):
        return {"stop": stops[-1] if stops else None, "next_step": None,
                "line": "Every step on the loaded route is done."}
    current = None
    for stop in stops:
        if stop.get("rule") and stop["rule"]["name"] == where.get("name"):
            current = stop
            break
    following = None
    if current is not None:
        for stop in stops:
            if stop["n"] == current["n"] + 1:
                following = stop
                break
    return {"stop": current, "next_step": following,
            "line": f"You are at: {where.get('name')} (route step {where.get('step_id')})."}


def home_overview(db_path, case_id: str) -> dict:
    """You are here: the stop on the map, the next step, the next date
    and what is missing (apccs #607, 2b point 1)."""
    import uclrcde_packet as packet

    matter = _matter_row(db_path, case_id)
    summary = packet.case_summary(db_path, case_id)
    sections = summary.get("sections", {}) if summary.get("status") == "OK" else {}
    position = _route_position(db_path, case_id)
    deadlines = sections.get("Next deadlines") or []
    return {
        "status": "OK", "case_id": case_id, "title": matter["title"],
        "closed": case_closed(db_path, case_id),
        "stop": position["stop"], "stop_line": position["line"],
        "next_step": position["next_step"],
        "next_date": deadlines[0] if deadlines else None,
        "deadlines_status": "NOT CHECKED",
        "missing": sections.get("Missing information") or [],
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def list_cases(db_path) -> dict:
    """Every case in a list, each with its next step and date. Closed
    cases stay in the list, marked closed (apccs #607, 2b point 2)."""
    conn = core.open_uclrcde_db(db_path)
    try:
        ids = [row[0] for row in conn.execute(
            "SELECT matter_id FROM matters ORDER BY registered_at, matter_id").fetchall()]
    finally:
        conn.close()
    cases = []
    for case_id in ids:
        item = {"case_id": case_id, "title": _matter_row(db_path, case_id)["title"],
                "closed": case_closed(db_path, case_id),
                "next_step": None, "next_date": None}
        try:
            overview = home_overview(db_path, case_id)
            if overview["next_step"]:
                item["next_step"] = overview["next_step"]["title"]
            elif overview["stop"]:
                item["next_step"] = overview["stop"]["title"]
            item["next_date"] = overview["next_date"]
        except Exception:
            pass
        cases.append(item)
    return {"status": "OK", "cases": cases}


def build_restart_file(db_path, case_id: str, *, today: str | None = None) -> dict:
    """One file that restarts the case in any chat or on a new phone:
    the case itself, its papers in full, its timeline, its facts with
    their status, its stop on the map and its open questions
    (apccs #607, 2b point 3)."""
    import uclrcde_packet as packet
    import uclrcde_route as route
    import uclrcde_ui_route as ui_route

    matter = _matter_row(db_path, case_id)
    conn = core.open_uclrcde_db(db_path)
    try:
        papers = [{"doc_id": doc_id, "title": title, "source_type": kind,
                   "sha256": digest, "raw_text": text}
                  for doc_id, title, kind, digest, text in conn.execute(
                      "SELECT doc_id, title, source_type, sha256, raw_text"
                      " FROM source_documents WHERE case_id = ?"
                      " AND source_type != ? ORDER BY rowid",
                      (case_id, packet._MESSAGE_TYPE)).fetchall()]
        threads = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                        " AND name='spine_threads'").fetchone():
            threads = [{"thread_id": t, "kind": k, "title": ti}
                       for t, k, ti in conn.execute(
                           "SELECT thread_id, kind, title FROM spine_threads"
                           " WHERE case_id = ? ORDER BY rowid", (case_id,)).fetchall()]
        import uclrcde_case_spine as spine

        timeline = spine._rows_of_case(conn, case_id)
        questions = [{"message_id": row["message_id"], "text": row["text"]}
                     for row in packet._message_rows(conn, case_id)
                     if row["classification"] == "QUESTION"]
    finally:
        conn.close()
    route_loaded = any(paper["doc_id"] == route.PCFR_DOC_ID for paper in papers)
    done_steps = []
    if route_loaded:
        done_steps = ui_route._done_list(db_path, case_id, route.MAP_ID)
    summary = packet.case_summary(db_path, case_id)
    sections = summary.get("sections", {}) if summary.get("status") == "OK" else {}
    overview = home_overview(db_path, case_id)
    return {
        "format": "uclrcde-restart", "version": 1,
        "exported_on": _today(today),
        "case": matter, "closed": case_closed(db_path, case_id),
        "papers": papers, "threads": threads, "timeline": timeline,
        "route": {"loaded": route_loaded, "map_id": route.MAP_ID,
                  "done_steps": done_steps},
        "facts": sections.get("Facts in time order") or [],
        "stop_on_map": overview["stop"]["title"] if overview["stop"] else None,
        "stop_line": overview["stop_line"],
        "open_questions": sections.get("Open questions") or [],
        "questions": questions,
        "missing": sections.get("Missing information") or [],
    }


def rebuild_case(db_path, restart: dict, *, today: str | None = None) -> dict:
    """Rebuild a case on an empty phone from its restart file. Every
    paper is re-locked and its hash checked against the file; the
    route, the timeline, the done steps and the open questions are
    recorded again. Anything that cannot be rebuilt is named in
    'problems', never silently dropped."""
    import uclrcde_case_spine as spine
    import uclrcde_packet as packet
    import uclrcde_route as route
    import uclrcde_ui_route as ui_route

    if not isinstance(restart, dict) or restart.get("format") != "uclrcde-restart":
        raise ValueError("that is not a uclrcde restart file")
    matter = restart["case"]
    case_id = matter["case_id"]
    core.init_uclrcde_db_and_register_matter(
        db_path, case_id, matter["title"], matter["jurisdiction"],
        matter["court_level"], matter["filing_role"])
    problems: list[str] = []
    route_doc_ids = {route.PCFR_DOC_ID, route.FLA_DOC_ID}
    papers_done = 0
    for paper in restart["papers"]:
        if restart["route"]["loaded"] and paper["doc_id"] in route_doc_ids:
            continue  # load_route below locks these again, word for word
        core.ingest_and_lock_legal_source_document(
            db_path, case_id, paper["doc_id"], paper["title"],
            paper["raw_text"], paper["source_type"])
        papers_done += 1
    if restart["route"]["loaded"]:
        route.load_route(db_path, case_id)
        papers_done += len(route_doc_ids)
    conn = core.open_uclrcde_db(db_path)
    try:
        stored = {doc_id: digest for doc_id, digest in conn.execute(
            "SELECT doc_id, sha256 FROM source_documents WHERE case_id = ?",
            (case_id,)).fetchall()}
    finally:
        conn.close()
    for paper in restart["papers"]:
        if stored.get(paper["doc_id"]) != paper["sha256"]:
            problems.append(f"paper {paper['doc_id']}: hash does not match after rebuild")
    for thread in restart["threads"]:
        try:
            spine.add_thread(db_path, case_id, thread["thread_id"],
                             thread["kind"], thread["title"])
        except ValueError as error:
            problems.append(f"thread {thread['thread_id']}: {error}")
    rows_done = 0
    for row in restart["timeline"]:
        try:
            spine.add_timeline_row(db_path, case_id, {
                key: row[key] for key in (
                    "event_date", "date_certainty", "doc_date", "source_ref",
                    "verbatim_quote", "doc_type", "parties", "threads",
                    "significance", "links")})
            rows_done += 1
        except (ValueError, KeyError) as error:
            problems.append(f"timeline row {row.get('row_id')}: {error}")
    steps_done = 0
    for step in restart["route"]["done_steps"]:
        try:
            ui_route.record_done_step(
                db_path, case_id, restart["route"]["map_id"],
                {"kind": "DONE", "step_id": step["step_id"],
                 "done_on": step["done_on"], "proof_doc_id": step["proof_doc_id"],
                 "proof_quote": step["proof_quote"]},
                f"{step['done_on']}T09:00:00+00:00")
            steps_done += 1
        except ValueError as error:
            problems.append(f"done step {step['step_id']}: {error}")
    questions_done = 0
    for question in restart["questions"]:
        try:
            core.ingest_and_lock_legal_source_document(
                db_path, case_id, question["message_id"], "Incoming message",
                question["text"], packet._MESSAGE_TYPE)
        except ValueError:
            pass  # already locked with this text; the sort below decides
        result = packet.sort_incoming_message(
            db_path, case_id,
            {"text": question["text"], "message_id": question["message_id"]},
            "QUESTION")
        if result.get("status") == "QUESTION":
            questions_done += 1
        else:
            problems.append(f"question {question['message_id']}: {result.get('reason')}")
    if restart["closed"]:
        close_case(db_path, case_id, today=today)
    return {"status": "REBUILT" if not problems else "REBUILT_WITH_PROBLEMS",
            "case_id": case_id, "papers": papers_done,
            "timeline_rows": rows_done, "questions": questions_done,
            "done_steps": steps_done, "problems": problems}


def check_chat_length(db_path, case_id: str, copied_text: str, *,
                      question: str | None = None,
                      warn_at_chars: int = CHAT_WARN_CHARS) -> dict:
    """Count what the person has copied into the current chat. Past
    the warning line, say what will be forgotten first — the start of
    the chat — and hand over a fresh packet with the rules first and
    the question last, as the packets are built today
    (apccs #607, 2b point 4)."""
    import uclrcde_packet as packet

    if not isinstance(copied_text, str):
        raise ValueError("copied_text must be text")
    chars = len(copied_text)
    lines = [line.strip() for line in copied_text.splitlines() if line.strip()]
    warning = chars >= warn_at_chars
    result = {"status": "OK", "chars": chars, "words": len(copied_text.split()),
              "warn_at_chars": warn_at_chars, "warning": warning,
              "forgotten_first": lines[:3] if warning else [],
              "fresh_packet": None}
    if not warning:
        return result
    conn = core.open_uclrcde_db(db_path)
    try:
        law_texts = [(title, text) for _doc_id, title, text in conn.execute(
            "SELECT doc_id, title, raw_text FROM source_documents"
            " WHERE case_id = ? AND source_type IN ('REGULATION', 'ACT', 'PUBLIC_LAW')"
            " ORDER BY rowid", (case_id,)).fetchall()]
    finally:
        conn.close()
    summary = packet.case_summary(db_path, case_id)
    sections = summary.get("sections", {}) if summary.get("status") == "OK" else {}
    parts = ["RULES FIRST — so they are not the part that gets forgotten"]
    for title, text in law_texts:
        parts.append(f"\n--- {title} ---\n{text}")
    parts.append("\nYOUR CASE")
    for label, value in sections.items():
        parts.append(f"{label}: {value}")
    parts.append("\nYOUR QUESTION LAST")
    parts.append(question or (lines[-1] if lines else ""))
    result["fresh_packet"] = "\n".join(parts)
    return result


def start_research_branch(db_path, case_id: str, note_text: str, *,
                          today: str | None = None) -> dict:
    """A side note becomes a research branch (apccs #607, 2b point 5).
    The note is kept with the branch until the branch comes back as
    one finding with its source."""
    _matter_row(db_path, case_id)
    if not isinstance(note_text, str) or not note_text.strip():
        raise ValueError("a research branch starts from a side note: give its text")
    conn = core.open_uclrcde_db(db_path)
    try:
        with conn:
            conn.executescript(_BRANCHES_TABLE)
            count = conn.execute(
                "SELECT COUNT(*) FROM home_branches WHERE case_id = ?",
                (case_id,)).fetchone()[0]
            branch_id = f"BRANCH-{count + 1}"
            conn.execute(
                "INSERT INTO home_branches (branch_id, case_id, note, created_on)"
                " VALUES (?, ?, ?, ?)",
                (branch_id, case_id, note_text.strip(), _today(today)))
    finally:
        conn.close()
    return {"status": "STARTED", "branch_id": branch_id, "case_id": case_id}


def finish_research_branch(db_path, case_id: str, branch_id: str, finding: str,
                           source: str, *, today: str | None = None) -> dict:
    """Bring a research branch back as ONE finding with its source.
    A branch that already came back keeps its first finding."""
    if not isinstance(finding, str) or not finding.strip():
        raise ValueError("a finding must say what was found")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("a finding must name its source")
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_BRANCHES_TABLE)
        conn.executescript(_FINDINGS_TABLE)
        branch = conn.execute(
            "SELECT case_id FROM home_branches WHERE branch_id = ?",
            (branch_id,)).fetchone()
        if branch is None or branch[0] != case_id:
            raise ValueError(f"unknown research branch: {branch_id}")
        existing = conn.execute(
            "SELECT finding, source FROM home_findings WHERE branch_id = ?",
            (branch_id,)).fetchone()
        if existing:
            return {"status": "ALREADY_RECORDED", "branch_id": branch_id,
                    "finding": existing[0], "source": existing[1]}
        with conn:
            conn.execute(
                "INSERT INTO home_findings (case_id, branch_id, finding, source,"
                " recorded_on) VALUES (?, ?, ?, ?, ?)",
                (case_id, branch_id, finding.strip(), source.strip(), _today(today)))
    finally:
        conn.close()
    return {"status": "RECORDED", "branch_id": branch_id,
            "finding": finding.strip(), "source": source.strip()}


def research_findings(db_path, case_id: str) -> dict:
    """The findings the research branches brought back, each with its
    source."""
    conn = core.open_uclrcde_db(db_path)
    try:
        conn.executescript(_FINDINGS_TABLE)
        rows = conn.execute(
            "SELECT branch_id, finding, source, recorded_on FROM home_findings"
            " WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()
        return {"status": "OK", "findings": [
            {"branch_id": b, "finding": f, "source": s, "recorded_on": on}
            for b, f, s, on in rows]}
    finally:
        conn.close()


# ------------------------------------------------------------------
# What do I have to prove? (apccs #608, B26 job 3a): the four questions
# on one screen, one question at a time.
#
# 1. What do I want? One order at a time. The stored library entry for
#    the Provincial Court's Family orders picklist is shown with its
#    date, and what this court cannot order is shown from the stored
#    route text. The picklist's own wording for a kind of order is NOT
#    in the stored data: the stored entry itself records that the full
#    wording list is not published on the page read, so this screen
#    says so and shows no wording. Nothing is invented.
# 2. What is the law? The section is opened from a document locked for
#    this case (its sealed hash is checked); it is never typed in.
# 3. What do I have to prove? The section is split BY CODE at its own
#    numbers and letters; each part is one line; every "must", "may",
#    "and", "or", "unless" and "if" in a line is marked. The person
#    marks each line agreed / disputed / doesn't apply, and why.
# 4. How will I prove it? Per line: my fact, my proof, who can say it
#    first-hand, and the other side's best answer.
#
# Then the holes are shown: a line with no proof, a fact with no line,
# and proof that rests on something somebody else said. A suggestion
# of which of the person's own facts fits a line is checked BY CODE
# that the fact exists word for word in the facts the person entered;
# a fact the person never entered is refused. The person decides.
# This screen never says a line is won, strong or weak: it says only
# "no proof yet", "one source" or "disputed". A bad fact has its own
# place; recording none and not saying there are none is flagged.
# Each split is NOT CHECKED until a lawyer signs it for that section.

import hashlib as _prove_hashlib
import json as _prove_json

_PROVE_TABLE = """
CREATE TABLE IF NOT EXISTS prove_sheets (
    sheet_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    order_wanted TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    section_label TEXT NOT NULL,
    section_text TEXT NOT NULL,
    lines_json TEXT NOT NULL,
    entries_json TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    bad_facts_json TEXT NOT NULL,
    no_bad_facts INTEGER NOT NULL DEFAULT 0,
    check_status TEXT NOT NULL DEFAULT 'NOT CHECKED',
    signed_by TEXT,
    created_on TEXT NOT NULL
)
"""

_PROVE_MARKERS = ("must", "may", "and", "or", "unless", "if")
_PROVE_POSITIONS = ("agreed", "disputed", "doesnt_apply", "")
_PROVE_PROOF_KINDS = ("", "first-hand", "document", "somebody else said")
_PROVE_CANNOT_ORDER = (
    "divorce orders", "adoption orders", "property-division orders")
_PROVE_CANNOT_SOURCE = (
    "The Provincial Court hears family cases about children and support. "
    "It cannot make divorce, adoption or property-division orders.")


def prove_order_info() -> dict:
    """Question 1: what do I want? The stored picklist entry, its date,
    what this court cannot order, and the honest gap: the picklist's
    own wording for a kind of order is not in the stored data."""
    entry = _library_entry("pc-orders") or {}
    seed_entry = None
    for item in load_library_seed():
        if item.get("id") == "pc-orders":
            seed_entry = item
            break
    full = seed_entry or {}
    return {
        "status": "OK",
        "picklist": {
            "id": "pc-orders", "name": full.get("name"),
            "date": full.get("reviewed") or None,
            "checked": full.get("checked"),
            "url": full.get("url"), "owner": full.get("owner"),
            "note": full.get("note"),
            "wording": None,
            "wording_status": "NOT CHECKED",
            "wording_note": (
                "The court's own wording for each kind of order is not in "
                "the stored data. The stored entry records: "
                + (full.get("not_covers") or "")),
        },
        "cannot_order": list(_PROVE_CANNOT_ORDER),
        "cannot_order_source": _PROVE_CANNOT_SOURCE,
        "one_order_at_a_time": True,
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def _prove_markers(text: str) -> list:
    found = []
    for word in re.findall(r"[A-Za-z]+", text):
        low = word.lower()
        if low in _PROVE_MARKERS and low not in found:
            found.append(low)
    return found


def split_section_by_code(text: str) -> list:
    """Split a section into its parts BY CODE, at its own numbers and
    letters. A new line starts at a line opening with a bracketed
    number or letter, or with the word 'unless'. Text before the first
    marker is its own line, labelled 'start'. The joining word at the
    end of a part ('and' or 'or') is kept as that part's join word,
    and a group joined by 'or' is marked: the person needs one of
    them."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("section text must be non-empty text")
    raw_lines = [line.rstrip() for line in text.splitlines()]
    segments = []  # (label, [lines])
    current = None
    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped:
            continue
        match = re.match(r"^\((\d+|[a-z]+)\)\s*(.*)$", stripped)
        unless = re.match(r"^(unless)\b\s*(.*)$", stripped, re.IGNORECASE)
        if match:
            current = (f"({match.group(1)})", [stripped])
            segments.append(current)
        elif unless:
            current = ("unless", [stripped])
            segments.append(current)
        elif current is None:
            current = ("start", [stripped])
            segments.append(current)
        else:
            current[1].append(stripped)
    # Words before the first numbered or lettered part (a heading, or
    # "the court must consider the following:") are the section's
    # opening, not a part: they stay in the section text shown above
    # the split, but they are not a line. With no markers at all, the
    # whole text is one line.
    if len(segments) > 1 and segments[0][0] == "start":
        segments = segments[1:]
    lines = []
    for index, (label, parts) in enumerate(segments):
        joined = " ".join(parts).strip()
        join = None
        tail = re.search(r"\b(and|or)\s*[,;]?\s*$", joined, re.IGNORECASE)
        if tail and index < len(segments) - 1:
            join = tail.group(1).lower()
        lines.append({
            "line_id": label, "text": joined,
            "markers": _prove_markers(joined),
            "join_to_next": join,
        })
    or_groups = []
    run = []
    for line in lines:
        run.append(line["line_id"])
        if line["join_to_next"] == "or":
            continue
        if len(run) > 1:
            or_groups.append(run)
        run = []
    for line in lines:
        line["needs_one_of"] = None
        for group in or_groups:
            if line["line_id"] in group:
                line["needs_one_of"] = group
    return lines


def _prove_extract_section(raw_text: str, section_label: str) -> str:
    """Open one section from a locked document's text: from its own
    heading line to the next section or rule heading. Not typed."""
    label = str(section_label).strip()
    if not label:
        raise ValueError("a section label is required")
    lines = raw_text.splitlines()
    start = None
    head = re.compile(
        r"^\s*(?:Section|Rule|Sec\.?|R\.)?\s*" + re.escape(label) + r"\b", re.IGNORECASE)
    for index, line in enumerate(lines):
        if head.match(line):
            start = index
            break
    if start is None:
        raise ValueError(
            f"section {label} was not found in the locked document; "
            "nothing was opened and nothing was typed in its place")
    nxt = re.compile(r"^\s*(?:Section|Rule)\s+\d", re.IGNORECASE)
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if nxt.match(lines[index]):
            end = index
            break
    text = "\n".join(lines[start:end]).strip()
    if not text:
        raise ValueError(f"section {label} in the locked document is empty")
    return text


def _prove_conn(db_path):
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_PROVE_TABLE)
    return conn


def _prove_load(db_path, case_id: str, sheet_id) -> dict:
    conn = _prove_conn(db_path)
    try:
        row = conn.execute(
            "SELECT sheet_id, case_id, order_wanted, doc_id, section_label,"
            " section_text, lines_json, entries_json, facts_json,"
            " bad_facts_json, no_bad_facts, check_status, signed_by"
            " FROM prove_sheets WHERE sheet_id = ?", (sheet_id,)).fetchone()
    finally:
        conn.close()
    if row is None or row[1] != case_id:
        raise ValueError(f"unknown prove sheet: {sheet_id}")
    return {
        "sheet_id": row[0], "case_id": row[1], "order_wanted": row[2],
        "doc_id": row[3], "section_label": row[4], "section_text": row[5],
        "lines": _prove_json.loads(row[6]), "entries": _prove_json.loads(row[7]),
        "facts": _prove_json.loads(row[8]), "bad_facts": _prove_json.loads(row[9]),
        "no_bad_facts": bool(row[10]), "check_status": row[11],
        "signed_by": row[12]}


def _prove_save(db_path, sheet: dict) -> None:
    conn = _prove_conn(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE prove_sheets SET entries_json = ?, facts_json = ?,"
                " bad_facts_json = ?, no_bad_facts = ?, check_status = ?,"
                " signed_by = ? WHERE sheet_id = ?",
                (_prove_json.dumps(sheet["entries"]), _prove_json.dumps(sheet["facts"]),
                 _prove_json.dumps(sheet["bad_facts"]), 1 if sheet["no_bad_facts"] else 0,
                 sheet["check_status"], sheet["signed_by"], sheet["sheet_id"]))
    finally:
        conn.close()


def start_prove_sheet(db_path, case_id: str, order_wanted: str, doc_id: str,
                      section_label: str, *, today: str | None = None) -> dict:
    """Questions 1-3: one order, the locked section opened from the
    library document, and the split made by code. The split starts
    NOT CHECKED."""
    _matter_row(db_path, case_id)
    if not isinstance(order_wanted, str) or not order_wanted.strip():
        raise ValueError("say the one order you want; one order at a time")
    if isinstance(doc_id, list) or not isinstance(doc_id, str) or not doc_id.strip():
        raise ValueError("doc_id must name one locked document")
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT raw_text, sha256 FROM source_documents WHERE doc_id = ? AND case_id = ?",
            (doc_id, case_id)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"{doc_id} is not locked for this case; the law is opened from the library, not typed")
    raw_text, stored_hash = row
    if _prove_hashlib.sha256(raw_text.encode("utf-8")).hexdigest() != stored_hash:
        raise ValueError("the locked document no longer matches its sealed hash; nothing was opened")
    section_text = _prove_extract_section(raw_text, section_label)
    lines = split_section_by_code(section_text)
    if not lines:
        raise ValueError("the locked section has no parts to split")
    conn = _prove_conn(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO prove_sheets (case_id, order_wanted, doc_id,"
                " section_label, section_text, lines_json, entries_json,"
                " facts_json, bad_facts_json, created_on)"
                " VALUES (?, ?, ?, ?, ?, ?, '{}', '[]', '[]', ?)",
                (case_id, order_wanted.strip(), doc_id, str(section_label).strip(),
                 section_text, _prove_json.dumps(lines), _today(today)))
        sheet_id = cursor.lastrowid
    finally:
        conn.close()
    return prove_sheet_view(db_path, case_id, sheet_id)


def _prove_line_status(sheet: dict, line: dict) -> str:
    """The only three things this screen says about a line."""
    entry = sheet["entries"].get(line["line_id"]) or {}
    if entry.get("position") == "disputed":
        return "disputed"
    if entry.get("position") == "doesnt_apply":
        return "doesnt_apply"
    if not (entry.get("proof") or "").strip():
        return "no proof yet"
    return "one source"


def prove_holes(sheet: dict) -> dict:
    """The holes: a line with no proof, a fact with no line, proof that
    rests on something somebody else said, and a bad fact that may
    have been left out."""
    used_facts = {(e.get("fact") or "") for e in sheet["entries"].values()}
    lines_no_proof = []
    hearsay = []
    for line in sheet["lines"]:
        entry = sheet["entries"].get(line["line_id"]) or {}
        if entry.get("position") == "doesnt_apply":
            continue
        if not (entry.get("proof") or "").strip():
            lines_no_proof.append(line["line_id"])
        if entry.get("proof_kind") == "somebody else said":
            hearsay.append(line["line_id"])
    facts_no_line = [fact for fact in sheet["facts"] if fact not in used_facts]
    bad_flag = None
    if not sheet["bad_facts"] and not sheet["no_bad_facts"]:
        bad_flag = ("No bad fact is recorded, and it is not recorded that "
                    "there are none. A bad fact left out is flagged here.")
    or_notes = []
    seen_groups = set()
    for line in sheet["lines"]:
        group = line.get("needs_one_of")
        if group and tuple(group) not in seen_groups:
            seen_groups.add(tuple(group))
            or_notes.append(
                "Parts " + ", ".join(group) + " are joined by 'or': "
                "you need one of them.")
    return {"lines_no_proof": lines_no_proof, "facts_no_line": facts_no_line,
            "hearsay_lines": hearsay, "bad_fact_flag": bad_flag,
            "or_notes": or_notes}


def prove_sheet_view(db_path, case_id: str, sheet_id) -> dict:
    sheet = _prove_load(db_path, case_id, sheet_id)
    shown_lines = []
    for line in sheet["lines"]:
        entry = sheet["entries"].get(line["line_id"]) or {}
        shown_lines.append({**line, "entry": entry,
                            "status": _prove_line_status(sheet, line)})
    return {
        "status": "OK", "sheet_id": sheet["sheet_id"], "case_id": case_id,
        "order_wanted": sheet["order_wanted"],
        "order_info": prove_order_info(),
        "doc_id": sheet["doc_id"], "section_label": sheet["section_label"],
        "section_text": sheet["section_text"],
        "lines": shown_lines, "facts": sheet["facts"],
        "bad_facts": sheet["bad_facts"], "no_bad_facts": sheet["no_bad_facts"],
        "holes": prove_holes(sheet),
        "check_status": sheet["check_status"], "signed_by": sheet["signed_by"],
        "notice": core.LEGAL_INFORMATION_NOTICE}


def record_prove_fact(db_path, case_id: str, sheet_id, fact: str) -> dict:
    """Add one of the person's own facts to the sheet's fact list.
    Suggestions are checked against this list, word for word."""
    sheet = _prove_load(db_path, case_id, sheet_id)
    if not isinstance(fact, str) or not fact.strip():
        raise ValueError("a fact must be non-empty text")
    fact = fact.strip()
    if fact not in sheet["facts"]:
        sheet["facts"].append(fact)
        _prove_save(db_path, sheet)
    return {"status": "RECORDED", "fact": fact, "facts": sheet["facts"]}


def record_prove_entry(db_path, case_id: str, sheet_id, line_id: str,
                       position: str = "", why: str = "", fact: str = "",
                       proof: str = "", witness: str = "",
                       other_side_best: str = "", proof_kind: str = "") -> dict:
    """Question 4 for one line: position and why, my fact, my proof,
    who can say it first-hand, and the other side's best answer."""
    sheet = _prove_load(db_path, case_id, sheet_id)
    ids = [line["line_id"] for line in sheet["lines"]]
    if line_id not in ids:
        raise ValueError(f"unknown line: {line_id}")
    if position not in _PROVE_POSITIONS:
        raise ValueError("position must be agreed, disputed, doesnt_apply or empty")
    if proof_kind not in _PROVE_PROOF_KINDS:
        raise ValueError("proof_kind must be first-hand, document, somebody else said or empty")
    for label, value in (("why", why), ("fact", fact), ("proof", proof),
                         ("witness", witness), ("other_side_best", other_side_best)):
        if not isinstance(value, str):
            raise ValueError(f"{label} must be text")
    entry = {"position": position, "why": why.strip(), "fact": fact.strip(),
             "proof": proof.strip(), "witness": witness.strip(),
             "other_side_best": other_side_best.strip(), "proof_kind": proof_kind}
    sheet["entries"][line_id] = entry
    if entry["fact"] and entry["fact"] not in sheet["facts"]:
        sheet["facts"].append(entry["fact"])
    _prove_save(db_path, sheet)
    return prove_sheet_view(db_path, case_id, sheet_id)


def suggest_fact_for_line(db_path, case_id: str, sheet_id, line_id: str,
                          suggested_fact: str) -> dict:
    """A suggestion of which of the person's own facts fits a line.
    Code checks the fact exists word for word in the facts the person
    entered; if it does not, the suggestion is refused. A suggestion
    is never applied: the person decides."""
    sheet = _prove_load(db_path, case_id, sheet_id)
    ids = [line["line_id"] for line in sheet["lines"]]
    if line_id not in ids:
        raise ValueError(f"unknown line: {line_id}")
    if not isinstance(suggested_fact, str) or suggested_fact not in sheet["facts"]:
        return {"status": "REFUSED",
                "reason": ("That fact is not in the facts you entered, word for "
                           "word. A suggestion can only use your own facts, "
                           "exactly as you entered them. Nothing was recorded."),
                "line_id": line_id, "suggested_fact": suggested_fact}
    return {"status": "SUGGESTED", "line_id": line_id, "fact": suggested_fact,
            "note": "This is only a suggestion. You decide whether it fits this line."}


def record_bad_fact(db_path, case_id: str, sheet_id, what: str,
                    is_true, person_says: str) -> dict:
    """A bad fact has its own place: what it is, whether it is true,
    and what the person says about it."""
    sheet = _prove_load(db_path, case_id, sheet_id)
    if not isinstance(what, str) or not what.strip():
        raise ValueError("say what the bad fact is")
    if is_true not in (True, False, None):
        raise ValueError("is_true must be true, false or not set")
    if not isinstance(person_says, str):
        raise ValueError("person_says must be text")
    sheet["bad_facts"].append({"what": what.strip(), "is_true": is_true,
                               "person_says": person_says.strip()})
    _prove_save(db_path, sheet)
    return {"status": "RECORDED", "bad_facts": sheet["bad_facts"]}


def declare_no_bad_facts(db_path, case_id: str, sheet_id) -> dict:
    """The person says there are no bad facts. Until this or a bad
    fact is recorded, the sheet flags that one may be left out."""
    sheet = _prove_load(db_path, case_id, sheet_id)
    sheet["no_bad_facts"] = True
    _prove_save(db_path, sheet)
    return {"status": "RECORDED", "no_bad_facts": True}


def sign_prove_split(db_path, case_id: str, sheet_id, lawyer_name: str) -> dict:
    """A lawyer signs the split for this sheet's section. Until then
    the split is NOT CHECKED. An empty name signs nothing."""
    sheet = _prove_load(db_path, case_id, sheet_id)
    if not isinstance(lawyer_name, str) or not lawyer_name.strip():
        raise ValueError("a lawyer's name is required to sign a split; nothing was signed")
    sheet["check_status"] = "CHECKED"
    sheet["signed_by"] = lawyer_name.strip()
    _prove_save(db_path, sheet)
    return prove_sheet_view(db_path, case_id, sheet_id)


def render_prove_sheet(db_path, case_id: str, sheet_id) -> dict:
    """The printable sheet: the order, the locked section, every line
    with its marks and its proof state, the bad facts, and the holes.
    The print says the holes too."""
    view = prove_sheet_view(db_path, case_id, sheet_id)
    out = [f"What do I have to prove? — {view['order_wanted']}",
           f"Section {view['section_label']} from {view['doc_id']} (locked)",
           f"Split check: {view['check_status']}"
           + (f" — signed by {view['signed_by']}" if view["signed_by"] else
              " — not signed by a lawyer for this section"),
           "", "The law, in its own words:", view["section_text"], ""]
    for line in view["lines"]:
        entry = line["entry"]
        out.append(f"Line {line['line_id']}: {line['text']}")
        if line["markers"]:
            out.append("  Marked words: " + ", ".join(line["markers"]))
        if line["join_to_next"]:
            out.append(f"  Joined to the next part by: {line['join_to_next']}")
        if line.get("needs_one_of"):
            out.append("  Parts joined by 'or': you need one of "
                       + ", ".join(line["needs_one_of"]) + ".")
        out.append(f"  Proof state: {line['status']}")
        if entry.get("position"):
            out.append(f"  You said: {entry['position']} — {entry.get('why', '')}")
        if entry.get("fact"):
            out.append(f"  My fact: {entry['fact']}")
        if entry.get("proof"):
            out.append(f"  My proof: {entry['proof']}")
        if entry.get("witness"):
            out.append(f"  Who can say it first-hand: {entry['witness']}")
        if entry.get("other_side_best"):
            out.append(f"  The other side's best answer: {entry['other_side_best']}")
    out.append("")
    out.append("Bad facts:")
    if view["bad_facts"]:
        for bad in view["bad_facts"]:
            truth = {True: "true", False: "not true", None: "not set"}[bad["is_true"]]
            out.append(f"- {bad['what']} (said to be: {truth}) — you say: {bad['person_says']}")
    elif view["no_bad_facts"]:
        out.append("- None recorded; you said there are none.")
    else:
        out.append("- None recorded.")
    out.append("")
    out.append("Holes:")
    holes = view["holes"]
    if holes["lines_no_proof"]:
        for line_id in holes["lines_no_proof"]:
            out.append(f"- Line {line_id}: no proof yet")
    if holes["facts_no_line"]:
        for fact in holes["facts_no_line"]:
            out.append(f"- A fact with no line: {fact}")
    if holes["hearsay_lines"]:
        for line_id in holes["hearsay_lines"]:
            out.append(f"- Line {line_id}: proof rests on something somebody else said")
    for note in holes["or_notes"]:
        out.append(f"- {note}")
    if holes["bad_fact_flag"]:
        out.append(f"- {holes['bad_fact_flag']}")
    if not (holes["lines_no_proof"] or holes["facts_no_line"] or holes["hearsay_lines"]
            or holes["bad_fact_flag"] or holes["or_notes"]):
        out.append("- No holes recorded.")
    out += ["", core.LEGAL_INFORMATION_NOTICE]
    return {"status": "OK", "sheet_id": view["sheet_id"], "text": "\n".join(out) + "\n",
            "holes": holes, "check_status": view["check_status"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


# ------------------------------------------------------------------
# Answer their paper, one point at a time (apccs #608, B26 job 3b).
# Builds on the 3a prove sheet above and on
# uclrcde_core.draft_point_by_point_response for the final response.
#
# Their paragraph sits at the top, one at a time. For each one the
# person first writes the OTHER side's best answer — the app asks for
# it first, and an answer of your own is refused until it is there.
# Then: agree, disagree, don't know, or part of it; which line from
# 3a it touches; my answer; my proof.
#
# "They say X, and this paper says Y" goes in as two facts with two
# sources. It is never written as "they lied": the two statements are
# kept side by side, each with where it came from.
#
# Their claims about the law are checked against the locked text:
# found and the same words, found but different words, or not found.
# Nothing is taken from memory and nothing is invented.
#
# The result is a short response: the order you want, the points in
# dispute with your proof for each, and one line for anything that
# is not relevant. Nothing here says who will win.

_ANSWER_POSITIONS = ("agree", "disagree", "dont_know", "partly")
_ANSWER_TABLE = """
CREATE TABLE IF NOT EXISTS answer_papers (
    paper_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    sheet_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    paragraphs_json TEXT NOT NULL,
    entries_json TEXT NOT NULL,
    conflicts_json TEXT NOT NULL,
    created_on TEXT NOT NULL
)
"""


def _answer_conn(db_path):
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_ANSWER_TABLE)
    return conn


def _answer_load(db_path, case_id: str, paper_id) -> dict:
    conn = _answer_conn(db_path)
    try:
        row = conn.execute(
            "SELECT paper_id, case_id, sheet_id, title, paragraphs_json,"
            " entries_json, conflicts_json FROM answer_papers"
            " WHERE paper_id = ?", (paper_id,)).fetchone()
    finally:
        conn.close()
    if row is None or row[1] != case_id:
        raise ValueError(f"unknown answer paper: {paper_id}")
    return {"paper_id": row[0], "case_id": row[1], "sheet_id": row[2],
            "title": row[3], "paragraphs": _prove_json.loads(row[4]),
            "entries": _prove_json.loads(row[5]),
            "conflicts": _prove_json.loads(row[6])}


def _answer_save(db_path, paper: dict) -> None:
    conn = _answer_conn(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE answer_papers SET entries_json = ?,"
                " conflicts_json = ? WHERE paper_id = ?",
                (_prove_json.dumps(paper["entries"]),
                 _prove_json.dumps(paper["conflicts"]), paper["paper_id"]))
    finally:
        conn.close()


def start_answer_paper(db_path, case_id: str, sheet_id, title: str,
                       paragraphs, *, today: str | None = None) -> dict:
    """Open their paper against a 3a prove sheet: their paragraphs,
    one at a time, in the order they wrote them."""
    sheet = _prove_load(db_path, case_id, sheet_id)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("say whose paper this is (a title for their paper)")
    if isinstance(paragraphs, str) or not isinstance(paragraphs, list) or not paragraphs:
        raise ValueError("their paper needs at least one paragraph")
    cleaned = []
    for index, text in enumerate(paragraphs, 1):
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"paragraph {index} of their paper is empty")
        cleaned.append({"n": index, "text": text.strip()})
    conn = _answer_conn(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO answer_papers (case_id, sheet_id, title,"
                " paragraphs_json, entries_json, conflicts_json, created_on)"
                " VALUES (?, ?, ?, ?, '{}', '[]', ?)",
                (case_id, sheet["sheet_id"], title.strip(),
                 _prove_json.dumps(cleaned), _today(today)))
        paper_id = cursor.lastrowid
    finally:
        conn.close()
    return answer_paper_view(db_path, case_id, paper_id)


def answer_paper_view(db_path, case_id: str, paper_id) -> dict:
    paper = _answer_load(db_path, case_id, paper_id)
    sheet = _prove_load(db_path, case_id, paper["sheet_id"])
    shown = []
    for para in paper["paragraphs"]:
        entry = paper["entries"].get(str(para["n"])) or {}
        shown.append({**para, "entry": entry,
                      "answered": bool(entry.get("answer")),
                      "other_side_first": bool(entry.get("other_side_best"))})
    return {"status": "OK", "paper_id": paper["paper_id"], "case_id": case_id,
            "sheet_id": paper["sheet_id"], "title": paper["title"],
            "order_wanted": sheet["order_wanted"],
            "line_ids": [line["line_id"] for line in sheet["lines"]],
            "paragraphs": shown, "conflicts": paper["conflicts"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def record_answer_point(db_path, case_id: str, paper_id, n,
                        other_side_best: str = "", position: str = "",
                        line_id: str = "", answer: str = "",
                        proof: str = "", relevant: bool = True) -> dict:
    """One paragraph of their paper. The other side's best answer is
    asked for FIRST: an answer of your own is refused until it is
    written (here or already recorded). Then your position, the 3a
    line it touches, your answer and your proof."""
    paper = _answer_load(db_path, case_id, paper_id)
    sheet = _prove_load(db_path, case_id, paper["sheet_id"])
    numbers = [para["n"] for para in paper["paragraphs"]]
    if n not in numbers:
        raise ValueError(f"their paper has no paragraph {n}")
    if position not in _ANSWER_POSITIONS + ("",):
        raise ValueError("position must be agree, disagree, dont_know, partly or empty")
    line_ids = [line["line_id"] for line in sheet["lines"]]
    if line_id and line_id not in line_ids:
        raise ValueError(f"unknown line from the prove sheet: {line_id}")
    for label, value in (("other_side_best", other_side_best),
                         ("answer", answer), ("proof", proof)):
        if not isinstance(value, str):
            raise ValueError(f"{label} must be text")
    if not isinstance(relevant, bool):
        raise ValueError("relevant must be true or false")
    entry = dict(paper["entries"].get(str(n)) or {})
    best = other_side_best.strip() or entry.get("other_side_best", "")
    if answer.strip() and not best:
        raise ValueError(
            "write the other side's best answer first; then your own "
            "answer. Nothing was recorded.")
    entry.update({"other_side_best": best, "position": position,
                  "line_id": line_id, "answer": answer.strip(),
                  "proof": proof.strip(), "relevant": relevant})
    paper["entries"][str(n)] = entry
    _answer_save(db_path, paper)
    return answer_paper_view(db_path, case_id, paper_id)


def record_said_vs_paper(db_path, case_id: str, paper_id,
                         they_say: str, they_source: str,
                         paper_says: str, paper_source: str) -> dict:
    """"They say X, and this paper says Y" goes in as two facts with
    two sources, side by side. It is never written as "they lied":
    the two statements are kept as they are, each with its source."""
    paper = _answer_load(db_path, case_id, paper_id)
    for label, value in (("they_say", they_say), ("they_source", they_source),
                         ("paper_says", paper_says), ("paper_source", paper_source)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be non-empty text: both statements "
                             "need their source")
    pair = {"they_say": {"text": they_say.strip(), "source": they_source.strip()},
            "paper_says": {"text": paper_says.strip(), "source": paper_source.strip()},
            "note": ("Two statements that do not match. Each is kept with "
                     "its source; neither is called a lie here.")}
    paper["conflicts"].append(pair)
    _answer_save(db_path, paper)
    return {"status": "RECORDED", "conflict": pair,
            "conflicts": paper["conflicts"]}


def check_law_claim(db_path, case_id: str, doc_id: str,
                    section_label: str, claim_text: str) -> dict:
    """Check their claim about the law against the locked text:
    FOUND_SAME (their words are in the locked section, word for
    word), FOUND_DIFFERENT (the section is there but their words are
    not its words), or NOT_FOUND (the section does not say this).
    The claim is compared with the locked document only."""
    if isinstance(doc_id, list) or not isinstance(doc_id, str) or not doc_id.strip():
        raise ValueError("doc_id must name one locked document")
    if not isinstance(claim_text, str) or not claim_text.strip():
        raise ValueError("the claim about the law must be non-empty text")
    conn = core.open_uclrcde_db(db_path)
    try:
        row = conn.execute(
            "SELECT raw_text, sha256 FROM source_documents"
            " WHERE doc_id = ? AND case_id = ?", (doc_id, case_id)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError(f"{doc_id} is not locked for this case; the law is "
                         "checked against the locked text, not from memory")
    raw_text, stored_hash = row
    if _prove_hashlib.sha256(raw_text.encode("utf-8")).hexdigest() != stored_hash:
        raise ValueError("the locked document no longer matches its sealed hash; nothing was checked")
    section_text = _prove_extract_section(raw_text, section_label)

    def _norm(text: str) -> str:
        return " ".join(text.split()).strip().lower()

    claim_norm = _norm(claim_text)
    section_norm = _norm(section_text)
    if claim_norm in section_norm:
        result = "FOUND_SAME"
        note = "Their words are in the locked section, word for word."
    else:
        claim_words = set(re.findall(r"[a-z0-9]+", claim_norm))
        section_words = set(re.findall(r"[a-z0-9]+", section_norm))
        overlap = (len(claim_words & section_words) / len(claim_words)) if claim_words else 0.0
        if overlap >= 0.5:
            result = "FOUND_DIFFERENT"
            note = ("The locked section is about this, but their words are "
                    "not its words. The section's own words are shown.")
        else:
            result = "NOT_FOUND"
            note = "The locked section does not say this."
    return {"status": result, "doc_id": doc_id, "section_label": str(section_label).strip(),
            "section_text": section_text, "claim": claim_text.strip(),
            "note": note, "notice": core.LEGAL_INFORMATION_NOTICE}


def build_short_response(db_path, case_id: str, paper_id) -> dict:
    """The result: a short response. The order you want, the points
    in dispute with your proof for each, and one line for anything
    that is not relevant. Built with
    uclrcde_core.draft_point_by_point_response; every paragraph must
    be answered or marked not relevant first."""
    paper = _answer_load(db_path, case_id, paper_id)
    sheet = _prove_load(db_path, case_id, paper["sheet_id"])
    claims, answers = [], []
    disputed, agreed, not_relevant = [], [], []
    for para in paper["paragraphs"]:
        entry = paper["entries"].get(str(para["n"])) or {}
        claims.append(para["text"])
        if entry.get("relevant") is False:
            one_line = "This point is not relevant to the order asked for."
            answers.append(one_line)
            not_relevant.append({"n": para["n"], "line": one_line})
            continue
        if not (entry.get("answer") or "").strip():
            raise ValueError(
                f"paragraph {para['n']} has no answer yet; answer every "
                "point, or mark it not relevant, before the response is built")
        answers.append(entry["answer"])
        if entry.get("position") in ("disagree", "partly", "dont_know"):
            disputed.append({"n": para["n"], "position": entry["position"],
                             "line_id": entry.get("line_id", ""),
                             "their_text": para["text"],
                             "my_answer": entry["answer"],
                             "my_proof": entry.get("proof", ""),
                             "other_side_best": entry.get("other_side_best", "")})
        elif entry.get("position") == "agree":
            agreed.append(para["n"])
    draft = core.draft_point_by_point_response(
        db_path, case_id, claims, answers, [])
    return {"status": "OK", "paper_id": paper["paper_id"],
            "order_wanted": sheet["order_wanted"],
            "disputed": disputed, "agreed_points": agreed,
            "not_relevant": not_relevant, "conflicts": paper["conflicts"],
            "draft": draft, "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- B26 job 4a: does this count? (apccs #609)
#
# Five plain questions for each piece of proof. The person answers;
# the answers are kept beside the paper. What the person sees is a
# flag and the source it came from, never a ruling: only a judge can
# say whether a piece of proof counts.
#
# The flags come from stored sources, read firsthand on the dates
# they carry, and every one of them is NOT CHECKED until a lawyer's
# signature is recorded (batch rule 6):
#
#   - the court's own hearsay page (stored library entry pc-hearsay):
#     a letter from someone who is not there usually does not count;
#   - the BC Society of Transition Houses page on authenticating
#     digital evidence in BC family and civil courts: a text, email,
#     photo or social media post has to be shown to be what it claims
#     to be, by someone who can speak to it, and a conversation is
#     kept whole;
#   - Rule 171 (5) of the Provincial Court Family Rules (BC Laws):
#     an affidavit states only what the person could say in evidence
#     at a trial;
#   - Practice Direction FAM 13, direction 2 (the court's own PDF):
#     a document must not be provided on a USB stick or other
#     electronic storage device, including a video or audio file,
#     unless the court orders otherwise.

_PROOF_KINDS = ("text messages", "photo", "recording", "letter",
                "document", "note", "social media post", "other")
_PROOF_DIGITAL_KINDS = ("text messages", "photo", "recording",
                        "social media post")
_PROOF_YES_NO = ("yes", "no", "")

_PROOFCHECK_DIGITAL = {
    "id": "bcsth-digital-evidence",
    "name": ("Authentication of Digital Evidence for Protection Order "
             "Matters in BC Family Court or BC Civil Courts"),
    "owner": "BC Society of Transition Houses",
    "kind": "GUIDE",
    "url": ("https://bcsth.ca/digitalevidencetoolkit/authentication-of-"
            "digital-evidence-for-protection-order-matters-in-bc-"
            "family-court-or-bc-civil-courts/"),
    "checked": "2026-12-25",
    "status": "NOT CHECKED",
    "note": ("How to show that a text message, email, photo or social "
             "media post is what you say it is, for family or civil "
             "matters at the Provincial Court or Supreme Court of BC: "
             "the person who took the screenshot or photo says so, and "
             "a conversation is kept whole, not picked apart."),
    "not_covers": ("Written for protection order matters, and it is a "
                   "guide, not the court's own page."),
}

_PROOFCHECK_RULE_171 = {
    "id": "pcfr-171",
    "name": "Provincial Court Family Rules, Rule 171 (form of affidavits)",
    "owner": "BC Laws (King's Printer, Province of British Columbia)",
    "kind": "LAW",
    "url": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/120_2020",
    "checked": "2026-12-25",
    "status": "NOT CHECKED",
    "note": ("Rule 171 (5): an affidavit must state only what the person "
             "swearing or affirming it would be permitted to state in "
             "evidence at a trial. Rule 171 (6): it may contain "
             "statements of information and belief if the source is "
             "given."),
    "not_covers": "The whole of the rules; this record is Rule 171 only.",
}

_PROOFCHECK_FAM13 = {
    "id": "fam-13",
    "name": ("Practice Direction FAM 13 — Family Affidavits and "
             "Documents"),
    "owner": "Provincial Court of British Columbia",
    "kind": "COURT",
    "url": "https://provincialcourt.bc.ca/system/files/FAM-13.pdf",
    "checked": "2026-12-25",
    "effective": "2026-05-06",
    "status": "NOT CHECKED",
    "note": ("Direction 2: unless the court orders otherwise, a "
             "document must not be provided on a USB stick or other "
             "electronic data storage device including a video or "
             "audio file."),
    "not_covers": "Directions 1, 3 and 4 are used by the package (job 4b).",
}

_PROOF_TABLE = """
CREATE TABLE IF NOT EXISTS proof_items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    answers_json TEXT NOT NULL,
    flags_json TEXT NOT NULL,
    created_on TEXT NOT NULL
)
"""


def _proof_full_entry(entry_id: str) -> dict:
    for item in load_library_seed():
        if item.get("id") == entry_id:
            return {"id": entry_id, "name": item.get("name"),
                    "owner": item.get("owner"), "kind": item.get("kind"),
                    "url": item.get("url"), "checked": item.get("checked"),
                    "note": item.get("note"),
                    "not_covers": item.get("not_covers"),
                    "status": "NOT CHECKED"}
    return {}


def proof_check_info() -> dict:
    """The five questions and the stored sources the flags come from.
    Every source is shown with its owner, its date and its NOT
    CHECKED state: no lawyer has signed any of this."""
    return {
        "status": "OK",
        "questions": [
            "Who made it, and when?",
            "Who saw it happen, and can they come to court?",
            "Which line from \"What do I have to prove?\" is it for?",
            "Is it the whole thing? A conversation goes in complete, "
            "not in pieces.",
            "Is it a fact or an opinion?",
        ],
        "kinds": list(_PROOF_KINDS),
        "sources": {
            "hearsay": _proof_full_entry("pc-hearsay"),
            "digital": dict(_PROOFCHECK_DIGITAL),
            "rule_171": dict(_PROOFCHECK_RULE_171),
            "fam_13": dict(_PROOFCHECK_FAM13),
        },
        "ruling_line": ("Only a judge can say whether a piece of proof "
                        "counts. These are flags, not rulings."),
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def _proof_flags(kind: str, answers: dict, sources: dict) -> list:
    flags = []
    saw = (answers.get("saw_it") or "").strip().lower()
    saw_is_me = saw in ("me", "myself", "i", "i did", "i saw it")
    if answers.get("can_come") == "no" and (kind == "letter"
                                            or (saw and not saw_is_me)):
        flags.append({
            "code": "HEARSAY",
            "text": ("This is something somebody else said. The judge "
                     "usually can't rely on it."),
            "more": ("The court's own page explains why, and what to "
                     "do instead: the person who said it can come and "
                     "say it, or swear an affidavit of their own."),
            "source": sources["hearsay"],
        })
    if answers.get("whole") == "no":
        flags.append({
            "code": "NOT_WHOLE",
            "text": ("This is not the whole thing. A conversation goes "
                     "in complete, not in pieces."),
            "more": ("A part of a conversation, picked out on its own, "
                     "can look different from the whole of it. Keep "
                     "the whole conversation, with the dates and times "
                     "on it."),
            "source": sources["digital"],
        })
    if answers.get("fact_or_opinion") == "opinion":
        flags.append({
            "code": "OPINION",
            "text": ("This is an opinion, not a fact. A court decides "
                     "on facts; an opinion is not proof of the fact "
                     "itself."),
            "more": ("Rule 171 (5) of the Provincial Court Family "
                     "Rules: an affidavit must state only what the "
                     "person would be permitted to state in evidence "
                     "at a trial."),
            "source": sources["rule_171"],
        })
    if kind in _PROOF_DIGITAL_KINDS:
        flags.append({
            "code": "AUTHENTICATION",
            "text": ("Somebody will have to be able to say this is "
                     "what it claims to be: who made it, who took "
                     "it, and when."),
            "more": ("A screenshot or photo you took yourself is "
                     "easier to speak to than one an app made. Keep "
                     "the original, and do not edit it."),
            "source": sources["digital"],
        })
    if kind == "recording":
        flags.append({
            "code": "RECORDING_FORMAT",
            "text": ("A recording cannot be handed in on a USB stick "
                     "or as an audio or video file, unless the court "
                     "orders otherwise."),
            "more": ("Practice Direction FAM 13, direction 2. Ask "
                     "the registry how the court wants to hear it "
                     "before the day."),
            "source": sources["fam_13"],
        })
    return flags


def _proof_conn(db_path):
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_PROOF_TABLE)
    return conn


def record_proof_item(db_path, case_id: str, title: str, kind: str,
                      answers: dict, *, today: str | None = None) -> dict:
    """Keep one piece of proof and the person's five answers beside
    it, and work out its flags from the stored sources. The answers
    are stored exactly as answered; the flags are information, never
    a ruling."""
    _matter_row(db_path, case_id)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("say what the piece of proof is")
    if kind not in _PROOF_KINDS:
        raise ValueError(f"kind must be one of: {', '.join(_PROOF_KINDS)}")
    if not isinstance(answers, dict):
        raise ValueError("answers must be the five answers")
    clean = {}
    for key in ("made_by", "made_on", "saw_it"):
        value = answers.get(key, "")
        if not isinstance(value, str):
            raise ValueError(f"{key} must be text")
        clean[key] = value.strip()
    for key in ("can_come", "whole"):
        value = answers.get(key, "")
        if value not in _PROOF_YES_NO:
            raise ValueError(f"{key} must be yes, no or not answered")
        clean[key] = value
    fact_or_opinion = answers.get("fact_or_opinion", "")
    if fact_or_opinion not in ("fact", "opinion", ""):
        raise ValueError("fact_or_opinion must be fact, opinion or not answered")
    clean["fact_or_opinion"] = fact_or_opinion
    sheet_id = answers.get("sheet_id")
    line_id = (answers.get("line_id") or "").strip()
    if line_id and sheet_id is None:
        raise ValueError("a line needs its prove sheet; open the sheet first")
    if sheet_id is not None:
        sheet = _prove_load(db_path, case_id, sheet_id)
        ids = [line["line_id"] for line in sheet["lines"]]
        if line_id and line_id not in ids:
            raise ValueError(f"unknown line on that prove sheet: {line_id}")
    clean["sheet_id"] = sheet_id
    clean["line_id"] = line_id
    info = proof_check_info()
    flags = _proof_flags(kind, clean, info["sources"])
    conn = _proof_conn(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO proof_items (case_id, title, kind,"
                " answers_json, flags_json, created_on)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (case_id, title.strip(), kind, _prove_json.dumps(clean),
                 _prove_json.dumps(flags), _today(today)))
        item_id = cursor.lastrowid
    finally:
        conn.close()
    return {"status": "RECORDED", "item_id": item_id, "case_id": case_id,
            "title": title.strip(), "kind": kind, "answers": clean,
            "flags": flags, "ruling_line": info["ruling_line"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def proof_items_view(db_path, case_id: str) -> dict:
    """Every piece of proof kept for this case, with its answers and
    its flags beside it."""
    _matter_row(db_path, case_id)
    conn = _proof_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT item_id, title, kind, answers_json, flags_json,"
            " created_on FROM proof_items WHERE case_id = ?"
            " ORDER BY item_id", (case_id,)).fetchall()
    finally:
        conn.close()
    items = [{"item_id": row[0], "title": row[1], "kind": row[2],
              "answers": _prove_json.loads(row[3]),
              "flags": _prove_json.loads(row[4]), "created_on": row[5]}
             for row in rows]
    info = proof_check_info()
    return {"status": "OK", "case_id": case_id, "items": items,
            "sources": info["sources"], "ruling_line": info["ruling_line"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- B26 job 4b: the package (apccs #609)
#
# One finished package: the affidavit, its exhibits and page numbers
# through the whole thing, with a front index and one "Ready to hand
# in?" list. The app never signs, swears, files or sends anything.
#
# The affidavit is built from confirmed facts only: the facts the
# person entered on their prove sheet (job 3a), matched word for word.
# One fact to a paragraph, first person. A fact the person knows
# first-hand goes in as their own. A fact that came from somebody else
# goes in as information and belief, saying who told them and why
# they believe it (Rule 171 (6)); it can never go in as first-hand.
#
# The rules are locked first, from the same stored sources job 4a
# recorded, read firsthand on 2026-12-25 and NOT CHECKED until a
# lawyer signs them:
#
#   - Rule 171 of the Provincial Court Family Rules (BC Laws, Form
#     45): the affidavit opens with the person's name, address,
#     occupation and relationship to the parties; paragraphs and
#     pages are numbered consecutively; each exhibit has a
#     certificate signed by the person before whom the affidavit is
#     sworn; the affidavit states only what the person could say in
#     evidence at a trial; information and belief is allowed when
#     the source is given.
#   - Practice Direction FAM 13 (the court's own PDF, effective
#     2026-05-06): an affidavit is at most 25 pages including its
#     exhibits; no USB stick, audio or video files; no intimate
#     images -- a written description instead, and any that are
#     filed are sealed.
#   - Rule 173, cited for the copies part of the hand-in list.
#
# Exhibits are lettered in the order the affidavit first mentions
# them. An exhibit in the package that the affidavit never mentions
# is flagged, and so is a mention of an exhibit that is not in the
# package. The package is built with the document tool (job 4 of
# B25, apccs #600) and read back before it is handed over: the file
# must match the approved paragraphs, and every quote, date and
# amount in it must match the locked paper (the prove sheet, the
# proof items and what the person entered for this package). A
# change after the read-back closes the package again.
#
# The "Ready to hand in?" list checks what code can check and asks
# the person to tick the rest. The registry has the last word, and
# the screen says that.

import base64 as _pkg_base64
import re as _pkg_re

_PKG_FAM13_FULL = {
    "id": "fam-13",
    "name": ("Practice Direction FAM 13 — Family Affidavits and "
             "Documents"),
    "owner": "Provincial Court of British Columbia",
    "kind": "COURT",
    "url": "https://provincialcourt.bc.ca/system/files/FAM-13.pdf",
    "checked": "2026-12-25",
    "effective": "2026-05-06",
    "status": "NOT CHECKED",
    "note": ("Direction 1: an affidavit is at most 25 pages, "
             "including its exhibits. Direction 2: no USB stick or "
             "other electronic storage, including audio or video "
             "files, unless the court orders otherwise. Intimate "
             "images are not attached: a written description goes in "
             "instead, and any that are filed are sealed."),
    "not_covers": "The whole practice direction; this record is the parts the package uses.",
}

_PKG_RULE_173 = {
    "id": "pcfr-173",
    "name": "Provincial Court Family Rules, Rule 173 (copies)",
    "owner": "BC Laws (King's Printer, Province of British Columbia)",
    "kind": "LAW",
    "url": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/120_2020",
    "checked": "2026-12-25",
    "status": "NOT CHECKED",
    "note": ("Cited for the copies part of the hand-in list: who "
             "gets a copy of the package. Its text was located in "
             "the job 4 research on 2026-12-25; the list below asks "
             "the person who gets one rather than stating the rule."),
    "not_covers": "The whole of the rules; this record is Rule 173 only.",
}

_PKG_PAGE_LIMIT = 25
_PKG_FACT_SOURCES = ("first-hand", "somebody else")
_PKG_TICK_KEYS = ("signed_in_front", "copies_enough",
                  "proof_they_got_it")

_PKG_TABLE = """
CREATE TABLE IF NOT EXISTS affidavit_packages (
    package_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    sheet_id INTEGER NOT NULL,
    deponent_json TEXT NOT NULL,
    facts_json TEXT NOT NULL DEFAULT '[]',
    exhibits_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'OPEN',
    close_reason TEXT,
    paragraphs_json TEXT,
    docx_b64 TEXT,
    docx_sha256 TEXT,
    affidavit_pages INTEGER,
    ticks_json TEXT NOT NULL DEFAULT '{}',
    recipients_json TEXT NOT NULL DEFAULT '[]',
    created_on TEXT NOT NULL,
    built_on TEXT
)
"""

_PKG_DATE_RES = (
    _pkg_re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    _pkg_re.compile(r"\b(?:January|February|March|April|May|June|July|"
                    r"August|September|October|November|December)"
                    r" \d{1,2}, \d{4}\b"),
    _pkg_re.compile(r"\b\d{1,2} (?:January|February|March|April|May|"
                    r"June|July|August|September|October|November|"
                    r"December) \d{4}\b"),
)
_PKG_AMOUNT_RE = _pkg_re.compile(r"\$\s?\d[\d,]*(?:\.\d{2})?\b")
_PKG_QUOTE_RE = _pkg_re.compile(r'"([^"]+)"')


def _pkg_letter(n: int) -> str:
    """Exhibit letters in mention order: A, B, ..., Z, AA, AB, ..."""
    out = ""
    n += 1
    while n:
        n, rest = divmod(n - 1, 26)
        out = chr(ord("A") + rest) + out
    return out


def _pkg_conn(db_path):
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_PKG_TABLE)
    return conn


def _pkg_load(db_path, case_id: str, package_id) -> dict:
    conn = _pkg_conn(db_path)
    try:
        row = conn.execute(
            "SELECT package_id, case_id, sheet_id, deponent_json,"
            " facts_json, exhibits_json, status, close_reason,"
            " paragraphs_json, docx_b64, docx_sha256, affidavit_pages,"
            " ticks_json, recipients_json, created_on, built_on"
            " FROM affidavit_packages WHERE package_id = ?",
            (package_id,)).fetchone()
    finally:
        conn.close()
    if row is None or row[1] != case_id:
        raise ValueError(f"unknown package: {package_id}")
    return {
        "package_id": row[0], "case_id": row[1], "sheet_id": row[2],
        "deponent": _prove_json.loads(row[3]),
        "facts": _prove_json.loads(row[4]),
        "exhibits": _prove_json.loads(row[5]),
        "status": row[6], "close_reason": row[7],
        "paragraphs": _prove_json.loads(row[8]) if row[8] else None,
        "docx_b64": row[9], "docx_sha256": row[10],
        "affidavit_pages": row[11],
        "ticks": _prove_json.loads(row[12]),
        "recipients": _prove_json.loads(row[13]),
        "created_on": row[14], "built_on": row[15]}


def _pkg_save(db_path, package: dict) -> None:
    conn = _pkg_conn(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE affidavit_packages SET facts_json = ?,"
                " exhibits_json = ?, status = ?, close_reason = ?,"
                " paragraphs_json = ?, docx_b64 = ?, docx_sha256 = ?,"
                " affidavit_pages = ?, ticks_json = ?,"
                " recipients_json = ?, built_on = ?"
                " WHERE package_id = ?",
                (_prove_json.dumps(package["facts"]),
                 _prove_json.dumps(package["exhibits"]),
                 package["status"], package["close_reason"],
                 _prove_json.dumps(package["paragraphs"])
                 if package["paragraphs"] is not None else None,
                 package["docx_b64"], package["docx_sha256"],
                 package["affidavit_pages"],
                 _prove_json.dumps(package["ticks"]),
                 _prove_json.dumps(package["recipients"]),
                 package["built_on"], package["package_id"]))
    finally:
        conn.close()


def _pkg_close_if_built(package: dict, reason: str) -> None:
    """A change after the read-back closes the package again: the
    built file no longer matches what is recorded, so it is dropped
    and the package must be built again."""
    if package["status"] == "BUILT":
        package["status"] = "CLOSED"
        package["close_reason"] = reason
        package["paragraphs"] = None
        package["docx_b64"] = None
        package["docx_sha256"] = None
        package["affidavit_pages"] = None
        package["built_on"] = None


def package_info() -> dict:
    """The rules the package is built under, locked first: Rule 171
    and FAM 13 from the stored sources job 4a recorded, and Rule 173
    for the copies list. Every source is NOT CHECKED: no lawyer has
    signed any of this."""
    return {
        "status": "OK",
        "sources": {
            "rule_171": dict(_PROOFCHECK_RULE_171),
            "fam_13": dict(_PKG_FAM13_FULL),
            "rule_173": dict(_PKG_RULE_173),
        },
        "page_limit": _PKG_PAGE_LIMIT,
        "page_limit_note": ("FAM 13: an affidavit is at most 25 pages "
                            "including its exhibits."),
        "never_line": ("The app never signs, swears, files or sends "
                       "anything. It builds the package; you swear "
                       "it in front of a commissioner and hand it in "
                       "yourself."),
        "registry_line": "The registry has the last word.",
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def start_package(db_path, case_id: str, sheet_id, deponent: dict, *,
                  today: str | None = None) -> dict:
    """Start a package for one prove sheet. The opening of the
    affidavit follows Rule 171: the person's name, address,
    occupation and relationship to the parties, all filled in --
    a blank here is a blank in the affidavit."""
    _matter_row(db_path, case_id)
    sheet = _prove_load(db_path, case_id, sheet_id)
    if not isinstance(deponent, dict):
        raise ValueError("the affidavit opening must be given")
    clean = {}
    for key in ("name", "address", "occupation", "relationship"):
        value = deponent.get(key, "")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"the affidavit opening needs your {key} "
                "(Rule 171: name, address, occupation and how you "
                "are connected to the parties)")
        clean[key] = value.strip()
    conn = _pkg_conn(db_path)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO affidavit_packages (case_id, sheet_id,"
                " deponent_json, created_on) VALUES (?, ?, ?, ?)",
                (case_id, sheet["sheet_id"], _prove_json.dumps(clean),
                 _today(today)))
        package_id = cursor.lastrowid
    finally:
        conn.close()
    return {"status": "STARTED", "package_id": package_id,
            "case_id": case_id, "sheet_id": sheet["sheet_id"],
            "deponent": clean, "notice": core.LEGAL_INFORMATION_NOTICE}


def record_package_fact(db_path, case_id: str, package_id, fact: str,
                        source: str, source_name: str = "",
                        belief: str = "", exhibit_item_id=None,
                        first_hand=None) -> dict:
    """Put one confirmed fact into the affidavit. The fact must be
    one the person entered on the prove sheet, word for word: the
    affidavit is built from the locked paper, not from memory.

    source is "first-hand" (the person's own fact -- what the packet
    marks STATED BY YOU) or "somebody else". A fact from somebody
    else goes in as information and belief: it must say who told
    the person and why the person believes it (Rule 171 (6)), and
    it can never go in as first-hand."""
    _matter_row(db_path, case_id)
    package = _pkg_load(db_path, case_id, package_id)
    sheet = _prove_load(db_path, case_id, package["sheet_id"])
    if not isinstance(fact, str) or not fact.strip():
        raise ValueError("a fact must be non-empty text")
    fact = fact.strip()
    if fact not in sheet["facts"]:
        raise ValueError(
            "that fact is not in the locked paper: the affidavit is "
            "built only from the facts you entered on the prove "
            "sheet, word for word")
    if source not in _PKG_FACT_SOURCES:
        raise ValueError(
            "source must be 'first-hand' or 'somebody else'")
    if first_hand is True and source == "somebody else":
        raise ValueError(
            "a fact that came from somebody else cannot go in as "
            "first-hand; it goes in as information and belief, with "
            "who told you and why you believe it")
    if first_hand is False and source == "first-hand":
        raise ValueError(
            "a fact marked first-hand is your own fact; a fact from "
            "somebody else is marked 'somebody else'")
    if source == "somebody else":
        if not isinstance(source_name, str) or not source_name.strip():
            raise ValueError(
                "say who told you this fact (Rule 171 (6): "
                "information and belief must give the source)")
        if not isinstance(belief, str) or not belief.strip():
            raise ValueError(
                "say why you believe it (Rule 171 (6): information "
                "and belief must give the source and the grounds)")
    if any(entry["fact"] == fact for entry in package["facts"]):
        raise ValueError("that fact is already in this package")
    mention = None
    if exhibit_item_id is not None:
        view = proof_items_view(db_path, case_id)
        known = {item["item_id"] for item in view["items"]}
        if exhibit_item_id not in known:
            raise ValueError(
                f"unknown piece of proof for this case: {exhibit_item_id}")
        mention = exhibit_item_id
    package["facts"].append({
        "fact": fact, "source": source,
        "source_name": (source_name or "").strip(),
        "belief": (belief or "").strip(),
        "exhibit_item_id": mention})
    _pkg_close_if_built(
        package, "a fact was added after the package was built")
    _pkg_save(db_path, package)
    return {"status": "RECORDED", "package_id": package["package_id"],
            "facts": package["facts"],
            "package_status": package["status"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def record_package_exhibit(db_path, case_id: str, package_id,
                           item_id, pages) -> dict:
    """Add one kept piece of proof (job 4a) as an exhibit of the
    package, with the number of pages the printed exhibit runs to.
    The letter is worked out at build time, in the order the
    affidavit first mentions the exhibits."""
    _matter_row(db_path, case_id)
    package = _pkg_load(db_path, case_id, package_id)
    view = proof_items_view(db_path, case_id)
    titles = {item["item_id"]: item["title"] for item in view["items"]}
    if item_id not in titles:
        raise ValueError(
            f"unknown piece of proof for this case: {item_id}")
    if isinstance(pages, bool) or not isinstance(pages, int) or pages < 1:
        raise ValueError("an exhibit's pages must be a whole number, at least 1")
    if any(entry["item_id"] == item_id for entry in package["exhibits"]):
        raise ValueError("that exhibit is already in this package")
    package["exhibits"].append(
        {"item_id": item_id, "title": titles[item_id], "pages": pages})
    _pkg_close_if_built(
        package, "an exhibit was added after the package was built")
    _pkg_save(db_path, package)
    return {"status": "RECORDED", "package_id": package["package_id"],
            "exhibits": package["exhibits"],
            "package_status": package["status"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def _pkg_letters(package: dict) -> tuple:
    """Letter the exhibits in the order the affidavit first mentions
    them. Returns (letters {item_id: letter}, missing, unused):
    a mention with no exhibit in the package, and an exhibit in the
    package the affidavit never mentions -- both are flagged."""
    letters = {}
    missing = []
    for entry in package["facts"]:
        item_id = entry.get("exhibit_item_id")
        if item_id is None:
            continue
        if not any(e["item_id"] == item_id for e in package["exhibits"]):
            if item_id not in missing:
                missing.append(item_id)
        elif item_id not in letters:
            letters[item_id] = _pkg_letter(len(letters))
    unused = [e["item_id"] for e in package["exhibits"]
              if e["item_id"] not in letters]
    return letters, missing, unused


def _pkg_corpus(db_path, package: dict) -> str:
    """The locked paper the package is read back against: the prove
    sheet's section and facts, the case's kept proof items, and what
    the person entered for this package itself."""
    sheet = _prove_load(db_path, package["case_id"], package["sheet_id"])
    parts = [sheet["section_text"], sheet["order_wanted"]]
    parts.extend(sheet["facts"])
    view = proof_items_view(db_path, package["case_id"])
    for item in view["items"]:
        parts.append(item["title"])
        parts.extend(str(v) for v in item["answers"].values()
                     if isinstance(v, str))
    deponent = package["deponent"]
    parts.extend(deponent.values())
    for entry in package["facts"]:
        parts.append(entry["fact"])
        parts.append(entry.get("source_name", ""))
        parts.append(entry.get("belief", ""))
    for entry in package["exhibits"]:
        parts.append(entry["title"])
    return "\n".join(parts)


def _pkg_text_problems(texts: list, corpus: str) -> list:
    """Every quote, date and amount in the package must match the
    locked paper. Anything found in the package that is not in the
    paper is a problem, named one by one."""
    problems = []
    folded = corpus.casefold()
    for text in texts:
        for pattern in _PKG_DATE_RES:
            for found in pattern.findall(text):
                if found.casefold() not in folded:
                    problems.append(
                        {"check": "date not in the locked paper",
                         "detail": found})
        for found in _PKG_AMOUNT_RE.findall(text):
            if found.casefold() not in folded:
                problems.append(
                    {"check": "amount not in the locked paper",
                     "detail": found})
        for found in _PKG_QUOTE_RE.findall(text):
            if found.casefold() not in folded:
                problems.append(
                    {"check": "quote not in the locked paper",
                     "detail": found})
    return problems


def verify_package_bytes(data: bytes, paragraphs: list,
                         corpus: str) -> dict:
    """The read-back: the built file, reopened, must match the
    approved paragraphs, and every quote, date and amount in it
    must match the locked paper."""
    import uclrcde_document as document
    checked = document.verify_docx(data, paragraphs)
    if checked["status"] != "MATCH":
        return {"status": "DIFFERENT",
                "problems": [{"check": "file read back differently",
                              "detail": "the file does not match the "
                                        "approved paragraphs"}]}
    texts = [p["text"] for p in paragraphs]
    problems = _pkg_text_problems(texts, corpus)
    if problems:
        return {"status": "DIFFERENT", "problems": problems}
    return {"status": "MATCH", "problems": []}


def _pkg_paragraphs(package: dict, letters: dict) -> tuple:
    """Compose the package: front index, the affidavit (opening,
    then one numbered paragraph per fact), then the exhibit
    certificates. Returns (paragraphs, page_ranges, total_pages)."""
    deponent = package["deponent"]
    affidavit_pages = package["affidavit_pages"]
    ranges = []
    start = affidavit_pages + 1
    by_letter = sorted(
        ((letters[e["item_id"]], e) for e in package["exhibits"]
         if e["item_id"] in letters),
        key=lambda pair: pair[0])
    for letter, entry in by_letter:
        end = start + entry["pages"] - 1
        ranges.append({"letter": letter, "item_id": entry["item_id"],
                       "title": entry["title"], "pages": entry["pages"],
                       "page_start": start, "page_end": end})
        start = end + 1
    total = affidavit_pages + sum(e["pages"] for e in package["exhibits"])
    paragraphs = [
        {"kind": "TITLE", "text": "Affidavit package — index"},
        {"kind": "PLAIN",
         "text": (f"The affidavit of {deponent['name']}: pages 1 to "
                  f"{affidavit_pages}.")},
    ]
    for entry in ranges:
        paragraphs.append(
            {"kind": "PLAIN",
             "text": (f"Exhibit {entry['letter']} — {entry['title']}: "
                      f"pages {entry['page_start']} to "
                      f"{entry['page_end']}.")})
    paragraphs.append(
        {"kind": "PLAIN",
         "text": f"The whole package is {total} pages."})
    paragraphs.append({"kind": "HEADING", "text": "Affidavit"})
    paragraphs.append(
        {"kind": "PLAIN",
         "text": (f"I, {deponent['name']}, of {deponent['address']}, "
                  f"{deponent['occupation']}, the "
                  f"{deponent['relationship']} in this matter, say "
                  "as follows:")})
    for entry in package["facts"]:
        if entry["source"] == "somebody else":
            text = (f"I am told by {entry['source_name']}, and I "
                    f"believe it for this reason: {entry['belief']}. "
                    f"What I am told is this: {entry['fact']}")
        else:
            text = entry["fact"]
        item_id = entry.get("exhibit_item_id")
        if item_id is not None and item_id in letters:
            text += (f" This is shown in Exhibit "
                     f"{letters[item_id]}.")
        paragraphs.append({"kind": "NUMBERED", "text": text})
    if ranges:
        paragraphs.append(
            {"kind": "HEADING", "text": "Exhibit certificates"})
        for entry in ranges:
            paragraphs.append(
                {"kind": "PLAIN",
                 "text": (f"This is Exhibit {entry['letter']} "
                          f"referred to in the affidavit of "
                          f"{deponent['name']}, sworn (or affirmed) "
                          "before me at ____________, British "
                          "Columbia, on ____________.")})
            paragraphs.append(
                {"kind": "PLAIN",
                 "text": ("__________________________________  "
                          "A Commissioner for taking Affidavits in "
                          "British Columbia")})
    paragraphs.append(
        {"kind": "PLAIN",
         "text": ("This package was built by the app from the facts "
                  "and papers you recorded. The app never signs, "
                  "swears, files or sends anything.")})
    paragraphs.append(
        {"kind": "PLAIN", "text": core.LEGAL_INFORMATION_NOTICE})
    return paragraphs, ranges, total


def build_package(db_path, case_id: str, package_id, affidavit_pages,
                  *, today: str | None = None) -> dict:
    """Build the package with the document tool and read it back
    before it is handed over. The file is stored only when the
    read-back matches: the file against the approved paragraphs,
    and every quote, date and amount against the locked paper."""
    import uclrcde_document as document
    _matter_row(db_path, case_id)
    package = _pkg_load(db_path, case_id, package_id)
    if not package["facts"]:
        raise ValueError(
            "the affidavit has no facts yet; add the facts first")
    if (isinstance(affidavit_pages, bool)
            or not isinstance(affidavit_pages, int)
            or affidavit_pages < 1):
        raise ValueError(
            "the affidavit's pages must be a whole number, at least 1: "
            "count the printed pages of the affidavit, with this index")
    package["affidavit_pages"] = affidavit_pages
    letters, missing, unused = _pkg_letters(package)
    paragraphs, ranges, total = _pkg_paragraphs(package, letters)
    data = document.build_docx(paragraphs)
    corpus = _pkg_corpus(db_path, package)
    checked = verify_package_bytes(data, paragraphs, corpus)
    if checked["status"] != "MATCH":
        listing = "; ".join(
            f"{p['check']}: {p['detail']}" for p in checked["problems"])
        raise ValueError(
            f"PACKAGE_READBACK_MISMATCH: the package read back "
            f"differently from the locked paper; no file. {listing}")
    package["paragraphs"] = paragraphs
    package["docx_b64"] = _pkg_base64.b64encode(data).decode("ascii")
    package["docx_sha256"] = _prove_hashlib.sha256(data).hexdigest()
    package["status"] = "BUILT"
    package["close_reason"] = None
    package["built_on"] = _today(today)
    _pkg_save(db_path, package)
    flags = []
    if missing:
        flags.append(
            {"code": "MENTION_WITHOUT_EXHIBIT",
             "text": ("The affidavit mentions a piece of proof that "
                      "is not an exhibit in this package: item(s) "
                      + ", ".join(str(i) for i in missing) + ".")})
    if unused:
        flags.append(
            {"code": "EXHIBIT_NOT_MENTIONED",
             "text": ("An exhibit in this package is never mentioned "
                      "in the affidavit: item(s) "
                      + ", ".join(str(i) for i in unused) + ".")})
    if total > _PKG_PAGE_LIMIT:
        flags.append(
            {"code": "OVER_PAGE_LIMIT",
             "text": (f"The package is {total} pages. FAM 13: an "
                      f"affidavit is at most {_PKG_PAGE_LIMIT} pages "
                      "including its exhibits.")})
    return {"status": "BUILT", "package_id": package["package_id"],
            "letters": {str(k): v for k, v in letters.items()},
            "page_ranges": ranges, "total_pages": total,
            "page_limit": _PKG_PAGE_LIMIT,
            "over_page_limit": total > _PKG_PAGE_LIMIT,
            "flags": flags, "readback": checked["status"],
            "docx_sha256": package["docx_sha256"],
            "registry_line": "The registry has the last word.",
            "notice": core.LEGAL_INFORMATION_NOTICE}


def _pkg_reverify(db_path, package: dict) -> None:
    """Re-check a built package against its stored file. If the
    file no longer matches what was approved and read back, the
    package is closed again."""
    if package["status"] != "BUILT" or not package["docx_b64"]:
        return
    try:
        data = _pkg_base64.b64decode(package["docx_b64"])
        digest_ok = (_prove_hashlib.sha256(data).hexdigest()
                     == package["docx_sha256"])
    except Exception:
        digest_ok = False
    if not digest_ok:
        _pkg_close_if_built(
            package, "the built file changed after the read-back")
        _pkg_save(db_path, package)
        return
    corpus = _pkg_corpus(db_path, package)
    checked = verify_package_bytes(data, package["paragraphs"], corpus)
    if checked["status"] != "MATCH":
        _pkg_close_if_built(
            package, "the built file no longer matches the locked paper")
        _pkg_save(db_path, package)


def package_view(db_path, case_id: str, package_id) -> dict:
    """The whole package as it stands: the opening, the facts with
    their sources, the exhibits with their letters and pages, the
    flags, and whether the built file still matches its read-back."""
    _matter_row(db_path, case_id)
    package = _pkg_load(db_path, case_id, package_id)
    _pkg_reverify(db_path, package)
    package = _pkg_load(db_path, case_id, package_id)
    letters, missing, unused = _pkg_letters(package)
    ranges = []
    total = None
    if package["affidavit_pages"]:
        _, ranges, total = _pkg_paragraphs(package, letters)
    return {"status": package["status"],
            "package_id": package["package_id"],
            "case_id": case_id, "sheet_id": package["sheet_id"],
            "deponent": package["deponent"],
            "facts": package["facts"],
            "exhibits": package["exhibits"],
            "letters": {str(k): v for k, v in letters.items()},
            "mentions_without_exhibit": missing,
            "exhibits_not_mentioned": unused,
            "page_ranges": ranges, "total_pages": total,
            "page_limit": _PKG_PAGE_LIMIT,
            "docx_sha256": package["docx_sha256"],
            "close_reason": package["close_reason"],
            "paragraphs": package["paragraphs"],
            "registry_line": "The registry has the last word.",
            "never_line": package_info()["never_line"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def package_checklist(db_path, case_id: str, package_id, ticks=None,
                      recipients=None) -> dict:
    """"Ready to hand in?" One list for the whole package. Code
    checks what it can: every blank filled, every page there, the
    exhibits matching the affidavit, the page limit, the read-back.
    The rest the person ticks: signed in front of the right person,
    enough copies, proof they got it. The registry has the last
    word."""
    _matter_row(db_path, case_id)
    package = _pkg_load(db_path, case_id, package_id)
    if ticks is not None:
        if not isinstance(ticks, dict):
            raise ValueError("ticks must be the list of what you have done")
        for key, value in ticks.items():
            if key not in _PKG_TICK_KEYS:
                raise ValueError(f"unknown item to tick: {key}")
            if not isinstance(value, bool):
                raise ValueError(f"the tick for {key} must be true or false")
        package["ticks"].update(ticks)
    if recipients is not None:
        if (not isinstance(recipients, list)
                or any(not isinstance(r, str) or not r.strip()
                       for r in recipients)):
            raise ValueError(
                "who gets a copy must be a list of names or roles")
        package["recipients"] = [r.strip() for r in recipients]
    if ticks is not None or recipients is not None:
        _pkg_save(db_path, package)
    _pkg_reverify(db_path, package)
    package = _pkg_load(db_path, case_id, package_id)
    letters, missing, unused = _pkg_letters(package)
    deponent_ok = all(
        (package["deponent"].get(k) or "").strip()
        for k in ("name", "address", "occupation", "relationship"))
    facts_ok = bool(package["facts"]) and all(
        e["source"] == "first-hand"
        or ((e.get("source_name") or "").strip()
            and (e.get("belief") or "").strip())
        for e in package["facts"])
    pages_ok = bool(package["affidavit_pages"]) and all(
        e["pages"] >= 1 for e in package["exhibits"])
    total = None
    if package["affidavit_pages"]:
        total = (package["affidavit_pages"]
                 + sum(e["pages"] for e in package["exhibits"]))
    items = [
        {"key": "blanks_filled", "checked_by": "code",
         "label": "Every blank filled: the affidavit opening and "
                  "every fact's source",
         "ok": bool(deponent_ok and facts_ok)},
        {"key": "pages_all_there", "checked_by": "code",
         "label": "Every page there: the affidavit's pages counted "
                  "and every exhibit's pages counted",
         "ok": bool(pages_ok)},
        {"key": "exhibits_match", "checked_by": "code",
         "label": "Every exhibit mentioned in the affidavit, and "
                  "every mention has its exhibit",
         "ok": not missing and not unused},
        {"key": "page_limit", "checked_by": "code",
         "label": f"At most {_PKG_PAGE_LIMIT} pages in the whole "
                  "package, exhibits included (FAM 13)",
         "ok": total is not None and total <= _PKG_PAGE_LIMIT},
        {"key": "readback_ok", "checked_by": "code",
         "label": "The built file read back and matches the locked "
                  "paper",
         "ok": package["status"] == "BUILT"},
        {"key": "signed_in_front", "checked_by": "you",
         "label": "Signed in front of the right person (a "
                  "commissioner for taking affidavits)",
         "ok": bool(package["ticks"].get("signed_in_front"))},
        {"key": "who_gets_one", "checked_by": "code",
         "label": "Who gets a copy is written down (Rule 173)",
         "ok": bool(package["recipients"])},
        {"key": "copies_enough", "checked_by": "you",
         "label": "Enough copies made for everyone on the list, "
                  "and one for you",
         "ok": bool(package["ticks"].get("copies_enough"))},
        {"key": "proof_they_got_it", "checked_by": "you",
         "label": "Proof that they got it (how and when each copy "
                  "was delivered)",
         "ok": bool(package["ticks"].get("proof_they_got_it"))},
    ]
    return {"status": "OK", "package_id": package["package_id"],
            "package_status": package["status"],
            "items": items,
            "ready": all(item["ok"] for item in items),
            "total_pages": total, "page_limit": _PKG_PAGE_LIMIT,
            "recipients": package["recipients"],
            "registry_line": "The registry has the last word.",
            "never_line": package_info()["never_line"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


# ---------------------------------------------------------------- B26 job 5: be ready for anything (apccs #610)
# Existing bytes above are unchanged. New layer: preparation cards
# for what could happen before, in the room and after a hearing --
# one card per line of the issue's table, each with its source (or an
# honest "no source found yet" and a person to call), get-ready
# ticks, and a place for the person's own words; a practise check
# that compares an answer with the person's confirmed facts and
# keeps nothing; a two-page print; and an after page for notes and
# the order. This is not a live helper: no screen here is for use in
# a courtroom. What goes into the room is paper. Every card stays
# NOT CHECKED until a lawyer signs it; the signing machinery is
# uclrcde_law_math's practice guides (import_practice_guide /
# sign_practice_guide), used below, never replaced.

_PREP_CHECKED = "2026-12-25"

_PREP_SOURCES = {
    "pcfr": {
        "id": "pcfr-120-2020",
        "name": "Provincial Court Family Rules (B.C. Reg. 120/2020)",
        "owner": "BC Laws (King's Printer, Province of British Columbia)",
        "kind": "LAW",
        "url": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/120_2020",
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": ("The rules the cards cite. Read firsthand on "
                 "2026-12-25 in the current consolidation (as amended "
                 "to 1 May 2026): Rules 8, 114, 118, 120, 159, "
                 "163.1, 164, 167 and 170 were checked word for "
                 "word, and Rules 112 and 135 against the rules' "
                 "own contents list. Rules 14 and 66 to 68 are "
                 "cited as recorded in the issue's table."),
        "not_covers": "The whole of the rules; each card names the rule it uses.",
    },
    "fla": {
        "id": "fla-2011",
        "name": "Family Law Act, S.B.C. 2011, c. 25",
        "owner": "BC Laws (King's Printer, Province of British Columbia)",
        "kind": "LAW",
        "url": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/11025_10",
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": ("Section 233 was read firsthand on 2026-12-25: an "
                 "appeal of a Provincial Court order under the Act "
                 "goes to the Supreme Court, except an interim "
                 "order, and the time limit is 40 days beginning on "
                 "the day after the order is made. Sections 47, 152 "
                 "and 215 are cited as recorded in the issue's "
                 "table."),
        "not_covers": "The whole Act; each card names the section it uses.",
    },
    "memo": {
        "id": "bcsc-memo",
        "name": ("Memorandum on trial procedure, civil and family "
                "(September 2023)"),
        "owner": "BC Supreme Court",
        "kind": "COURT",
        "url": ("https://www.bccourts.ca/supreme_court/self-represented_litigants/"
                "Memorandum_to_SLRs_on_Trial_Procedure_and_Evidence.pdf"),
        "checked": _PREP_CHECKED,
        "reviewed": "2023-09",
        "status": "NOT CHECKED",
        "note": ("The Supreme Court's memorandum to people "
                 "representing themselves, on trial procedure and "
                 "evidence: opening, telling your own story, "
                 "cross-examination, objections, exhibits and "
                 "closing. Page numbers are the ones the issue's "
                 "table records."),
        "not_covers": ("BC Supreme Court trials; it is an overview, "
                       "not advice, and not Provincial Court "
                       "procedure."),
    },
    "handbook": {
        "id": "cjc-family",
        "name": "Family Law Handbook for Self-Represented Litigants",
        "owner": "Canadian Judicial Council",
        "kind": "GUIDE",
        "url": ("https://cjc-ccm.ca/sites/default/files/documents/2021/"
                "Family%20Handbook%20-%20EN%20MASTER%20rev1%202021-06-03.pdf"),
        "checked": _PREP_CHECKED,
        "reviewed": "2021-06-03",
        "status": "NOT CHECKED",
        "note": ("What to prove and how (pages 74 to 77), evidence, "
                 "objections and cross-examination (pages 127 to "
                 "131). Page numbers are the ones the issue's table "
                 "records."),
        "not_covers": ("Canada-wide family process in general; not "
                       "BC's rules, forms or registries."),
    },
    "form22": {
        "id": "form22-guidebook",
        "name": ("Guidebook: preparing a trial readiness statement "
                "(March 2025)"),
        "owner": "Government of British Columbia",
        "kind": "FORM",
        "url": ("https://www2.gov.bc.ca/assets/gov/law-crime-and-justice/"
                "courthouse-services/court-files-records/court-forms/"
                "family/pfa735-guidebook.pdf"),
        "checked": _PREP_CHECKED,
        "reviewed": "2025-03-12",
        "status": "NOT CHECKED",
        "note": ("The guidebook for Form 22, the trial readiness "
                 "statement: exchanging papers, experts and "
                 "interpreters before a Provincial Court family "
                 "trial."),
        "not_covers": "The guidebook only; the rules are the Rules.",
    },
    "room": {
        "id": "pc-room",
        "name": "Courtroom procedures, conduct and customs",
        "owner": "Provincial Court of British Columbia",
        "kind": "COURT",
        "url": ("https://provincialcourt.bc.ca/navigating-court-case/"
                "information-all-types-cases/courtroom-basics/"
                "courtroom-procedures-conduct-and-customs"),
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": ("The court's own page on how a courtroom works, "
                 "read firsthand on 2026-12-25: standing, forms of "
                 "address, copies, passing papers through the "
                 "clerk, and what a judge can and cannot do for a "
                 "person without a lawyer."),
        "not_covers": "Customs and procedure, not the law of evidence.",
    },
    "support": {
        "id": "pc-support",
        "name": "Bringing a support person to family court",
        "owner": "Provincial Court of British Columbia",
        "kind": "COURT",
        "url": ("https://provincialcourt.bc.ca/navigating-court-case/"
                "family/bringing-support-person-family-court"),
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": ("The court's own page: a support person can take "
                 "notes and sort papers; they cannot speak for the "
                 "person; at a conference, ask first."),
        "not_covers": "Support persons only.",
    },
    "hearsay": {
        "id": "pc-hearsay",
        "name": "Hearsay evidence",
        "owner": "Provincial Court of British Columbia",
        "kind": "COURT",
        "url": ("https://provincialcourt.bc.ca/navigating-court-case/"
                "information-all-types-cases/courtroom-basics/"
                "evidence-and-oaths/hearsay-evidence"),
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": "The court's own page on hearsay and its exceptions.",
        "not_covers": "Evidence in general; hearsay only.",
    },
    "trial": {
        "id": "pc-trial",
        "name": "Family trial",
        "owner": "Provincial Court of British Columbia",
        "kind": "COURT",
        "url": ("https://provincialcourt.bc.ca/navigating-court-case/"
                "family/family-matters-related-separation-family-law-act/"
                "family-trial"),
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": "The court's own page on how a family trial runs and ends.",
        "not_covers": "An overview; the rules are the Rules.",
    },
    "enforce": {
        "id": "pc-enforce",
        "name": "Enforcing family orders",
        "owner": "Provincial Court of British Columbia",
        "kind": "COURT",
        "url": ("https://provincialcourt.bc.ca/navigating-court-case/"
                "family/family-matters-related-separation-family-law-act/"
                "enforcing-family-orders"),
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": ("The court's own page on enforcing family orders. "
                 "Support payments also have an agency: the BC "
                 "Family Maintenance Agency (bcfma.ca)."),
        "not_covers": "Enforcement only.",
    },
    "bcsth": {
        "id": "bcsth-objections",
        "name": "Objections to Evidence",
        "owner": "BC Society of Transition Houses",
        "kind": "GUIDE",
        "url": "https://bcsth.ca/digitalevidencetoolkit/objections-to-evidence/",
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": ("Read firsthand on 2026-12-25. An overview of "
                 "common objections in BC Provincial Court and "
                 "Supreme Court proceedings, including answering "
                 "one: the person whose evidence or question was "
                 "objected to explains to the judge why it belongs "
                 "in the hearing. The guide says it is an overview, "
                 "not a complete guide to objections."),
        "not_covers": "An overview, not the whole law of objections.",
    },
    "remote": {
        "id": "pc-remote",
        "name": ("Remote Attendance in the Provincial Court (NP 21); "
                "Provincial Court remote proceedings"),
        "owner": ("Provincial Court of British Columbia; Legal Aid BC "
                  "(Family Law in BC)"),
        "kind": "COURT",
        "url": ("https://www.familylawinbc.ca/bc-legal-system/if-you-have-go-court/"
                "provincial-court-remote-proceedings"),
        "checked": _PREP_CHECKED,
        "status": "NOT CHECKED",
        "note": ("Read firsthand on 2026-12-25. Family Law in BC's "
                 "page: if a person is not clear what to do, call "
                 "the registry; a person who misses a conference or "
                 "pre-trial application for a technical reason "
                 "still has to obey orders made in their absence."),
        "not_covers": ("Conferences and pre-trial applications in "
                       "the main; trial attendance is set by the "
                       "court for the day."),
    },
}

_PREP_PEOPLE = {
    "duty": {
        "id": "duty",
        "name": "Family duty counsel",
        "owner": "Legal Aid BC",
        "url": "https://legalaid.bc.ca/services/family-duty-counsel",
        "note": ("Lawyers paid by Legal Aid BC who can give free "
                 "legal advice, including at court."),
    },
    "counter": {
        "id": "counter",
        "name": "The court registry counter",
        "owner": "Court Services BC",
        "url": "https://courtservicesbc.waitwell.ca/",
        "note": ("Registry staff can explain procedure and forms. "
                 "They cannot give legal advice."),
    },
}

_PREP_STOP_ORDER = ("safety", "which-court", "before-you-file",
                    "file-or-reply", "serve", "first-meeting",
                    "settle", "get-ready", "proof", "hearing",
                    "order", "after")
_PREP_WHEN_ORDER = ("before", "room", "after")
_PREP_BANNER = "This may never happen."
_PREP_GUIDE_TOPIC = "hearing preparation"

_PREP_CARDS = [
    # ---------------------------------------------------------- before
    {"id": "late-papers", "when": "before", "stop": "get-ready",
     "title": "Their papers come late, or never",
     "know": ("Each side gives the other side the papers they plan "
              "to rely on. At the trial preparation conference a "
              "judge can set dates for that, and the trial "
              "readiness statement (Form 22) records where things "
              "stand."),
     "ready": ["Work out which papers are still missing",
               "Write down when each one was asked for",
               "Keep proof of asking: the letter or email and its date"],
     "source": "form22",
     "check": ("Guidebook: preparing a trial readiness statement "
               "(March 2025); Provincial Court Family Rules, Rule 112"),
     "person": None},
    {"id": "more-time", "when": "before", "stop": "get-ready",
     "title": "Asking for more time",
     "know": ("Rule 114: an application to adjourn a trial is made "
              "more than 45 days before the trial date, or more "
              "than 7 days before if every party consents. Later "
              "than that takes special circumstances. Without an "
              "application, a judge may adjourn a trial at any time."),
     "ready": ["Count back 45 days and 7 days from the trial date",
               "Write the reason more time is needed",
               "Ask the other side whether they agree, and keep their answer"],
     "source": "pcfr",
     "check": "Provincial Court Family Rules, Rule 114 (BC Laws)",
     "person": None},
    {"id": "witness-wont-come", "when": "before", "stop": "proof",
     "title": "A witness will not come",
     "know": ("Rule 118: a witness is required to attend with a "
              "subpoena in Form 23, served in person by an adult at "
              "least 7 days before the day, with reasonable "
              "estimated travelling expenses paid when it is "
              "served. A witness who is served must attend and "
              "bring the records the subpoena names."),
     "ready": ["Fill in Form 23 for each witness",
               "Arrange personal service at least 7 days before",
               "Have the travelling expenses ready to hand over at service"],
     "source": "pcfr",
     "check": "Provincial Court Family Rules, Rule 118 (BC Laws)",
     "person": None},
    {"id": "expert-report", "when": "before", "stop": "proof",
     "title": "An expert's report",
     "know": ("Rule 120: an expert's written summary or report is "
              "served on each other party at least 60 days before "
              "it is used, unless a trial judge shortens the time. "
              "To require the other side's expert to attend for "
              "questioning, serve a notice at least 30 days before "
              "the trial date."),
     "ready": ["Calendar the 60-day and 30-day dates from the trial date",
               "Keep the served copy and the proof of service",
               "Write the questions the expert will need to answer"],
     "source": "pcfr",
     "check": "Provincial Court Family Rules, Rule 120 (BC Laws)",
     "person": None},
    {"id": "interpreter", "when": "before", "stop": "get-ready",
     "title": "An interpreter is needed",
     "know": ("The Form 22 guidebook covers interpreters for the "
              "trial. The point of the card: book early, so the "
              "interpreter is there on the day."),
     "ready": ["Tell the registry an interpreter is needed, and for which language",
               "Write down the name of the person spoken to, and the date"],
     "source": "form22",
     "check": ("Guidebook: preparing a trial readiness statement "
               "(March 2025), interpreters"),
     "person": None},
    {"id": "support-person", "when": "before", "stop": "hearing",
     "title": "Bringing a support person",
     "know": ("A support person can sit with the person, take "
              "notes and help sort papers. They cannot speak for "
              "the person. At a conference, ask the judge first."),
     "ready": ["Choose the person and tell them what they can and cannot do",
               "Bring a notebook and pen for them"],
     "source": "support",
     "check": ("Provincial Court of BC: Bringing a support person "
               "to family court"),
     "person": None},
    {"id": "afraid", "when": "before", "stop": "safety",
     "title": "Afraid of the other person",
     "know": ("Protection comes first. The rules provide for "
              "protection orders, and for a judge to allow other "
              "ways for a person to be questioned, so a person "
              "does not have to face the other person directly."),
     "ready": ["Write down what is feared, in plain facts",
               "Tell the registry about the concern before the day",
               "Keep the protection order, if there is one, with the trial papers"],
     "source": "pcfr",
     "check": ("Provincial Court Family Rules, Rules 14, 66 to 68 "
               "and 112 (BC Laws)"),
     "person": None},
    {"id": "last-minute-deal", "when": "before", "stop": "settle",
     "title": "A last-minute deal",
     "know": ("Rule 8: parties may come to an agreement or "
              "otherwise reach resolution about family law issues "
              "at any time -- including on the day. The answer is "
              "worked out before the day: what can be accepted, "
              "and what cannot."),
     "ready": ["Write the best outcome that can be accepted",
               "Write the point past which there is no agreement",
               "Bring a pen and paper for writing the agreement down"],
     "source": "pcfr",
     "check": ("Provincial Court Family Rules, Rule 8 (BC Laws); "
               "Form 22 guidebook"),
     "person": None},
    {"id": "attend-another-way", "when": "before", "stop": "hearing",
     "title": "Attending another way (phone or video)",
     "know": ("Rule 163.1: court appearances are attended in "
              "person, unless the chief judge directs a class of "
              "appearances to be held by telephone or video. "
              "Rule 164: the court may allow a person to attend "
              "another way, and may consider distance, illness or "
              "disability, cost, and security concerns including "
              "family violence."),
     "ready": ["Write the reason attending in person is hard",
               "Ask the registry how to apply, well before the day",
               "Keep the court's answer with the trial papers"],
     "source": "pcfr",
     "check": ("Provincial Court Family Rules, Rules 163.1 and 164 "
               "(BC Laws)"),
     "person": None},
    # ---------------------------------------------------------- in the room
    {"id": "where-to-sit", "when": "room", "stop": "hearing",
     "title": "Where to sit, when to stand, what to call the judge",
     "know": ("From the court's own page: when the judge enters "
              "and leaves, the clerk says 'All rise' and everyone "
              "stands, unless standing is difficult. People stand "
              "when they speak and when the judge speaks to them. "
              "A Provincial Court judge is called 'Your Honour' in "
              "court."),
     "ready": ["Practise introducing yourself in one line",
               "Bring water; food and other drinks stay outside"],
     "source": "room",
     "check": ("Provincial Court of BC: Courtroom procedures, "
               "conduct and customs"),
     "person": None},
    {"id": "want-to-speak", "when": "room", "stop": "hearing",
     "title": "Wanting to speak",
     "know": ("From the court's own page: stand to let the judge "
              "know speaking is wanted, and wait until the judge "
              "acknowledges, then speak. Sit when the other side "
              "is speaking. Wait for a turn and do not interrupt: "
              "two voices at once cannot be heard or recorded."),
     "ready": ["Write the first sentence of each point, so it is ready",
               "Bring a notebook to write down things to answer later"],
     "source": "room",
     "check": ("Provincial Court of BC: Courtroom procedures, "
               "conduct and customs"),
     "person": None},
    {"id": "opening", "when": "room", "stop": "hearing",
     "title": "Your opening",
     "know": ("The opening says the order being asked for and what "
              "the proof will show. The opening itself is not "
              "proof."),
     "ready": ["Write the order being asked for, in one or two lines",
               "List what each witness and paper will show"],
     "source": "memo",
     "check": "Memorandum on trial procedure, civil and family, page 4",
     "person": None},
    {"id": "own-story", "when": "room", "stop": "hearing",
     "title": "Telling your own story",
     "know": ("A person tells their own story with nobody asking "
              "questions: in order, first-hand, facts only."),
     "ready": ["Write the story as a list of dates and facts",
               "Take out anything somebody else said, or mark whose it is"],
     "source": "memo",
     "check": ("Memorandum on trial procedure, civil and family, "
               "pages 7 and 8"),
     "person": None},
    {"id": "show-a-paper", "when": "room", "stop": "hearing",
     "title": "Showing the judge a paper",
     "know": ("For the judge to see a paper, someone who knows it "
              "says what it is, or both sides agree it can go in. "
              "The court's page says: bring the original and at "
              "least three copies of documents."),
     "ready": ["Make the original and at least three copies of each paper",
               "Write, for each paper, who can say what it is"],
     "source": "memo",
     "check": ("Memorandum on trial procedure, civil and family, "
               "pages 4 and 5; Family Law Handbook, pages 130 and 131"),
     "person": None},
    {"id": "never-seen", "when": "room", "stop": "hearing",
     "title": "They bring out something never seen before",
     "know": ("No BC or Canadian official source found for this "
              "yet (searched 2026-12-25). The exchange duties are "
              "in the card 'Their papers come late, or never'. "
              "Family duty counsel can be asked about it on the "
              "day."),
     "ready": ["Write down what the paper is and when it was first seen",
               "Note that it was not given before the day"],
     "source": None,
     "check": "No source found yet (searched 2026-12-25)",
     "person": "duty"},
    {"id": "object", "when": "room", "stop": "hearing",
     "title": "Objecting to a question or a paper",
     "know": ("To object: stand at once, say so, give the reason, "
              "and wait for the judge. Usual reasons from the "
              "Memorandum: leading their own witness, several "
              "questions at once, not relevant, arguing, repeating, "
              "vague, hearsay, guessing, an opinion from someone "
              "who is not an expert."),
     "ready": ["Write the usual reasons on a card to have them at hand",
               "Practise saying: 'I object -- that question asks the witness to guess.' (change the reason to fit)"],
     "source": "memo",
     "check": ("Memorandum on trial procedure, civil and family, "
               "page 6; Family Law Handbook, pages 129 and 130"),
     "person": None},
    {"id": "objected-to", "when": "room", "stop": "hearing",
     "title": "They object to you: how to answer",
     "know": ("When the other side objects, the witness waits "
              "until the judge decides. The BC Society of "
              "Transition Houses guide on objections explains: "
              "the person whose evidence or question was objected "
              "to explains to the judge why it belongs in the "
              "hearing."),
     "ready": ["Write, for each main paper and question, one line on why it belongs",
               "Practise stopping mid-sentence when an objection is made"],
     "source": "bcsth",
     "check": ("BC Society of Transition Houses: Objections to "
               "Evidence; Memorandum on trial procedure, page 6"),
     "person": None},
    {"id": "question-not-allowed", "when": "room", "stop": "hearing",
     "title": "A question is not allowed",
     "know": ("If the judge does not allow a question, the judge "
              "may tell the person to ask it another way."),
     "ready": ["Write a second, simpler way to ask each important question"],
     "source": "handbook",
     "check": "Family Law Handbook, page 129",
     "person": None},
    {"id": "hearsay-repeat", "when": "room", "stop": "hearing",
     "title": "Repeating what somebody else said",
     "know": ("A witness repeating what somebody else said "
              "usually does not count. There are exceptions. One "
              "is for children: Rule 115 lets a trial judge admit "
              "a child's evidence, including hearsay, in the way "
              "the judge considers appropriate. The court's "
              "hearsay page explains the rule and its exceptions."),
     "ready": ["Mark each fact that came from somebody else",
               "For each marked fact, write who can say it first-hand"],
     "source": "hearsay",
     "check": ("Provincial Court of BC: Hearsay evidence; "
               "Provincial Court Family Rules, Rule 115"),
     "person": None},
    {"id": "opinion", "when": "room", "stop": "hearing",
     "title": "Giving an opinion",
     "know": ("A witness gives facts. An opinion is usually only "
              "for an expert."),
     "ready": ["Mark opinions in the story list and turn them into the facts under them"],
     "source": "memo",
     "check": ("Memorandum on trial procedure, civil and family, "
               "pages 5 and 6"),
     "person": None},
    {"id": "question-other-side", "when": "room", "stop": "hearing",
     "title": "Questioning the other side",
     "know": ("Questioning the other side: the answer may be "
              "suggested in the question. One short question at a "
              "time. No arguing with the witness."),
     "ready": ["Write questions one to a line, each short",
               "Put the most important questions first"],
     "source": "memo",
     "check": ("Memorandum on trial procedure, civil and family, "
               "page 7; Family Law Handbook, pages 127 and 128"),
     "person": None},
    {"id": "your-version", "when": "room", "stop": "hearing",
     "title": "Putting your version to their witness",
     "know": ("A version of events that will be told differently "
              "later is put to that witness now, while they are "
              "there to answer it."),
     "ready": ["Write, for each witness, the points to put to them"],
     "source": "memo",
     "check": ("Memorandum on trial procedure, civil and family, "
               "page 7; Family Law Handbook, page 128"),
     "person": None},
    {"id": "let-it-go-by", "when": "room", "stop": "hearing",
     "title": "Letting something go by",
     "know": ("If something the other side says is let go by, "
              "the judge may accept it as true."),
     "ready": ["Keep a running list during the hearing of points to answer",
               "Write the answer to each point as it comes up"],
     "source": "memo",
     "check": "Memorandum on trial procedure, civil and family, page 7",
     "person": None},
    {"id": "rather-not-question", "when": "room", "stop": "hearing",
     "title": "Rather not question that witness",
     "know": "Nobody has to question a witness. Passing is allowed.",
     "ready": ["Decide before the day which witnesses to question, and which to pass"],
     "source": "memo",
     "check": "Memorandum on trial procedure, civil and family, page 7",
     "person": None},
    {"id": "their-lawyer-questions-you", "when": "room", "stop": "hearing",
     "title": "Their lawyer questions you",
     "know": ("No BC or Canadian official source found for this "
              "yet (searched 2026-12-25). The Handbook warns a "
              "person's own witnesses about the other side's "
              "questions (pages 127 and 128), but no source found "
              "covers being questioned as the person in the case. "
              "Family duty counsel can be asked before the day."),
     "ready": ["Read the confirmed facts over, so dates and amounts are steady",
               "Practise answering with the practise questions on this screen"],
     "source": None,
     "check": "No source found yet (searched 2026-12-25)",
     "person": "duty"},
    {"id": "didnt-understand", "when": "room", "stop": "hearing",
     "title": "Not understanding the judge",
     "know": ("The Memorandum: a person who did not understand "
              "the judge can ask about procedure in open court."),
     "ready": ["Practise the sentence: 'Your Honour, I did not understand. Please explain the procedure.'"],
     "source": "memo",
     "check": "Memorandum on trial procedure, civil and family, page 9",
     "person": None},
    {"id": "froze", "when": "room", "stop": "hearing",
     "title": "Freezing, or getting upset: asking for a break",
     "know": ("Only part of a source found: the court's support "
              "person page covers bringing someone who can sit "
              "with the person, take notes and sort papers. No "
              "full official source found for asking for a break "
              "(searched 2026-12-25). The words can be written on "
              "a card today, in case speaking is hard on the day."),
     "ready": ["Write the sentence for the support person card: 'Your Honour, I need a short break.'",
               "Agree with the support person how they will pass the card or a note"],
     "source": "support",
     "check": ("Provincial Court of BC: Bringing a support person "
               "to family court (part of the picture only)"),
     "person": "duty"},
    {"id": "case-named", "when": "room", "stop": "hearing",
     "title": "They name a case never heard of",
     "know": ("No BC or Canadian official source found for this "
              "yet (searched 2026-12-25). The case itself can be "
              "read free on CanLII, and Courthouse Libraries BC "
              "can help find a decision. Write the case name down "
              "exactly as it is said."),
     "ready": ["Bring a notebook for writing case names down exactly",
               "Write down who named the case, and when in the hearing"],
     "source": None,
     "check": "No source found yet (searched 2026-12-25)",
     "person": "duty"},
    {"id": "link-drops", "when": "room", "stop": "hearing",
     "title": "The phone or video link drops",
     "know": ("The court's remote attendance notice (NP 21) "
              "covers taking part by phone or video. Family Law "
              "in BC's page on Provincial Court remote proceedings "
              "says: if a person is not clear what to do, call "
              "the registry; and a person who misses a conference "
              "or pre-trial application for a technical reason "
              "still has to obey orders made in their absence."),
     "ready": ["Write the registry phone number on the print page",
               "Keep the phone charged and a charger at hand",
               "Write down the names and times if the link drops"],
     "source": "remote",
     "check": ("Provincial Court Notice NP 21, Remote Attendance "
               "in the Provincial Court; Family Law in BC: "
               "Provincial Court remote proceedings"),
     "person": "counter"},
    {"id": "closing", "when": "room", "stop": "hearing",
     "title": "Your closing",
     "know": ("The closing uses only what the judge heard: the "
              "order being asked for, and why, from the evidence "
              "given."),
     "ready": ["Keep the notes page during the hearing for the closing",
               "Write the closing skeleton today: the order, then the strongest heard points"],
     "source": "memo",
     "check": ("Memorandum on trial procedure, civil and family, "
               "pages 8 and 9"),
     "person": None},
    # ---------------------------------------------------------- after
    {"id": "decides-another-day", "when": "after", "stop": "order",
     "title": "The judge decides another day",
     "know": ("The judge may decide another day instead of at the "
              "end of the hearing. The court's family trial page "
              "describes how a trial ends and how the decision "
              "comes."),
     "ready": ["Bring an envelope or folder for anything handed out at the end",
               "Write down how the decision will come: in the room, in writing, or at the registry"],
     "source": "trial",
     "check": "Provincial Court of BC: Family trial",
     "person": None},
    {"id": "unsure-what-ordered", "when": "after", "stop": "order",
     "title": "Not sure what was ordered",
     "know": ("Rule 167: an order takes effect at the time it is "
              "made unless ordered otherwise. Rule 168: if a party "
              "is not represented, a clerk prepares the order, and "
              "the registry provides a filed copy to each party "
              "who gave an address for service."),
     "ready": ["Read the filed copy against the notes page as soon as it comes",
               "Write down the day the order was made"],
     "source": "pcfr",
     "check": ("Provincial Court Family Rules, Rules 167 and 168 "
               "(BC Laws)"),
     "person": None},
    {"id": "written-order-differs", "when": "after", "stop": "order",
     "title": "The written order says something different",
     "know": ("Rule 170: any judge may correct, at any time, a "
              "clerical mistake or omission in an order."),
     "ready": ["Compare the written order with the notes page, line by line",
               "Write each difference down with the page and line"],
     "source": "pcfr",
     "check": "Provincial Court Family Rules, Rule 170 (BC Laws)",
     "person": None},
    {"id": "order-without-you", "when": "after", "stop": "order",
     "title": "An order made without you there",
     "know": ("Rule 159: a judge may change, suspend or cancel an "
              "order made in the absence of a party, if the judge "
              "determines that the conditions in the rule are met. "
              "The rule itself sets the conditions."),
     "ready": ["Write down why the hearing was missed, with dates",
               "Gather anything that shows the notice did not arrive"],
     "source": "pcfr",
     "check": "Provincial Court Family Rules, Rule 159 (BC Laws)",
     "person": None},
    {"id": "they-dont-follow", "when": "after", "stop": "after",
     "title": "They do not follow the order",
     "know": ("The court has its own page on enforcing family "
              "orders. Support payments have an agency: the BC "
              "Family Maintenance Agency can enforce support "
              "orders."),
     "ready": ["Keep a dated list of each time the order was not followed",
               "Keep copies of messages about it"],
     "source": "enforce",
     "check": ("Provincial Court of BC: Enforcing family orders; "
               "Provincial Court Family Rules, Rule 135; BC Family "
               "Maintenance Agency"),
     "person": None},
    {"id": "things-changed", "when": "after", "stop": "after",
     "title": "Things have changed since",
     "know": ("Some orders can be changed when circumstances "
              "change. The Family Law Act covers changing orders "
              "at sections 47, 152 and 215."),
     "ready": ["Keep a dated list of what has changed",
               "Keep papers that show the change"],
     "source": "fla",
     "check": "Family Law Act, sections 47, 152 and 215",
     "person": None},
    {"id": "judge-got-it-wrong", "when": "after", "stop": "after",
     "title": "The judge got it wrong",
     "know": ("Section 233: a party may appeal an order of the "
              "Provincial Court made under the Family Law Act to "
              "the Supreme Court, except an interim order. The "
              "time limit for starting an appeal is 40 days, "
              "beginning on the day after the order is made. A "
              "complaint about a judge's conduct is a different "
              "thing from an appeal."),
     "ready": ["Count the 40 days from the day after the order",
               "Write the mistakes of law being pointed to, separate from disagreement with the result"],
     "source": "fla",
     "check": "Family Law Act, section 233",
     "person": None},
]

_PREP_QUESTIONS = [
    "What order are you asking for?",
    "When did that happen?",
    "How do you know that?",
    "Is that in your papers?",
    "What did you do next?",
    "Why should I believe you about this?",
    "What do you say to their version?",
    "Have you ever said the opposite?",
    "What would change your mind?",
    "What is the most important thing here?",
    "What have you left out?",
]

_PREP_WORDS = [
    "relevant", "material", "prejudicial", "credibility",
    "reliability", "inference", "speculation", "admission",
    "concession", "burden", "onus", "standard of proof",
    "jurisdiction", "limitation", "waiver", "estoppel",
    "without prejudice", "final and interlocutory", "costs",
    "stay", "leave", "remedy", "mitigation", "precedent",
    "distinguish", "finding", "order",
]

_PREP_ROOM_RULES = [
    "When the judge enters or leaves, the clerk says 'All rise'. Everyone stands, unless they have mobility issues.",
    "Stand when speaking, and when the judge speaks to you. If standing is difficult, tell the judge and ask to sit.",
    "Call a Provincial Court judge 'Your Honour' in court.",
    "Stand to let the judge know speaking is wanted, and wait until the judge acknowledges. Sit when the other side is speaking.",
    "Wait for a turn and do not interrupt. Two people speaking at once cannot be heard or recorded.",
    "Never give a document or an exhibit directly to a witness or the judge. Pass it to the court clerk.",
    "Bring the original and at least three copies of documents: for the judge, the other side, and you.",
    "Questions for a lawyer or the other party go through the judge: 'Your Honour, could ... tell me ...?'",
    "Everything said in court is recorded.",
    "Judges can give basic information about court procedures. Judges cannot give legal advice.",
]

_PREP_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS prep_card_state (
    case_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    own_words TEXT NOT NULL DEFAULT '',
    ticks_json TEXT NOT NULL DEFAULT '[]',
    picked INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (case_id, card_id)
)
"""

_PREP_NOTE_SCHEMA = """
CREATE TABLE IF NOT EXISTS prep_after_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    words TEXT NOT NULL DEFAULT '',
    said_by TEXT NOT NULL DEFAULT '',
    decided TEXT NOT NULL DEFAULT '',
    from_memory INTEGER NOT NULL DEFAULT 0,
    from_when TEXT NOT NULL DEFAULT '',
    dates_json TEXT NOT NULL DEFAULT '[]',
    created_on TEXT NOT NULL
)
"""


def _prep_conn(db_path):
    conn = core.open_uclrcde_db(db_path)
    conn.executescript(_PREP_STATE_SCHEMA)
    conn.executescript(_PREP_NOTE_SCHEMA)
    return conn


def _prep_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("The %s must be written out." % field)
    return value.strip()


def _prep_date(value, field):
    text = _prep_text(value, field)
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        raise ValueError("The %s must be a real date, written "
                         "YYYY-MM-DD." % field)
    return text


def _prep_card(card_id):
    for card in _PREP_CARDS:
        if card["id"] == card_id:
            return card
    raise ValueError("Unknown preparation card: %r" % (card_id,))


def _prep_stop_number(stop):
    return _PREP_STOP_ORDER.index(stop) + 1


def _prep_sorted(cards):
    return sorted(cards, key=lambda card: (
        _PREP_WHEN_ORDER.index(card["when"]),
        _prep_stop_number(card["stop"])))


def _prep_card_view(card, state=None):
    source = None
    if card["source"] is not None:
        source = dict(_PREP_SOURCES[card["source"]])
    person = None
    if card["person"] is not None:
        person = dict(_PREP_PEOPLE[card["person"]])
    view = {
        "card_id": card["id"], "when": card["when"],
        "stop": card["stop"], "stop_number": _prep_stop_number(card["stop"]),
        "title": card["title"], "know": card["know"],
        "ready": list(card["ready"]),
        "banner": _PREP_BANNER, "status": "NOT CHECKED",
        "source": source, "no_source": source is None,
        "check": card["check"], "person": person,
        "own_words": "", "ticks": [False] * len(card["ready"]),
        "picked": False,
    }
    if state is not None:
        view["own_words"] = state["own_words"]
        ticks = _prove_json.loads(state["ticks_json"])
        view["ticks"] = [bool(ticks[i]) if i < len(ticks) else False
                         for i in range(len(card["ready"]))]
        view["picked"] = bool(state["picked"])
    return view


def _prep_state(conn, case_id, card_id):
    row = conn.execute(
        "SELECT own_words, ticks_json, picked FROM prep_card_state"
        " WHERE case_id = ? AND card_id = ?", (case_id, card_id)).fetchone()
    if row is None:
        return {"own_words": "", "ticks_json": "[]", "picked": 0}
    return {"own_words": row[0], "ticks_json": row[1], "picked": row[2]}


def _prep_save_state(conn, case_id, card_id, own_words, ticks, picked):
    conn.execute(
        "INSERT INTO prep_card_state (case_id, card_id, own_words,"
        " ticks_json, picked) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(case_id, card_id) DO UPDATE SET"
        " own_words = excluded.own_words,"
        " ticks_json = excluded.ticks_json, picked = excluded.picked",
        (case_id, card_id, own_words,
         _prove_json.dumps([bool(tick) for tick in ticks]),
         1 if picked else 0))


def prep_info():
    return {
        "status": "OK", "cards": len(_PREP_CARDS),
        "sources": {key: dict(value)
                    for key, value in _PREP_SOURCES.items()},
        "people": {key: dict(value)
                   for key, value in _PREP_PEOPLE.items()},
        "questions": list(_PREP_QUESTIONS),
        "words": list(_PREP_WORDS),
        "guide_topic": _PREP_GUIDE_TOPIC,
        "banner": _PREP_BANNER,
        "no_source_cards": [card["id"] for card in _PREP_CARDS
                            if card["source"] is None],
        "note": ("Every card stays NOT CHECKED until a lawyer "
                 "signs it. The signing machinery is the practice "
                 "guide machinery in uclrcde_law_math."),
        "never_line": package_info()["never_line"],
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


def prep_cards(db_path, case_id=None, only_fits=False):
    states = {}
    if case_id is not None:
        case_id = _prep_text(case_id, "case id")
        conn = _prep_conn(db_path)
        try:
            conn.execute(_PREP_STATE_SCHEMA)
            conn.commit()
            rows = conn.execute(
                "SELECT card_id, own_words, ticks_json, picked"
                " FROM prep_card_state WHERE case_id = ?",
                (case_id,)).fetchall()
            states = {row[0]: {"own_words": row[1],
                               "ticks_json": row[2],
                               "picked": row[3]} for row in rows}
        finally:
            conn.close()
    views = [_prep_card_view(card, states.get(card["id"]))
             for card in _prep_sorted(_PREP_CARDS)]
    if only_fits:
        if case_id is None:
            raise ValueError("Picking cards that fit a case needs a case.")
        views = [view for view in views if view["picked"]]
    return {"status": "OK", "case_id": case_id,
            "only_fits": bool(only_fits), "cards": views,
            "banner": _PREP_BANNER,
            "never_line": package_info()["never_line"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def _prep_mutate(db_path, case_id, card_id, change):
    case_id = _prep_text(case_id, "case id")
    card = _prep_card(card_id)
    conn = _prep_conn(db_path)
    try:
        conn.execute(_PREP_STATE_SCHEMA)
        state = _prep_state(conn, case_id, card_id)
        ticks = _prove_json.loads(state["ticks_json"])
        ticks = [bool(ticks[i]) if i < len(ticks) else False
                 for i in range(len(card["ready"]))]
        own_words, ticks, picked = change(state["own_words"], ticks,
                                          bool(state["picked"]))
        _prep_save_state(conn, case_id, card_id, own_words, ticks, picked)
        conn.commit()
        return _prep_card_view(card, {"own_words": own_words,
                                      "ticks_json":
                                          _prove_json.dumps(ticks),
                                      "picked": 1 if picked else 0})
    finally:
        conn.close()


def prep_set_own_words(db_path, case_id, card_id, text):
    text = _prep_text(text, "your own words")
    if len(text) > 600:
        raise ValueError("Your own words are one or two sentences; "
                         "this is longer than 600 characters.")

    def change(own_words, ticks, picked):
        return text, ticks, picked

    return {"status": "OK",
            "card": _prep_mutate(db_path, case_id, card_id, change),
            "notice": core.LEGAL_INFORMATION_NOTICE}


def prep_set_tick(db_path, case_id, card_id, tick_index, done):
    if type(tick_index) is not int:
        raise ValueError("The tick number must be a whole number.")
    card = _prep_card(card_id)
    if not 0 <= tick_index < len(card["ready"]):
        raise ValueError("This card has no tick number %d." % tick_index)
    if type(done) is not bool:
        raise ValueError("A tick is either done or not done.")

    def change(own_words, ticks, picked):
        ticks[tick_index] = done
        return own_words, ticks, picked

    return {"status": "OK",
            "card": _prep_mutate(db_path, case_id, card_id, change),
            "notice": core.LEGAL_INFORMATION_NOTICE}


def prep_set_picked(db_path, case_id, card_id, picked):
    if type(picked) is not bool:
        raise ValueError("A card either fits this case or it does not.")

    def change(own_words, ticks, was_picked):
        return own_words, ticks, picked

    return {"status": "OK",
            "card": _prep_mutate(db_path, case_id, card_id, change),
            "notice": core.LEGAL_INFORMATION_NOTICE}


def _prep_fact_corpus(db_path, case_id):
    conn = _prove_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT facts_json FROM prove_sheets WHERE case_id = ?",
            (case_id,)).fetchall()
    finally:
        conn.close()
    facts = []
    for (facts_json,) in rows:
        facts.extend(_prove_json.loads(facts_json))
    return facts


def prep_practice(db_path, case_id, question, answer):
    """Check a practise answer against the confirmed facts.

    The answer is compared and returned; it is never stored, and
    nothing here gives a mark or writes the answer for the person.
    """
    case_id = _prep_text(case_id, "case id")
    question = _prep_text(question, "practice question")
    if question not in _PREP_QUESTIONS:
        raise ValueError("That is not one of the practice questions.")
    answer = _prep_text(answer, "answer")
    facts = _prep_fact_corpus(db_path, case_id)
    folded = "\n".join(facts).casefold()
    in_facts = []
    not_in_facts = []
    found = []
    for regex in _PKG_DATE_RES:
        for match in regex.findall(answer):
            found.append(("date", match))
    for match in _PKG_AMOUNT_RE.findall(answer):
        found.append(("amount", match))
    for match in _PKG_QUOTE_RE.findall(answer):
        found.append(("quote", match))
    seen = set()
    for kind, text in found:
        if text in seen:
            continue
        seen.add(text)
        if text.casefold() in folded:
            in_facts.append({"kind": kind, "text": text})
        else:
            not_in_facts.append({"kind": kind, "text": text})
    return {
        "status": "OK", "case_id": case_id, "question": question,
        "in_facts": in_facts, "not_in_facts": not_in_facts,
        "facts_checked": len(facts),
        "note": ("Compared with the confirmed facts on this case's "
                 "prove sheets. The answer is not kept, and no "
                 "mark is given. Writing the answer stays with "
                 "the person."),
        "never_line": package_info()["never_line"],
        "notice": core.LEGAL_INFORMATION_NOTICE,
    }


_PREP_PAGE_LINES = 46
_PREP_LINE_WIDTH = 88


def _prep_wrap(lines, text, indent=""):
    import textwrap as _tw
    wrapped = _tw.wrap(text, width=_PREP_LINE_WIDTH - len(indent)) or [""]
    for line in wrapped:
        lines.append(indent + line)


def _prep_page(lines, heading):
    if len(lines) > _PREP_PAGE_LINES:
        raise ValueError(
            "%s does not fit on one page (%d lines over the "
            "%d-line page). Shorten the words and try again."
            % (heading, len(lines) - _PREP_PAGE_LINES,
               _PREP_PAGE_LINES))
    for line in lines:
        if len(line) > _PREP_LINE_WIDTH:
            raise ValueError("%s has a line longer than the page "
                             "width." % heading)
    return "\n".join(lines)


def prep_print(db_path, case_id, order_wanted, points,
               paper_locations, other_side_best, card_ids=None):
    case_id = _prep_text(case_id, "case id")
    order_wanted = _prep_text(order_wanted, "the order you want")
    other_side_best = _prep_text(other_side_best,
                                  "the best point on the other side")
    if not isinstance(points, (list, tuple)):
        raise ValueError("The points must be a list.")
    points = [_prep_text(point, "point") for point in points]
    if not 3 <= len(points) <= 5:
        raise ValueError("Page 1 carries three to five points.")
    if not isinstance(paper_locations, (list, tuple)):
        raise ValueError("Where each paper is must be a list.")
    paper_locations = [_prep_text(place, "paper location")
                       for place in paper_locations]
    cards = prep_cards(db_path, case_id)["cards"]
    by_id = {card["card_id"]: card for card in cards}
    if card_ids is None:
        chosen = [card for card in cards
                  if card["picked"] and card["own_words"]]
    else:
        chosen = []
        for card_id in card_ids:
            card_id = _prep_text(card_id, "card id")
            if card_id not in by_id:
                raise ValueError("Unknown preparation card: %r"
                                 % (card_id,))
            chosen.append(by_id[card_id])
    page1 = ["For the hearing -- page 1 of 2", ""]
    _prep_wrap(page1, "The order I am asking for:")
    _prep_wrap(page1, order_wanted, indent="  ")
    page1.append("")
    _prep_wrap(page1, "My points:")
    for number, point in enumerate(points, 1):
        _prep_wrap(page1, "%d. %s" % (number, point), indent="  ")
    page1.append("")
    _prep_wrap(page1, "Where each paper is:")
    if paper_locations:
        for place in paper_locations:
            _prep_wrap(page1, "- " + place, indent="  ")
    else:
        _prep_wrap(page1, "(nothing written yet)", indent="  ")
    page1.append("")
    _prep_wrap(page1, "My own words, for the cards I picked:")
    if chosen:
        for card in chosen:
            _prep_wrap(page1, card["title"] + ":", indent="  ")
            _prep_wrap(page1, card["own_words"] or "(not written yet)",
                       indent="    ")
    else:
        _prep_wrap(page1, "(no cards picked yet)", indent="  ")
    page1.append("")
    _prep_wrap(page1, "The best point on the other side:")
    _prep_wrap(page1, other_side_best, indent="  ")
    page1.append("")
    _prep_wrap(page1, "Every card on the preparation screen says: "
               + _PREP_BANNER + " Every card stays NOT CHECKED "
               "until a lawyer signs it.")
    page2 = ["The court's own rules for the room -- page 2 of 2", ""]
    for rule in _PREP_ROOM_RULES:
        _prep_wrap(page2, "- " + rule)
    page2.append("")
    _prep_wrap(page2, "From the court's own page: Courtroom "
               "procedures, conduct and customs (Provincial Court "
               "of British Columbia), read 2026-12-25. Status: "
               "NOT CHECKED.")
    return {"status": "OK", "case_id": case_id,
            "pages": [_prep_page(page1, "Page 1"),
                      _prep_page(page2, "Page 2")],
            "page_lines": _PREP_PAGE_LINES,
            "line_width": _PREP_LINE_WIDTH,
            "never_line": package_info()["never_line"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def _prep_today(today):
    if today is None:
        return datetime.date.today().isoformat()
    return _prep_date(today, "date")


def prep_record_note(db_path, case_id, words, said_by, decided,
                     from_memory, today=None):
    case_id = _prep_text(case_id, "case id")
    words = _prep_text(words, "what was said")
    said_by = _prep_text(said_by, "who said it")
    decided = _prep_text(decided, "what was decided")
    if type(from_memory) is not bool:
        raise ValueError("Say whether the words are exact or from memory.")
    created_on = _prep_today(today)
    conn = _prep_conn(db_path)
    try:
        conn.execute(_PREP_NOTE_SCHEMA)
        cursor = conn.execute(
            "INSERT INTO prep_after_notes (case_id, kind, words,"
            " said_by, decided, from_memory, created_on)"
            " VALUES (?, 'note', ?, ?, ?, ?, ?)",
            (case_id, words, said_by, decided,
             1 if from_memory else 0, created_on))
        note_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()
    return {"status": "OK", "note_id": note_id, "case_id": case_id,
            "notice": core.LEGAL_INFORMATION_NOTICE}


def prep_record_order(db_path, case_id, what_it_says, from_when,
                      dates, today=None):
    case_id = _prep_text(case_id, "case id")
    what_it_says = _prep_text(what_it_says, "what the order says")
    from_when = _prep_text(from_when, "from when the order runs")
    if not isinstance(dates, (list, tuple)):
        raise ValueError("The order's dates must be a list.")
    checked_dates = []
    for entry in dates:
        if not isinstance(entry, dict):
            raise ValueError("Each date needs the date and where it comes from.")
        day = _prep_date(_prep_text(entry.get("date"), "date"),
                          "date")
        comes_from = _prep_text(entry.get("comes_from"),
                                 "where the date comes from")
        checked_dates.append({"date": day, "comes_from": comes_from})
    created_on = _prep_today(today)
    conn = _prep_conn(db_path)
    try:
        conn.execute(_PREP_NOTE_SCHEMA)
        cursor = conn.execute(
            "INSERT INTO prep_after_notes (case_id, kind, words,"
            " from_when, dates_json, created_on)"
            " VALUES (?, 'order', ?, ?, ?, ?)",
            (case_id, what_it_says, from_when,
             _prove_json.dumps(checked_dates), created_on))
        note_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()
    return {"status": "OK", "note_id": note_id, "case_id": case_id,
            "notice": core.LEGAL_INFORMATION_NOTICE}


def prep_after_view(db_path, case_id):
    case_id = _prep_text(case_id, "case id")
    conn = _prep_conn(db_path)
    try:
        conn.execute(_PREP_NOTE_SCHEMA)
        conn.commit()
        rows = conn.execute(
            "SELECT note_id, kind, words, said_by, decided,"
            " from_memory, from_when, dates_json, created_on"
            " FROM prep_after_notes WHERE case_id = ?"
            " ORDER BY note_id", (case_id,)).fetchall()
    finally:
        conn.close()
    notes = []
    orders = []
    for row in rows:
        entry = {"note_id": row[0], "kind": row[1],
                 "created_on": row[8]}
        if row[1] == "note":
            entry.update({
                "words": row[2],
                "words_kind": ("from memory" if row[5]
                               else "exact words"),
                "said_by": row[3], "decided": row[4]})
            notes.append(entry)
        else:
            entry.update({
                "what_it_says": row[2], "from_when": row[6],
                "dates": _prove_json.loads(row[7])})
            orders.append(entry)
    return {"status": "OK", "case_id": case_id, "notes": notes,
            "orders": orders,
            "never_line": package_info()["never_line"],
            "notice": core.LEGAL_INFORMATION_NOTICE}


def prep_guides(db_path):
    import uclrcde_law_math as _law_math
    return _law_math.practice_guides_for(db_path, _PREP_GUIDE_TOPIC)


def prep_import_guide(db_path, guide):
    import uclrcde_law_math as _law_math
    if not isinstance(guide, dict):
        raise ValueError("The guide must be an object.")
    guide = dict(guide)
    guide["topic"] = _PREP_GUIDE_TOPIC
    return _law_math.import_practice_guide(db_path, guide)


def prep_sign_guide(db_path, guide_id, signed_by, signed_on):
    import uclrcde_law_math as _law_math
    return _law_math.sign_practice_guide(db_path, guide_id,
                                         signed_by, signed_on)


# ---------------------------------------------------------------- B32 job 1: the restart file on a new case
# Existing bytes above are unchanged. A case with no timeline yet has no
# timeline tables, and the restart file failed on it with "no such table".

_B32_PREV_BUILD_RESTART_FILE = build_restart_file


def build_restart_file(db_path, case_id: str, *, today: str | None = None) -> dict:
    """B32 layer: make sure the timeline tables exist, then build the file as before."""
    import uclrcde_case_spine as spine

    conn = core.open_uclrcde_db(db_path)
    try:
        spine._ensure_spine_tables(conn)
    finally:
        conn.close()
    return _B32_PREV_BUILD_RESTART_FILE(db_path, case_id, today=today)


# ---------------------------------------------------------------- B32 job 3: the law is inside (apccs #626)
# Existing bytes above are unchanged. This layer adds: more ways of
# saying it (EXTRA_PLAIN_WORD_ENTRIES, appended — the 40 entries
# above are not touched), a word-list loader that opens the database
# once instead of once per term and passage, and ask_question: the
# ask box over the shipped law (uclrcde_law), which opens the
# database a handful of times per question instead of over a
# thousand, refuses to show an unrelated rule when the match is
# weak, and carries the law's last-compared date on every answer —
# with the staleness warning first when the law has gone more than
# 60 days without a check.

EXTRA_PLAIN_WORD_ENTRIES = [
    {"pattern": r"\bcan'?t make (my|the|that) (court )?date\b|\bcan'?t (come|get there) (to|for) court\b|\bchange (my|the) court date\b",
     "words": 'adjourning trial date adjourn failure of party to attend court appearance orders made in absence',
     "everyday": "can't make my court date", "targets": ['pcfr-114', 'pcfr-148', 'pcfr-149']},
    {"pattern": r"\bignor\w* (our|the|my) (court )?order\b|\bbringing the (kids|children) back late\b|\bkids? (back|home) late\b",
     "words": 'enforcing orders enforcement non-compliance failure to comply with order denial of parenting time',
     "everyday": 'ignoring the order', "targets": ['fla-061', 'fla-188', 'fla-228', 'fla-230', 'fla-231', 'pcfr-135']},
    {"pattern": r"\bmov(e|ing) to (alberta|ontario|manitoba|saskatchewan|another province|the yukon|a new province)\b",
     "words": 'relocation notice of relocation change residence of child object to relocation best interests',
     "everyday": 'move to another province', "targets": ['fla-046', 'fla-065', 'fla-066', 'fla-067', 'fla-068', 'fla-069', 'pcfr-080']},
    {"pattern": r"\b(copy of|get a copy of|everything in) (my|the|all of my) (court )?file\b|\bsearch (a|the|my) (registry|court) file\b",
     "words": 'who can search court files search a registry file court records copies',
     "everyday": 'copy of my court file', "targets": ['pcfr-174']},
    {"pattern": r"\b(tell|told) the judge what\b|\bwhat (she|he|they)(s| has) seen\b|\bcome (to court )?(and|to) tell\b",
     "words": 'attendance of witnesses subpoena witness evidence does not comply',
     "everyday": 'tell the judge what she saw', "targets": ['pcfr-118', 'pcfr-119']},
    {"pattern": r"\bstart (a|my|the) (family )?case\b|\bwhere do i (even )?begin\b|\bwhat papers do i (fill|file)\b|\bhow do i start\b",
     "words": 'registry which registry to use nearest child resides starting an application about a family law matter',
     "everyday": 'start a case', "targets": ['pcfr-007']},
    {"pattern": r"\bpay me too\b|\bspousal support\b|\bwe were together( for)? \d+ years\b|\bsupport for (me|myself) too\b",
     "words": 'spouses marriage-like relationship lived with another person continuous period spousal support',
     "everyday": 'pay me too', "targets": ['fla-003']},
    {"pattern": r"\btook the (kids|children|child)\b|\bwon'?t bring them back\b|\bnot bring(ing)? (them|the kids|the children) back\b|\bkeep(ing)? the (kids|children) and won'?t\b",
     "words": 'denial of parenting time or contact wrongful denial order without notice urgent protection order',
     "everyday": 'took the kids', "targets": ['fla-061', 'fla-062', 'pcfr-067', 'fla-186']},
    {"pattern": r"\brefus\w* to go to (his|her|their)\b|\bwon'?t go to (his|her|their) (dad|mom|father|mother|place)\b",
     "words": "child's views child's evidence how child's evidence is received views of the child",
     "everyday": "won't go to his dad's", "targets": ['fla-202', 'fla-211', 'pcfr-161']},
]


def all_plain_word_entries() -> list[dict]:
    """The shipped 40 entries plus this layer's extra ways of
    saying it, in that order."""
    return PLAIN_WORD_ENTRIES + EXTRA_PLAIN_WORD_ENTRIES


def match_all_entries(question: str) -> list[dict]:
    """The entries of the combined list whose pattern matches the
    question, in list order, each with its position as 'index'."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be non-empty text")
    plain = _normalize_words(question)
    found = []
    for index, entry in enumerate(all_plain_word_entries()):
        if re.search(_normalize_words(entry["pattern"]), plain, re.IGNORECASE):
            found.append({**entry, "index": index})
    return found


def load_word_list_bulk(db_path, case_id: str) -> dict:
    """Load the combined word list into the passage term catalog
    for one case's passages, as uncertified terms — the same rows
    load_plain_word_list writes, but with the database opened
    once instead of once per term and passage. Loading twice
    loads nothing the second time."""
    conn = passages._ensure(db_path)
    try:
        rows = conn.execute(
            "SELECT passage_id, doc_id, section FROM psg_passages WHERE case_id = ?",
            (case_id,)).fetchall()
        by_ref: dict[str, list[int]] = {}
        for passage_id, doc_id, section in rows:
            ref = _passage_ref(doc_id, section)
            if ref:
                by_ref.setdefault(ref, []).append(passage_id)
        existing = set(conn.execute(
            "SELECT term, synonym, passage_id FROM psg_terms").fetchall())
        loaded = already = 0
        skipped = []
        inserts = []
        for entry in all_plain_word_entries():
            targets = [ref for ref in entry["targets"] if ref in by_ref]
            if not targets:
                skipped.append(entry["everyday"])
                continue
            words = set()
            for phrase in (entry["words"], entry["everyday"]):
                words.update(passages._words(str(phrase)))
            for ref in targets:
                for passage_id in by_ref[ref]:
                    for word in words:
                        key = (entry["words"], word, passage_id)
                        if key in existing:
                            already += 1
                            continue
                        existing.add(key)
                        inserts.append((entry["words"], word, passage_id))
                        loaded += 1
        with conn:
            conn.executemany(
                "INSERT INTO psg_terms (term, synonym, passage_id, certified, certified_by)"
                " VALUES (?, ?, ?, 0, NULL)", inserts)
        return {"status": "LOADED", "terms_added": loaded,
                "already_loaded": already,
                "entries_without_passages": skipped, "certified": False,
                "shown_as": "not checked"}
    finally:
        conn.close()


def _certified_map(db_path) -> dict:
    """One query: each catalog term with whether a person has
    certified any of its rows."""
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            rows = conn.execute(
                "SELECT term, MAX(certified) FROM psg_terms GROUP BY term").fetchall()
        except sqlite3.Error:
            return {}
        return {term: bool(certified) for term, certified in rows}
    finally:
        conn.close()


def ask_question(db_path, case_id: str, question: str, *,
                 today: str | None = None) -> dict:
    """One question in everyday words, answered from the shipped
    law (uclrcde_law) plus the case's own locked passages.

    Same shape as ask_in_your_own_words, with three differences
    from apccs #626: the database is opened a handful of times, not
    once per term and passage; a match no entry points at is shown
    only when the rule's own words genuinely meet the question's —
    a weak match is answered "nothing fits", never with an
    unrelated rule; and every result carries 'law' (when the law
    was last compared with BC Laws), with 'law_warning' first when
    that check is more than 60 days old."""
    import uclrcde_law as law

    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be non-empty text")
    on = today or datetime.date.today().isoformat()
    status = law.law_status(on)
    person = _library_entry(_NO_MATCH_PERSON_ID)

    def with_law(result: dict) -> dict:
        if status["stale"]:
            warned = {"law_warning": status["warning"]}
            warned.update(result)
            warned["law"] = status
            return warned
        result["law"] = status
        return result

    for pattern in _OUTCOME_PATTERNS:
        if re.search(pattern, question, re.IGNORECASE):
            _record_unanswered(db_path, case_id, question, "refused_outcome", on)
            message = ("I can't say what a judge will decide, and I can't tell you "
                       "what to choose. No app can. What I can do is show you the "
                       "rules that are stored on this phone, in the law's own words, "
                       "and point you to a person who can help.")
            if status["stale"]:
                message = status["warning"] + "\n\n" + message
            return with_law({
                "status": "REFUSED", "message": message,
                "map": _map_offer(db_path, case_id), "person": person,
                "recorded": True})
    law.ensure_law(db_path)
    entries = match_all_entries(question)
    # The word list for the library's passages, loaded once (the
    # terms are already there after the case starts; this is the
    # cheap no-op check that keeps a bare database honest).
    conn = core.open_uclrcde_db(db_path)
    try:
        try:
            term_rows = conn.execute(
                "SELECT COUNT(*) FROM psg_terms t JOIN psg_passages p"
                " ON p.passage_id = t.passage_id WHERE p.case_id = ?",
                (law.LAW_CASE_ID,)).fetchone()[0]
        except sqlite3.Error:
            term_rows = 0
    finally:
        conn.close()
    if not term_rows:
        load_word_list_bulk(db_path, law.LAW_CASE_ID)
    query = " ".join(entry["words"] for entry in entries) if entries else question
    found = []
    seen_ids = set()
    for scope in (law.LAW_CASE_ID, case_id):
        outcome = passages.search_passages(db_path, scope, query, limit=25)
        for hit in outcome["results"]:
            if hit["passage_id"] not in seen_ids:
                seen_ids.add(hit["passage_id"])
                found.append(hit)
    conn = core.open_uclrcde_db(db_path)
    try:
        case_of = {pid: cid for pid, cid in conn.execute(
            "SELECT passage_id, case_id FROM psg_passages").fetchall()}
    finally:
        conn.close()
    hits = []
    for hit in found:
        if case_of.get(hit["passage_id"]) not in (law.LAW_CASE_ID, case_id):
            continue
        ref = _passage_ref(hit["doc_id"], hit["section"])
        if ref:
            hits.append({**hit, "ref": ref})
    backing: dict[str, int] = {}
    for entry in entries:
        for ref in entry["targets"]:
            backing[ref] = backing.get(ref, 0) + 1
    if hits:
        # A weak match is not an answer: a rule no entry points at
        # is shown only when its own words share at least three of
        # the question's content words. (Two is not enough on the
        # full law: "how much child support should he be paying"
        # shares exactly two stems with three sections that do not
        # answer it, and the honest reply there is "nothing fits".
        # The shipped list's entries pointing at a rule are the
        # person's own directions and are trusted as before.)
        content = _stem_words(question) - _STOPWORDS
        hits = [hit for hit in hits
                if hit["ref"] in backing
                or len(content & _stem_words(hit["text"])) >= 3]
    hits.sort(key=lambda hit: (0, -backing[hit["ref"]]) if hit["ref"] in backing
              else (1, 0))
    seen: set[str] = set()
    top = []
    for hit in hits:
        if hit["ref"] in seen:
            continue
        seen.add(hit["ref"])
        top.append(hit)
        if len(top) == 3:
            break
    certified = _certified_map(db_path)
    matched = [{"everyday": entry["everyday"], "laws_words": entry["words"],
                "certified": certified.get(entry["words"], False),
                "shown_as": "certified" if certified.get(entry["words"], False)
                else "not checked"}
               for entry in entries]
    if not top:
        _record_unanswered(db_path, case_id, question, "no_match", on)
        message = ("Nothing in the rules stored on this phone fits that question. "
                   "I won't guess. The map shows the whole case, and a person can "
                   "help. Your question is kept on this phone, so you can send it "
                   "through the feedback link — with names taken out first — and "
                   "that is how the word list grows.")
        if status["stale"]:
            message = status["warning"] + "\n\n" + message
        return with_law({
            "status": "NO_MATCH", "message": message,
            "matched": matched, "answers": [],
            "map": _map_offer(db_path, case_id), "person": person,
            "recorded": True})
    answers = []
    for hit in top:
        family, _section = _ref_parts(hit["ref"])
        law_name, kind_word = _FAMILY_NAMES[family]
        number = hit["section"].split()[0].rstrip(".,") if hit["section"] else ""
        via = None
        for entry, shown in zip(entries, matched):
            if hit["ref"] in entry["targets"]:
                via = shown
                break
        answers.append({
            "ref": hit["ref"],
            "rule": f"{law_name}, {kind_word.lower()} {number}",
            "pinpoint": hit["pinpoint"],
            "text": hit["text"],
            "date": hit["in_force_from"] or "date not recorded",
            "in_force_to": hit["in_force_to"],
            "matched_via": via,
            "guide": _library_entry(_GUIDE_ID[family]),
            "person": _library_entry(_PERSON_ID[family]),
        })
    return with_law({"status": "OK", "question": question, "matched": matched,
                     "answers": answers, "notice": core.LEGAL_INFORMATION_NOTICE})
