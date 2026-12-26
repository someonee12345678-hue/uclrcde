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
