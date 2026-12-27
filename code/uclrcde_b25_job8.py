"""B25 job 8 (apccs #604), idea 1: passage search vs exact phrase.

The questions, the made-up papers and the two-arm runner live here, in
code/, so the suite test (test_uclrcde_b25_job8.py) can run standalone
from code/ alone — the source registry's clean-copy proof (SR-4) runs
every test in a copy that holds only code/ and ui/. The eval/ files
are thin wrappers over this module: eval/b25_job8_questions.py
re-exports the questions, eval/b25_job8_run.py is the command line
that writes eval/b25_job8_raw.json.

Made-up data only. No AI runs: token cost is 0 for both arms.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import uclrcde_core as core
import uclrcde_passages as psg
import uclrcde_position_bias as pb

MATTER = "MATTER-SYNTH-0001"

FILLER = ("The office keeps a copy of this booklet for anyone who asks. "
          "The rules are read aloud at the spring meeting. "
          "Visitors sign the book at the gate. Keep your papers in a dry place.")

LONG_DOCS = {
    "J8-DOC-1": [
        ("1", "Stall licences are renewed at the market office each spring."),
        ("2", FILLER),
        ("3", "A stall licence expires on the last day of April each year."),
        ("4", FILLER),
        ("5", "The fee for a weekend stall is eighteen dollars a day."),
        ("6", FILLER),
        ("7", "A stall holder may lend the stall to a family member only with written permission from the market office."),
        ("8", FILLER),
        ("9", "Stalls must be cleared and swept within one hour of the closing bell."),
        ("10", FILLER),
        ("11", "A lost licence card is replaced at the market office for three dollars."),
        ("12", FILLER),
    ],
    "J8-DOC-2": [
        ("1", "Library cards are issued at the front desk on the ground floor."),
        ("2", FILLER),
        ("3", "A borrowed book is due back three weeks after the day it is taken out."),
        ("4", FILLER),
        ("5", "The fine for a late DVD is one dollar for each day it is late."),
        ("6", FILLER),
        ("7", "Children under twelve may borrow up to four picture books at one time."),
        ("8", FILLER),
        ("9", "A reserved book is held at the front desk for five days."),
        ("10", FILLER),
        ("11", "Study rooms are booked in person at the front desk, up to a week ahead."),
        ("12", FILLER),
    ],
    "J8-DOC-3": [
        ("1", "Snow route signs are posted on the lamp posts along Aldergrove's main streets."),
        ("2", FILLER),
        ("3", "When the snow route is declared, cars must be off the street by ten in the evening."),
        ("4", FILLER),
        ("5", "A car left on a snow route overnight may be towed to the works yard on Pine Street."),
        ("6", FILLER),
        ("7", "Residents with no driveway may park free at the community hall lot during a snow route."),
        ("8", FILLER),
        ("9", "The snow route ends when the ploughs have passed twice and the office posts the all-clear."),
        ("10", FILLER),
        ("11", "A snow route ticket costs forty-five dollars if paid within fourteen days."),
        ("12", FILLER),
    ],
    "J8-DOC-4": [
        ("1", "Campground permits are sold at the island ferry dock office."),
        ("2", FILLER),
        ("3", "A tent site may be kept for at most ten nights in a row."),
        ("4", FILLER),
        ("5", "Fires are allowed only inside the stone fire rings at each site."),
        ("6", FILLER),
        ("7", "Quiet hours begin at ten in the evening and end at seven in the morning."),
        ("8", FILLER),
        ("9", "A camper who leaves early is refunded half the remaining nights if they tell the dock office two days ahead."),
        ("10", FILLER),
        ("11", "Dogs must be kept on a lead no longer than two metres anywhere in the campground."),
        ("12", FILLER),
    ],
}

# (qid, question in the person's words, phrase for today's exact-phrase
# search, expected doc, expected section)
QUESTIONS = [
    ("J8-Q01", "Where do I renew my stall licence?", "renew my stall licence", "J8-DOC-1", "1"),
    ("J8-Q02", "When does my stall licence expire?", "stall licence expire", "J8-DOC-1", "3"),
    ("J8-Q03", "How much is a weekend stall for one day?", "weekend stall one day", "J8-DOC-1", "5"),
    ("J8-Q04", "Can my brother run my stall for me?", "brother run my stall", "J8-DOC-1", "7"),
    ("J8-Q05", "How long do I have to clear my stall after closing?", "clear my stall after closing", "J8-DOC-1", "9"),
    ("J8-Q06", "What does a replacement licence card cost?", "replacement licence card cost", "J8-DOC-1", "11"),
    ("J8-Q07", "Where do I get a library card?", "get a library card", "J8-DOC-2", "1"),
    ("J8-Q08", "How long can I keep a borrowed book?", "keep a borrowed book", "J8-DOC-2", "3"),
    ("J8-Q09", "What is the fine for a late DVD?", "late DVD fine per day", "J8-DOC-2", "5"),
    ("J8-Q10", "How many picture books can my child borrow?", "picture books can my child borrow", "J8-DOC-2", "7"),
    ("J8-Q11", "How long will the library hold my reserved book?", "hold my reserved book", "J8-DOC-2", "9"),
    ("J8-Q12", "How far ahead can I book a study room?", "book a study room ahead", "J8-DOC-2", "11"),
    ("J8-Q13", "Where are the snow route signs?", "snow route signs posted", "J8-DOC-3", "1"),
    ("J8-Q14", "By what time must cars be off the street when the snow route is declared?", "cars off the street by", "J8-DOC-3", "3"),
    ("J8-Q15", "Where is a towed car taken?", "towed car taken to", "J8-DOC-3", "5"),
    ("J8-Q16", "Where can I park free if I have no driveway?", "park free no driveway", "J8-DOC-3", "7"),
    ("J8-Q17", "How do I know the snow route has ended?", "snow route has ended", "J8-DOC-3", "9"),
    ("J8-Q18", "How much is a snow route ticket paid early?", "snow route ticket paid early", "J8-DOC-3", "11"),
    ("J8-Q19", "Where do I buy a campground permit?", "buy a campground permit", "J8-DOC-4", "1"),
    ("J8-Q20", "How many nights in a row can I stay at a tent site?", "nights in a row tent site", "J8-DOC-4", "3"),
    ("J8-Q21", "Where can I light a fire at my site?", "light a fire at my site", "J8-DOC-4", "5"),
    ("J8-Q22", "When do quiet hours start?", "quiet hours start at", "J8-DOC-4", "7"),
    ("J8-Q23", "Can I get money back if I leave early?", "money back leave early", "J8-DOC-4", "9"),
    ("J8-Q24", "How long can my dog's lead be?", "dog lead how long", "J8-DOC-4", "11"),
]


def long_text(sections) -> str:
    """One long paper: a 'Rule N.' line per section, as in the B22 set."""
    return "".join(f"Rule {number}. {text}\n" for number, text in sections)


def run_eval(db_path) -> dict:
    """Build the made-up corpus and run both arms. Returns the record.

    Arm A "without the idea": today's exact-phrase search
    (`search_locked_documents`) with the short phrase; correct when the
    expected document is anywhere in the hits. Arm B "with the idea":
    passage search with the person's own words; correct when the top
    result is the right document AND section. The pair is compared
    with uclrcde_position_bias.compare_arms (paired McNemar).
    """
    core.init_uclrcde_db_and_register_matter(
        db_path, MATTER, "Jane Roe v. John Doe (made-up)", "BC",
        "Supreme Court", "APPLICANT")
    for doc_id, sections in LONG_DOCS.items():
        core.ingest_and_lock_legal_source_document(
            db_path, MATTER, doc_id, f"Made-up long paper {doc_id}",
            long_text(sections), "PUBLIC_LAW")
        psg.index_document(db_path, MATTER, doc_id)

    rows_a, rows_b, raw = [], [], []
    time_a = time_b = 0.0
    for qid, question, phrase, doc_id, section in QUESTIONS:
        start = time.perf_counter()
        hits_a = core.search_locked_documents(db_path, MATTER, phrase)
        time_a += time.perf_counter() - start
        correct_a = doc_id in hits_a

        start = time.perf_counter()
        found = psg.search_passages(db_path, MATTER, question, limit=3)
        time_b += time.perf_counter() - start
        top = found["results"][0] if found["results"] else {}
        correct_b = top.get("doc_id") == doc_id and top.get("section") == section

        rows_a.append({"iid": qid, "repeat": 0, "correct": correct_a})
        rows_b.append({"iid": qid, "repeat": 0, "correct": correct_b})
        raw.append({
            "iid": qid, "question": question, "phrase": phrase,
            "expected_doc": doc_id, "expected_section": section,
            "arm_a_hits": hits_a, "arm_a_correct": correct_a,
            "arm_b_top": {k: top.get(k) for k in
                          ("doc_id", "section", "pinpoint", "text")},
            "arm_b_correct": correct_b,
        })

    comparison = pb.compare_arms(
        {"reader": "exact-phrase (today)", "rows": rows_a},
        {"reader": "passage", "rows": rows_b},
        "accuracy")
    return {
        "idea": 1, "data": "MADE-UP", "ai_used": False,
        "n_questions": len(QUESTIONS),
        "arm_a": {"name": "exact-phrase (today)", "correct": sum(r["correct"] for r in rows_a),
                  "tokens": 0, "seconds": round(time_a, 3)},
        "arm_b": {"name": "passage", "correct": sum(r["correct"] for r in rows_b),
                  "tokens": 0, "seconds": round(time_b, 3)},
        "comparison": comparison,
        "raw": raw,
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="uclrcde_b25_job8_") as tmp:
        record = run_eval(Path(tmp) / "synthetic.db")
    out = Path(__file__).resolve().parents[1] / "eval" / "b25_job8_raw.json"
    if out.parent.is_dir():
        out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        print(f"Raw answers written to {out}")
    a, b = record["arm_a"], record["arm_b"]
    print(f"Idea 1: {record['n_questions']} new made-up questions")
    print(f"  without (exact phrase, right document): {a['correct']}/{record['n_questions']}"
          f"  ({a['seconds']}s, {a['tokens']} tokens)")
    print(f"  with    (passage, right passage):       {b['correct']}/{record['n_questions']}"
          f"  ({b['seconds']}s, {b['tokens']} tokens)")
    print(f"  compare_arms: {json.dumps(record['comparison'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
