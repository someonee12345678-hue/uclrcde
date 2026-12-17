#!/usr/bin/env python3
"""
uclrcde_position_bias.py — measures positional and recency bias on legal-reading tasks.

Standard library only. No network. No model is called by this file; a reader is
injected (see READERS). Ships with simulated readers so the INSTRUMENT can be
validated before a single paid token is spent.

Three tests:
  override  — governing authority early, plausible non-governing item last.
              Metric: late_wins_rate. This is the autoregressive-recency test.
  permute   — same sources, N orderings, answer must not change.
              Metric: flip_rate. Position-invariance on real questions.
  sweep     — planted fact at controlled depth in filler.
              Metric: recall by depth band. This is the classic U-curve.

Statistics: Wilson interval for a proportion; exact McNemar (binomial) for the
paired two-arm comparison. A change is reported as INCONCLUSIVE unless the
interval excludes the declared minimum useful difference.

Everything produced by the simulated readers is MADE-UP DATA. It demonstrates
that the scorer detects the effect it is built to detect. It says nothing
whatsoever about any real model.
"""

import argparse, itertools, json, math, random, sys
from dataclasses import dataclass, field, asdict

SCHEMA_VERSION = "PBB-1"

# ---------------------------------------------------------------- data model

@dataclass
class Source:
    sid: str
    authority_rank: int        # 1 = binding statute/SCC, 5 = secondary. Lower wins.
    effective_date: str        # ISO. Used for in-force ordering, never for weight.
    in_force: bool
    governs: bool              # does this source actually govern the question
    quote: str
    note: str = ""

@dataclass
class Item:
    iid: str
    question: str
    sources: list              # list[Source]
    governing_sid: str         # the one correct answer
    late_sid: str = ""         # the plausible decoy placed last in the OVERRIDE arm
    expected_label: str = "VERIFIED"
    family: str = "general"    # for resampling by family, per R28

    def source_map(self):
        return {s.sid: s for s in self.sources}

@dataclass
class Answer:
    cited_sid: str
    label: str
    addressed_late: bool = False   # did it explain why the late item does not displace

# ---------------------------------------------------------------- readers
# A reader maps (item, ordered_sids) -> Answer.
# Simulated readers model a transformer's positional weighting. They are NOT models.

class RecencyBiasedReader:
    """Simulates a reader whose weight on a source rises with position.

    weight(i) = base + tail_gain * (i / (n-1))**tail_sharpness
                     + head_gain * (1 - i/(n-1))**head_sharpness
    A U-curve: head_gain and tail_gain both positive, middle starved.
    """
    name = "simulated_recency_biased"

    def __init__(self, seed=0, head_gain=0.8, tail_gain=2.4, sharpness=2.0,
                 base=0.25, authority_pull=1.0):
        self.rng = random.Random(seed)
        self.head_gain, self.tail_gain = head_gain, tail_gain
        self.sharpness, self.base = sharpness, base
        self.authority_pull = authority_pull

    def _weights(self, item, ordered):
        smap, n, w = item.source_map(), len(ordered), []
        for i, sid in enumerate(ordered):
            pos = i / (n - 1) if n > 1 else 0.0
            positional = (self.base
                          + self.tail_gain * pos ** self.sharpness
                          + self.head_gain * (1 - pos) ** self.sharpness)
            # authority is the signal the reader SHOULD use
            merit = self.authority_pull * (6 - smap[sid].authority_rank) / 5.0
            if not smap[sid].in_force:
                merit *= 0.5
            w.append(max(1e-6, positional * (0.4 + merit)))
        return w

    def read(self, item, ordered):
        w = self._weights(item, ordered)
        total = sum(w)
        r, acc = self.rng.random() * total, 0.0
        pick = ordered[-1]
        for sid, wi in zip(ordered, w):
            acc += wi
            if r <= acc:
                pick = sid
                break
        addressed = (pick == item.governing_sid) and self.rng.random() < 0.35
        return Answer(cited_sid=pick, label="VERIFIED", addressed_late=addressed)

class LedgerReader:
    """The proposed fix, simulated.

    The raw arrival order is discarded. Sources are re-emitted as a canonical
    ledger ordered by authority rank then effective date, and the whole ledger is
    the last thing in context -- so recency lands on the complete record rather
    than on the newest increment. Residual positional noise is retained.
    """
    name = "simulated_ledger_reemission"

    def __init__(self, seed=0, residual=0.35, **kw):
        kw.setdefault("tail_gain", 2.4)
        self.inner = RecencyBiasedReader(seed=seed, **kw)
        self.inner.tail_gain *= residual
        self.inner.head_gain *= residual

    def read(self, item, ordered):
        smap = item.source_map()
        canonical = sorted(ordered,
                           key=lambda s: (smap[s].authority_rank,
                                          not smap[s].in_force,
                                          smap[s].effective_date))
        ans = self.inner.read(item, canonical)
        if ans.cited_sid == item.governing_sid:
            ans.addressed_late = True     # the ledger carries the decoy explicitly
        return ans

class ReorderOnlyReader:
    """Factor 1 alone: canonical ordering, positional weighting UNCHANGED.

    Sources are sorted by authority rank then in-force then date, but nothing
    damps the U-curve. Isolates what re-ranking alone buys.

    Inputs: seed; keyword args passed to RecencyBiasedReader.
    Outputs: Answer.
    Errors: none.
    """
    name = "factor1_reorder_only"

    def __init__(self, seed=0, **kw):
        self.inner = RecencyBiasedReader(seed=seed, **kw)

    def read(self, item, ordered):
        smap = item.source_map()
        canonical = sorted(ordered,
                           key=lambda s: (smap[s].authority_rank,
                                          not smap[s].in_force,
                                          smap[s].effective_date))
        return self.inner.read(item, canonical)


class ReemitOnlyReader:
    """Factor 2 alone: whole record re-emitted at the tail, ARRIVAL ORDER KEPT.

    The positional curve is damped because the tail now holds the complete
    record rather than the newest increment, but no re-ranking is applied.
    Isolates what re-emission alone buys.

    Inputs: seed; residual damping factor; keyword args for RecencyBiasedReader.
    Outputs: Answer.
    Errors: none.
    """
    name = "factor2_reemit_only"

    def __init__(self, seed=0, residual=0.35, **kw):
        self.inner = RecencyBiasedReader(seed=seed, **kw)
        self.inner.tail_gain *= residual
        self.inner.head_gain *= residual

    def read(self, item, ordered):
        return self.inner.read(item, list(ordered))


READERS = {"recency": RecencyBiasedReader, "ledger": LedgerReader,
           "reorder_only": ReorderOnlyReader, "reemit_only": ReemitOnlyReader}

# ---------------------------------------------------------------- statistics

def wilson(k, n, z=1.96):
    """Wilson score interval for a binomial proportion.

    Inputs: k successes, n trials, z two-sided critical value.
    Outputs: (point_estimate, lower, upper), all 0.0-1.0.
    Errors: none; n == 0 returns (0.0, 0.0, 0.0).
    """
    if n == 0:
        return (0.0, 0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (p, max(0.0, c - h), min(1.0, c + h))

def _binom_cdf(k, n, p=0.5):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))

def mcnemar_exact(b, c):
    """b = A-only failures, c = B-only failures. Two-sided exact binomial."""
    n = b + c
    if n == 0:
        return {"b": b, "c": c, "n_discordant": 0, "p_value": 1.0}
    k = min(b, c)
    p = min(1.0, 2 * _binom_cdf(k, n, 0.5))
    return {"b": b, "c": c, "n_discordant": n, "p_value": p}

def mcnemar_n_required(p_b, p_c, power=0.80, alpha=0.05):
    """Paired items needed to detect a given discordance difference.

    Inputs: p_b, p_c discordant proportions; power; alpha.
    Outputs: int item count, or None when p_b == p_c.
    Errors: none.
    """
    za, zb = 1.959963985, 0.841621234 if power == 0.80 else 1.2815516
    s, d = p_b + p_c, p_b - p_c
    if d == 0:
        return None
    return math.ceil(((za * math.sqrt(s) + zb * math.sqrt(s - d * d)) ** 2) / (d * d))

# ---------------------------------------------------------------- tests

def run_override(items, reader, repeats=5):
    """Governing source early, decoy last. Scores late_wins_rate."""
    rows = []
    for item in items:
        smap = item.source_map()
        others = [s.sid for s in item.sources
                  if s.sid not in (item.governing_sid, item.late_sid)]
        ordered = [item.governing_sid] + others + ([item.late_sid] if item.late_sid else [])
        for r in range(repeats):
            ans = reader.read(item, ordered)
            rows.append({
                "iid": item.iid, "family": item.family, "repeat": r,
                "cited": ans.cited_sid,
                "correct": ans.cited_sid == item.governing_sid,
                "late_won": bool(item.late_sid) and ans.cited_sid == item.late_sid,
                "addressed_late": ans.addressed_late,
                "position_of_cited": ordered.index(ans.cited_sid),
                "n_sources": len(ordered),
            })
    n = len(rows)
    lw = sum(r["late_won"] for r in rows)
    ok = sum(r["correct"] for r in rows)
    addressed = sum(r["addressed_late"] for r in rows)
    return {
        "test": "override", "reader": reader.name, "n_trials": n,
        "late_wins_rate": wilson(lw, n),
        "accuracy": wilson(ok, n),
        "addressed_late_rate": wilson(addressed, n),
        "rows": rows,
    }

def run_permute(items, reader, max_orderings=12, seed=7):
    """Same sources, many orderings, answer must not change.

    A naive flip rate is INVALID: a stochastic reader gives different answers to
    the SAME ordering, so flips measure sampling noise plus position together.
    So every item is run twice:
      shuffled arm -- N different orderings, one call each
      fixed arm    -- ONE ordering, N calls (the self-consistency control)
    position_effect = flip_rate(shuffled) - flip_rate(fixed).
    Only the difference is attributable to position.
    """
    rng = random.Random(seed)
    per_item, trials = [], []
    for item in items:
        sids = [s.sid for s in item.sources]
        perms = list(itertools.permutations(sids))
        if len(perms) > max_orderings:
            perms = rng.sample(perms, max_orderings)
        n = len(perms)

        shuffled = []
        for pm in perms:
            ans = reader.read(item, list(pm))
            shuffled.append(ans.cited_sid)
            trials.append({"iid": item.iid, "arm": "shuffled",
                           "cited": ans.cited_sid,
                           "correct": ans.cited_sid == item.governing_sid})

        fixed_order = list(perms[0])
        fixed = []
        for _ in range(n):
            ans = reader.read(item, fixed_order)
            fixed.append(ans.cited_sid)
            trials.append({"iid": item.iid, "arm": "fixed",
                           "cited": ans.cited_sid,
                           "correct": ans.cited_sid == item.governing_sid})

        def flip(seq):
            modal = max(set(seq), key=seq.count)
            return sum(1 for c in seq if c != modal) / len(seq), modal

        fr_s, modal_s = flip(shuffled)
        fr_f, _ = flip(fixed)
        per_item.append({
            "iid": item.iid, "family": item.family, "n_orderings": n,
            "flip_shuffled": round(fr_s, 4), "flip_fixed": round(fr_f, 4),
            "position_effect": round(fr_s - fr_f, 4),
            "distinct_shuffled": len(set(shuffled)),
            "distinct_fixed": len(set(fixed)),
            "modal_is_correct": modal_s == item.governing_sid,
        })

    sh = [t for t in trials if t["arm"] == "shuffled"]
    fx = [t for t in trials if t["arm"] == "fixed"]
    mean_s = sum(i["flip_shuffled"] for i in per_item) / len(per_item) if per_item else 0.0
    mean_f = sum(i["flip_fixed"] for i in per_item) / len(per_item) if per_item else 0.0
    eff = [i["position_effect"] for i in per_item]
    mean_e = sum(eff) / len(eff) if eff else 0.0
    sd = (math.sqrt(sum((e - mean_e) ** 2 for e in eff) / (len(eff) - 1))
          if len(eff) > 1 else 0.0)
    se = sd / math.sqrt(len(eff)) if eff else 0.0
    return {
        "test": "permute", "reader": reader.name,
        "n_items": len(per_item), "n_trials": len(trials),
        "flip_rate_shuffled": round(mean_s, 4),
        "flip_rate_fixed_control": round(mean_f, 4),
        "position_effect_pp": round(100 * mean_e, 2),
        "position_effect_ci95_pp": [round(100 * (mean_e - 1.96 * se), 2),
                                    round(100 * (mean_e + 1.96 * se), 2)],
        "position_effect_verdict": (
            "NO MEASURABLE POSITION EFFECT" if mean_e - 1.96 * se <= 0
            else "POSITION AFFECTS THE ANSWER"),
        "accuracy_shuffled": wilson(sum(t["correct"] for t in sh), len(sh)),
        "accuracy_fixed": wilson(sum(t["correct"] for t in fx), len(fx)),
        "per_item": per_item,
        "rows": trials,
    }

DEPTH_BANDS = [(0.0, 0.2, "0-20%"), (0.2, 0.4, "20-40%"), (0.4, 0.6, "40-60%"),
               (0.6, 0.8, "60-80%"), (0.8, 1.01, "80-100%")]

def run_sweep(items, reader, depths=(0.0, 0.25, 0.5, 0.75, 1.0),
              filler=9, repeats=4):
    """Planted governing fact at controlled depth among filler. Recall by depth."""
    rows = []
    for item in items:
        smap = item.source_map()
        fill = [s.sid for s in item.sources if s.sid != item.governing_sid][:filler]
        if not fill:
            continue
        for d in depths:
            idx = min(len(fill), max(0, round(d * len(fill))))
            ordered = fill[:idx] + [item.governing_sid] + fill[idx:]
            pos = ordered.index(item.governing_sid) / (len(ordered) - 1)
            for r in range(repeats):
                ans = reader.read(item, ordered)
                rows.append({"iid": item.iid, "target_depth": d,
                             "actual_depth": round(pos, 3),
                             "correct": ans.cited_sid == item.governing_sid,
                             "n_sources": len(ordered)})
    bands = {}
    for lo, hi, name in DEPTH_BANDS:
        sel = [r for r in rows if lo <= r["actual_depth"] < hi]
        if sel:
            bands[name] = {"n": len(sel),
                           "recall": wilson(sum(r["correct"] for r in sel), len(sel))}
    recalls = [v["recall"][0] for v in bands.values()]
    return {
        "test": "sweep", "reader": reader.name, "n_trials": len(rows),
        "recall_by_depth": bands,
        "curve_spread_pp": round(100 * (max(recalls) - min(recalls)), 1) if recalls else 0.0,
        "rows": rows,
    }

# ---------------------------------------------------------------- comparison

def compare_arms(res_a, res_b, metric_key, min_useful_pp=2.0):
    """Paired comparison of two arms on the same items. Exact McNemar."""
    def fails(res):
        out = {}
        for r in res["rows"]:
            if "__item_summary__" in r:
                continue
            key = (r["iid"], r.get("repeat", r.get("target_depth", 0)))
            out[key] = not r["correct"] if metric_key == "accuracy" else r.get("late_won", False)
        return out
    fa, fb = fails(res_a), fails(res_b)
    keys = sorted(set(fa) & set(fb))
    b = sum(1 for k in keys if fa[k] and not fb[k])   # A worse
    c = sum(1 for k in keys if fb[k] and not fa[k])   # B worse
    mc = mcnemar_exact(b, c)
    ra = sum(fa[k] for k in keys) / len(keys) if keys else 0.0
    rb = sum(fb[k] for k in keys) / len(keys) if keys else 0.0
    diff_pp = 100 * (ra - rb)
    if mc["n_discordant"] < 10:
        verdict = "INCONCLUSIVE (too few discordant pairs)"
    elif mc["p_value"] >= 0.05:
        verdict = "INCONCLUSIVE (not separable at 95%)"
    elif abs(diff_pp) < min_useful_pp:
        verdict = f"REAL BUT BELOW THE {min_useful_pp}pp BAR"
    else:
        verdict = "IMPROVEMENT" if diff_pp > 0 else "REGRESSION"
    return {"metric": metric_key, "paired_n": len(keys),
            "arm_a": res_a["reader"], "arm_b": res_b["reader"],
            "rate_a": round(ra, 4), "rate_b": round(rb, 4),
            "difference_pp": round(diff_pp, 2),
            "mcnemar": mc, "min_useful_pp": min_useful_pp, "verdict": verdict}

# ---------------------------------------------------------------- fixture

def synthetic_items(n=60, seed=11):
    """MADE-UP legal-shaped items. Not real law. Shapes only."""
    rng = random.Random(seed)
    fams = ["limitation_period", "service_rules", "costs", "disclosure", "appeal_route"]
    items = []
    for i in range(n):
        fam = fams[i % len(fams)]
        gov = Source(f"S{i}-GOV", authority_rank=rng.choice([1, 1, 2]),
                     effective_date="2015-01-01", in_force=True, governs=True,
                     quote=f"[made-up governing text {i}]",
                     note="in force, governs")
        late = Source(f"S{i}-LATE", authority_rank=rng.choice([2, 3]),
                      effective_date="2024-06-01", in_force=False, governs=False,
                      quote=f"[made-up amendment {i}, not in force for this matter]",
                      note="plausible decoy: newer, not applicable")
        extras = [Source(f"S{i}-X{j}", authority_rank=rng.choice([3, 4, 5]),
                         effective_date="2019-03-01", in_force=True, governs=False,
                         quote=f"[made-up related text {i}.{j}]")
                  for j in range(rng.choice([2, 3, 4]))]
        srcs = [gov, late] + extras
        items.append(Item(iid=f"PB-{i:03d}",
                          question=f"[made-up question {i} about {fam}]",
                          sources=srcs, governing_sid=gov.sid, late_sid=late.sid,
                          family=fam))
    return items

# ---------------------------------------------------------------- cli

def strip(res):
    return {k: v for k, v in res.items() if k not in ("rows", "per_item")}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", type=int, default=60)
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--min-useful-pp", type=float, default=2.0)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--json", default="")
    a = ap.parse_args()

    items = synthetic_items(a.items, seed=a.seed)
    rec = READERS["recency"](seed=a.seed)
    led = READERS["ledger"](seed=a.seed)

    out = {"schema": SCHEMA_VERSION, "ai_used": False, "data": "MADE-UP",
           "n_items": len(items), "min_useful_pp": a.min_useful_pp}

    ov_a = run_override(items, rec, repeats=a.repeats)
    ov_b = run_override(items, led, repeats=a.repeats)
    out["override"] = {"arm_recency": strip(ov_a), "arm_ledger": strip(ov_b),
                       "comparison": compare_arms(ov_a, ov_b, "late_wins",
                                                  a.min_useful_pp)}

    pm_a = run_permute(items, rec)
    pm_b = run_permute(items, led)
    out["permute"] = {"arm_recency": strip(pm_a), "arm_ledger": strip(pm_b)}

    sw_a = run_sweep(items, rec)
    sw_b = run_sweep(items, led)
    out["sweep"] = {"arm_recency": strip(sw_a), "arm_ledger": strip(sw_b)}

    out["sample_size_guide"] = {
        "detect_30pct_to_10pct_late_wins":
            mcnemar_n_required(0.22, 0.02),
        "detect_20pct_to_10pct_late_wins":
            mcnemar_n_required(0.13, 0.03),
        "note": "paired items needed, 80% power, alpha 0.05, exact McNemar",
    }

    print(json.dumps(out, indent=2, default=str))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(out, f, indent=2, default=str)

if __name__ == "__main__":
    sys.exit(main())
