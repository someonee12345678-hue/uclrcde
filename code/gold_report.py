"""Run offline synthetic evaluations with python3 code/gold_report.py."""

import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import uclrcde_gold_set as gs


def score(run):
    """Inputs: gold run. Outputs: counts and meter. Errors: invalid run raises ValueError."""
    meter = gs.measure_software_share(run)
    rows = run["results"]
    misses = [r["item_id"] for r in rows if not (r["label_ok"] and r["source_ok"])]
    return {
        "items": len(rows),
        "labels": {label: sum(r["got_label"] == label for r in rows)
                   for label in ("VERIFIED", "NEEDS VALIDATION", "CAN'T ANSWER")},
        "both_correct": len(rows) - len(misses),
        "misses": misses,
        "software_share_percent": meter["software_share_basis_points"] / 100,
    }


def baseline(gold, documents):
    """Inputs: fixture and ordered documents. Outputs: literal lookup run. Errors: invalid gold raises ValueError."""
    loaded = gs.load_gold_set(json.dumps(gold))
    rows = []
    for item in loaded["gold"]["items"]:
        source = next((key for key, text in documents
                       if any(p.casefold() in text.casefold() for p in item["phrases"])), None)
        label = "VERIFIED" if source else "CAN'T ANSWER"
        steps = [{"step": "literal lookup", "made_by": "CODE"}]
        if "answer" in item:
            steps.append({"step": "supplied answer", "made_by": item["answer"]["made_by"]})
        rows.append(dict(item_id=item["item_id"], got_label=label, got_doc_id=source,
                         label_ok=label == item["expected_label"],
                         source_ok=source == item["expected_doc_id"], decision_steps=steps))
    return dict(gold_id=gold["gold_id"], case_id=gold["case_id"], gold_sha256=loaded["gold_sha256"],
                results=rows, totals={"items": len(rows)}, ai_used=False, notice=gs.core.LEGAL_INFORMATION_NOTICE)


def publish(path, extended=False):
    """Inputs: history Path and fixture selection. Outputs: appended record. Errors: malformed history raises ValueError."""
    history = json.loads(path.read_text(encoding="utf8")) if path.exists() else []
    if not isinstance(history, list):
        raise ValueError("Expected a JSON array of runs")
    with TemporaryDirectory() as folder:
        db = Path(folder) / "gold.db"
        gold = gs.extended_gold_fixture(db) if extended else gs.prepare_gold_fixture(db)
        docs = gs._FIXTURE_DOCS
        run = gs.run_gold_set(db, gold, {})
        record = dict(date=datetime.now(timezone.utc).date().isoformat(),
                      gold_sha256=run["gold_sha256"], engine=score(run),
                      literal_baseline=score(baseline(gold, docs)))
        history.append(record)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(history, indent=2) + "\n", encoding="utf8")
        temp.replace(path)
        return record


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--extended", action="store_true")
    print(publish(Path(__file__).resolve().parents[1] / "eval/gold_runs.json",
                  parser.parse_args().extended))
