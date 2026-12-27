"""Tests for uclrcde_packet_order (B29 job 2, apccs #621).

Pass line, written before the first run (and in the pull request): on 60
made-up questions x 5 repeats with the simulated recency reader, the
bookend order must WIN on late_wins -- the metric #604 chose for idea 2 --
by compare_arms verdict IMPROVEMENT (>= 2 points, McNemar p < 0.05), and
must not be a REGRESSION on accuracy. If it had failed, the order would
have stayed unconnected, with the reason recorded on apccs #621.

All data is synthetic. The page test binds nothing; it calls the request
handler directly, the way test_uclrcde_ui.py does.
Run from the code/ folder: python3 test_uclrcde_packet_order.py
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_packet_order as po
import uclrcde_position_bias as pb
import uclrcde_ui as ui

ON_DATE = "2099-06-01"


def hit(**changes):
    base = {"passage_id": 1, "doc_id": "D1", "section": "General",
            "text": "some words", "score": 0.02, "terms": [],
            "in_force_from": None, "in_force_to": None,
            "doc_type": "CASE_MATERIAL"}
    base.update(changes)
    return base


class StrengthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: B29 packet order -> strongest first, second strongest last", flush=True)

    def test_each_signal_moves_the_score_the_right_way(self):
        q = "widget inspection booked"
        plain = hit(text="widget inspection booked together here")
        self.assertGreater(
            po.passage_strength(q, hit(text=plain["text"], terms=[{"term": "inspection", "certified": True}])),
            po.passage_strength(q, plain))                       # certified term helps
        self.assertGreater(
            po.passage_strength(q, hit(text=plain["text"], section="Widget inspection")),
            po.passage_strength(q, plain))                       # section title helps
        self.assertGreater(
            po.passage_strength(q, plain),
            po.passage_strength(q, hit(text="widget " + "filler " * 30 + "inspection " + "filler " * 30 + "booked")))
        #                                                          words close together beat scattered
        self.assertGreater(
            po.passage_strength(q, hit(text=plain["text"], in_force_from="2020-01-01"), ON_DATE),
            po.passage_strength(q, hit(text=plain["text"], in_force_from="2020-01-01",
                                       in_force_to="2021-01-01"), ON_DATE))
        #                                                          in force beats out of force
        self.assertGreater(
            po.passage_strength(q, hit(text=plain["text"], doc_type="PUBLIC_LAW")),
            po.passage_strength(q, plain))                       # legal rank helps

    def test_bookend_shape(self):
        def results(n):
            return [hit(passage_id=i, score=0.05 - 0.01 * i) for i in range(n)]
        # Strength here follows the search score alone, so strength order
        # is passage order 0,1,2,...: bookend must give [0, 2, 3, ..., n-1, 1].
        for n, expected in ((0, []), (1, [0]), (2, [0, 1]),
                            (3, [0, 2, 1]), (5, [0, 2, 3, 4, 1])):
            got = [h["passage_id"] for h in po.resort_results("anything", results(n))]
            self.assertEqual(got, expected, f"n={n}")

    def test_words_never_change_and_input_is_not_edited(self):
        original = [hit(passage_id=1, text="exact words one", score=0.03),
                    hit(passage_id=2, text="exact words two", score=0.02),
                    hit(passage_id=3, text="exact words three", score=0.01)]
        snapshot = [dict(h) for h in original]
        out = po.resort_results("exact words", original)
        self.assertEqual(original, snapshot)
        self.assertEqual(sorted(h["text"] for h in out),
                         ["exact words one", "exact words three", "exact words two"])
        self.assertTrue(all("strength" in h for h in out))


# ------------------------------------------------------------ compare_arms

def _made_up_item(i: int):
    """One made-up question and its search results: the governing passage
    mid-packet, a plausible out-of-force decoy last (the recency trap)."""
    q = f"matter{i} filing deadline"
    gov = {"passage_id": i * 10 + 1, "doc_id": f"D{i}-GOV", "section": f"Matter{i} filing deadline rule",
           "text": f"the matter{i} filing deadline is thirty days from service",
           "score": 0.020, "terms": [{"term": "filing", "certified": True}],
           "in_force_from": "2020-01-01", "in_force_to": None, "doc_type": "PUBLIC_LAW"}
    decoy = {"passage_id": i * 10 + 2, "doc_id": f"D{i}-DEC", "section": "General notes",
             "text": f"a note about matter{i} and other business entirely, from an old circular",
             "score": 0.030, "terms": [],
             "in_force_from": "2018-01-01", "in_force_to": "2021-01-01", "doc_type": "CASE_MATERIAL"}
    f1 = {"passage_id": i * 10 + 3, "doc_id": f"D{i}-F1", "section": "Filing office hours",
          "text": "the filing office opens at nine and closes at four",
          "score": 0.025, "terms": [],
          "in_force_from": "2020-01-01", "in_force_to": None, "doc_type": "CASE_MATERIAL"}
    f2 = {"passage_id": i * 10 + 4, "doc_id": f"D{i}-F2", "section": "Old circulars",
          "text": "a deadline mentioned in passing among many unrelated words and topics here",
          "score": 0.015, "terms": [],
          "in_force_from": "2020-01-01", "in_force_to": None, "doc_type": "CASE_MATERIAL"}
    return q, [f1, gov, f2, decoy]


def _to_pb_item(i: int, q: str, ordered_hits: list):
    sources = []
    for h in ordered_hits:
        if h["doc_id"].endswith("GOV"):
            sources.append(pb.Source(h["doc_id"], 1, "2015-01-01", True, True, h["text"]))
        elif h["doc_id"].endswith("DEC"):
            sources.append(pb.Source(h["doc_id"], 3, "2024-06-01", False, False, h["text"]))
        else:
            sources.append(pb.Source(h["doc_id"], 5, "2019-03-01", True, False, h["text"]))
    return pb.Item(iid=f"B29-{i:03d}", question=q, sources=sources,
                   governing_sid=f"D{i}-GOV", late_sid=f"D{i}-DEC")


def _run(order_fn, seed=9, n=60, repeats=5):
    reader = pb.RecencyBiasedReader(seed=seed)
    rows = []
    for i in range(n):
        q, search_order = _made_up_item(i)
        item = _to_pb_item(i, q, order_fn(q, search_order))
        sids = [s.sid for s in item.sources]
        for r in range(repeats):
            ans = reader.read(item, sids)
            rows.append({"iid": item.iid, "repeat": r, "cited": ans.cited_sid,
                         "correct": ans.cited_sid == item.governing_sid,
                         "late_won": ans.cited_sid == item.late_sid})
    return {"test": "override", "reader": reader.name, "n_trials": len(rows), "rows": rows}


class CompareArmsTests(unittest.TestCase):
    """The pass line from the pull request, checked exactly as written."""

    @classmethod
    def setUpClass(cls):
        cls.search = _run(lambda q, hits: list(hits))
        cls.bookend = _run(lambda q, hits: po.resort_results(q, hits, ON_DATE))

    def test_bookend_wins_on_late_wins(self):
        c = pb.compare_arms(self.search, self.bookend, "late_wins", min_useful_pp=2.0)
        self.assertEqual(c["verdict"], "IMPROVEMENT")
        self.assertGreaterEqual(c["difference_pp"], 2.0)
        self.assertLess(c["mcnemar"]["p_value"], 0.05)

    def test_bookend_does_not_regress_accuracy(self):
        c = pb.compare_arms(self.search, self.bookend, "accuracy", min_useful_pp=2.0)
        self.assertNotEqual(c["verdict"], "REGRESSION")
        self.assertEqual(c["verdict"], "IMPROVEMENT")


class ThroughThePageTests(unittest.TestCase):
    """The connection itself: through the real workspace handler, the
    passage_search op returns the bookend order with strengths shown."""

    CASE = "MATTER-B29-PAGE"
    PORT = 8537

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_b29_")
        self.addCleanup(self.temp.cleanup)
        folder = Path(self.temp.name) / "ui"
        folder.mkdir()
        source_ui = Path(ui.__file__).resolve().parents[1] / "ui"
        for name in ui.PAGE_FILES:
            (folder / name).write_text((source_ui / name).read_text(encoding="utf-8"), encoding="utf-8")
        self.config = {"db_path": str(Path(self.temp.name) / "state" / "synthetic.db"),
                       "ui_dir": str(folder), "port": self.PORT}
        core.init_uclrcde_db_and_register_matter(
            self.config["db_path"], self.CASE, "Made-up matter", "BC", "Small Claims", "APPLICANT")

    def page(self, data):
        headers = {"Host": f"127.0.0.1:{self.PORT}", "Content-Type": "application/json",
                   "Origin": f"http://127.0.0.1:{self.PORT}"}
        request = {"method": "POST", "path": "/api/legal/app/workspace", "headers": headers,
                   "body": json.dumps({"case_id": self.CASE, **data}).encode("utf-8"),
                   "client_ip": "127.0.0.1"}
        reply = ui.handle_legal_request(self.config, request)
        return reply["http_status"], json.loads(reply["body"])

    def test_passage_search_returns_bookend_order(self):
        texts = [
            "the purple wheelbarrow stands beside the gate and the fence near the lane",
            "purple wheelbarrow",  # the query words, tight together
            "a wheelbarrow of a most unusual purple shade was seen once",
        ]
        for n, text in enumerate(texts):
            status, added = self.page({"op": "add_paper_text", "text": text,
                                       "title": f"paper {n}", "filename": f"paper{n}.txt"})
            self.assertEqual(status, 200, added)
        status, found = self.page({"op": "passage_search", "query": "purple wheelbarrow"})
        self.assertEqual(status, 200, found)
        results = found["results"]
        self.assertGreaterEqual(len(results), 3)
        strengths = [h["strength"] for h in results]
        self.assertEqual(strengths[0], max(strengths))          # strongest first
        self.assertEqual(strengths[-1], sorted(strengths)[-2])  # second strongest last
        self.assertEqual(sorted(h["text"] for h in results), sorted(texts))  # words unchanged


if __name__ == "__main__":
    unittest.main()
