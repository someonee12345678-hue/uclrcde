"""B25 job 8 (apccs #604), idea 1 runner: passage search vs exact phrase.

Runs both arms on the 24 new made-up questions in b25_job8_questions.py:

  arm A "without the idea" — today's search: `search_locked_documents`
      with the short phrase a person might type. Correct when the
      expected document is anywhere in the hits (today's search returns
      documents, not passages, so this is the best it can do).
  arm B "with the idea" — passage search: `search_passages` with the
      question in the person's own words. Correct when the top result
      is the right passage: the expected document AND section.

The pair is compared with the existing
`uclrcde_position_bias.compare_arms` (paired McNemar, accuracy).
No AI runs: token cost is 0 for both arms; wall-clock time is measured
and recorded. Made-up data only; the database is a temporary file.

Run from the repository root:

    python3 eval/b25_job8_run.py

Writes eval/b25_job8_raw.json (the raw answers) and prints the summary.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "code"))
sys.path.insert(0, str(HERE))

import uclrcde_core as core            # noqa: E402
import uclrcde_passages as psg         # noqa: E402
import uclrcde_position_bias as pb     # noqa: E402
import b25_job8_questions as qset      # noqa: E402

MATTER = "MATTER-SYNTH-0001"


def run_eval(db_path) -> dict:
    """Build the made-up corpus and run both arms. Returns the record."""
    core.init_uclrcde_db_and_register_matter(
        db_path, MATTER, "Jane Roe v. John Doe (made-up)", "BC",
        "Supreme Court", "APPLICANT")
    for doc_id, sections in qset.LONG_DOCS.items():
        core.ingest_and_lock_legal_source_document(
            db_path, MATTER, doc_id, f"Made-up long paper {doc_id}",
            qset.long_text(sections), "PUBLIC_LAW")
        psg.index_document(db_path, MATTER, doc_id)

    rows_a, rows_b, raw = [], [], []
    time_a = time_b = 0.0
    for qid, question, phrase, doc_id, section in qset.QUESTIONS:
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
        "n_questions": len(qset.QUESTIONS),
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
    out = HERE / "b25_job8_raw.json"
    out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    a, b = record["arm_a"], record["arm_b"]
    print(f"Idea 1: {record['n_questions']} new made-up questions")
    print(f"  without (exact phrase, right document): {a['correct']}/{record['n_questions']}"
          f"  ({a['seconds']}s, {a['tokens']} tokens)")
    print(f"  with    (passage, right passage):       {b['correct']}/{record['n_questions']}"
          f"  ({b['seconds']}s, {b['tokens']} tokens)")
    print(f"  compare_arms: {json.dumps(record['comparison'])}")
    print(f"Raw answers written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
