"""Synthetic offline tests for Batch LS-F (evidence map, drawing, size limit).

Made-up data only. No network. Run from code/ with python3 test_uclrcde_evidence.py.
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_evidence as ev

MATTER = "MATTER-SYNTH-0001"
OTHER = "MATTER-SYNTH-0002"
TEXT = (
    "AFFIDAVIT #1 OF JANE ROE (made-up)\n"
    "1. I paid a $3,000 deposit on 3 March 2026.\n"
    "2. John Doe sent the made-up notice on 9 March 2026.\n"
    "3. Nothing else happened that month.\n"
)
QUOTE = "I paid a $3,000 deposit"
QUOTE2 = "John Doe sent the made-up notice"


class UclrcdeBatchLSFTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: EVIDENCE = MAP -> bridge")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsf_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        for m in (MATTER, OTHER):
            core.init_uclrcde_db_and_register_matter(self.db, m, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "DOC-1", "Made-up affidavit", TEXT, "OWN_CASE")
        core.ingest_and_lock_legal_source_document(self.db, OTHER, "DOC-X", "Made-up other", TEXT, "OWN_CASE")

    def tearDown(self):
        self.temp.cleanup()

    def link(self, **changes):
        base = {"matter_id": MATTER, "from_doc_id": "DOC-1", "to_ref": "POINT-1", "link_type": "supports_point",
                "pinpoint": "para 1", "basis_quote": QUOTE, "page_num": 1}
        base.update(changes)
        return ev.create_evidence_map_link(self.db, base)

    def refused(self, code, fn, *args):
        with self.assertRaises(ValueError) as ctx:
            fn(*args)
        self.assertTrue(str(ctx.exception).startswith(code), str(ctx.exception))

    def count(self, table):
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    # LS-F01
    def test_lsf01_create_evidence_map_link_valid(self):
        out = self.link()
        self.assertEqual((out["link_id"], out["status"], out["link_status"]), ("LINK-1", "UNVERIFIED", "UNVERIFIED"))
        self.assertEqual(out["link_type"], "supports_point")
        again = self.link()
        self.assertEqual((again["link_id"], again["status"]), ("LINK-1", "ALREADY_LINKED"))
        self.assertEqual(self.link(page_num=None, to_ref="CARD:DOC-1")["link_id"], "LINK-2")
        self.assertEqual(self.count("evidence_map_links"), 2)

    def test_lsf01_create_evidence_map_link_refuses_bad_quote_or_type(self):
        for field in ("matter_id", "from_doc_id", "to_ref", "link_type", "pinpoint", "basis_quote"):
            with self.subTest(missing=field):
                self.refused("MISSING_LINK_FIELD", lambda: self.link(**{field: " "}))
        self.refused("MISSING_LINK_FIELD", ev.create_evidence_map_link, self.db, "nope")
        for bad in ("supports", "mentions", "contradicts", "SUPPORTS_POINT"):
            self.refused("INVALID_LINK_TYPE", lambda: self.link(link_type=bad))
        for bad in (0, -1, "1", 1.5, True):
            self.refused("INVALID_PAGE_NUM", lambda: self.link(page_num=bad))
        self.refused("QUOTE_CHECK_FAILED", lambda: self.link(basis_quote="a sentence that is not there"))
        self.refused("DOCUMENT_NOT_IN_MATTER", lambda: self.link(from_doc_id="DOC-X"))
        self.refused("MATTER_NOT_FOUND", lambda: self.link(matter_id="MATTER-NONE"))
        self.assertEqual(self.count("evidence_map_links"), 0)

    # LS-F02
    def test_lsf02_confirm_evidence_map_link_sets_verified(self):
        self.link()
        out = ev.confirm_evidence_map_link(self.db, "LINK-1", "JR", "2026-11-05")
        self.assertEqual(out["link_status"], "VERIFIED_BY_PERSON")
        self.assertEqual(out["treatment_label"], "treatment checked by JR on 2026-11-05")
        self.assertNotIn("still good law", str(out).lower())
        conn = sqlite3.connect(str(self.db))
        try:
            reviews = conn.execute("SELECT link_id, status, checked_by, checked_on FROM evidence_link_reviews").fetchall()
            links = conn.execute("SELECT COUNT(*) FROM evidence_map_links").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(reviews, [("LINK-1", "VERIFIED_BY_PERSON", "JR", "2026-11-05")])
        self.assertEqual(links, 1)

    def test_lsf02_confirm_evidence_map_link_refuses_missing_initials_or_date(self):
        self.link()
        self.refused("LINK_NOT_FOUND", ev.confirm_evidence_map_link, self.db, "LINK-99", "JR", "2026-11-05")
        self.refused("LINK_NOT_FOUND", ev.confirm_evidence_map_link, self.db, "bad", "JR", "2026-11-05")
        for bad in ("", "  ", None):
            self.refused("MISSING_INITIALS", ev.confirm_evidence_map_link, self.db, "LINK-1", bad, "2026-11-05")
        for bad in ("J1", "ABCDEFGHI"):
            self.refused("INVALID_INITIALS", ev.confirm_evidence_map_link, self.db, "LINK-1", bad, "2026-11-05")
        for bad in ("2026-02-30", "05/11/2026", "", None):
            self.refused("INVALID_ISO_DATE", ev.confirm_evidence_map_link, self.db, "LINK-1", "JR", bad)
        seeded = ev.seed_citing_links_and_overruled_warning(self.db, MATTER, "CASE-A", ["CITER-1"])
        self.refused("MISSING_BASIS_QUOTE", ev.confirm_evidence_map_link, self.db, seeded["seeded_link_ids"][0], "JR", "2026-11-05")
        self.assertEqual(self.count("evidence_link_reviews"), 0)

    # LS-F03
    def test_lsf03_seed_citing_links_unverified_only(self):
        out = ev.seed_citing_links_and_overruled_warning(self.db, MATTER, "CASE-A", ["CITER-1", "CITER-2"])
        self.assertEqual(out["seeded_count"], 2)
        self.assertEqual(out["flagged_link_ids"], [])
        again = ev.seed_citing_links_and_overruled_warning(self.db, MATTER, "CASE-A", ["CITER-1"])
        self.assertEqual(again["seeded_count"], 0)
        conn = sqlite3.connect(str(self.db))
        try:
            rows = conn.execute("SELECT link_type, basis_quote FROM evidence_map_links").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("cites", ""), ("cites", "")])
        self.assertEqual(self.count("evidence_link_reviews"), 0)
        for bad in ("", " ", None, 5):
            self.refused("INVALID_IDENTIFIER", ev.seed_citing_links_and_overruled_warning, self.db, MATTER, bad, ["C"])
            self.refused("INVALID_IDENTIFIER", ev.seed_citing_links_and_overruled_warning, self.db, bad, "CASE-A", ["C"])
        for bad in ("CITER-1", None, ["ok", " "], [3]):
            self.refused("INVALID_CITING_LIST", ev.seed_citing_links_and_overruled_warning, self.db, MATTER, "CASE-A", bad)

    def test_lsf03_overruled_case_attaches_warning_to_all_uses(self):
        self.link(to_ref="CASE-A", link_type="applies", pinpoint="para 2")
        self.link(to_ref="CASE-B", link_type="applies")
        over = self.link(to_ref="CASE-A", link_type="overrules", basis_quote=QUOTE2, pinpoint="para 3")
        out = ev.seed_citing_links_and_overruled_warning(self.db, MATTER, "CASE-A", ["CITER-1"])
        self.assertEqual(out["flagged_link_ids"], ["LINK-1", "LINK-4"])
        for w in out["warnings"]:
            self.assertEqual((w["warning"], w["overruling_link_ids"], w["overruling_link_verified"]), ("OVERRULED_WARNING", [over["link_id"]], False))
        ev.confirm_evidence_map_link(self.db, over["link_id"], "JR", "2026-11-05")
        warned = ev.get_link_warnings(self.db, MATTER)["warnings"]
        self.assertTrue(all(w["overruling_link_verified"] for w in warned))
        self.assertNotIn("LINK-2", [w["link_id"] for w in warned])
        self.assertNotIn("LINK-3", [w["link_id"] for w in warned])
        reversed_ = self.link(to_ref="CASE-B", link_type="reverses", basis_quote=QUOTE2, pinpoint="para 4")
        self.assertIn("LINK-2", [w["link_id"] for w in ev.get_link_warnings(self.db, MATTER)["warnings"]])
        self.assertEqual(reversed_["link_type"], "reverses")
        self.assertEqual(self.count("evidence_link_reviews"), 1)

    # LS-F04
    def events(self):
        return [
            {"event_date": "2026-03-09", "label": QUOTE2, "doc_id": "DOC-1"},
            {"event_date": "2026-03-03", "label": QUOTE, "doc_id": "DOC-1"},
        ]

    def test_lsf04_render_court_ready_evidence_svg_byte_identical(self):
        self.link()
        self.link(to_ref="POINT-2", basis_quote=QUOTE2, pinpoint="para 2")
        ev.confirm_evidence_map_link(self.db, "LINK-1", "JR", "2026-11-05")
        first = ev.render_court_ready_evidence_svg(self.db, MATTER, self.events())
        second = ev.render_court_ready_evidence_svg(self.db, MATTER, list(reversed(self.events())))
        self.assertEqual(first, second)
        svg = first["svg"]
        self.assertIn('width="612" height="792"', svg)
        self.assertLess(svg.index("2026-03-03"), svg.index("2026-03-09"))
        start = TEXT.index(QUOTE)
        self.assertIn(f"uclrcde:doc/DOC-1?start={start}&amp;end={start + len(QUOTE)}", svg)
        self.assertEqual(svg.count("[UNVERIFIED]"), 1)
        self.assertEqual(svg.count("stroke-dasharray"), 1)
        self.assertIn("JR on 2026-11-05]", svg)
        self.assertIn("not legal advice", svg)
        self.assertRegex(first["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(ev.render_court_ready_evidence_svg(self.db, MATTER, [])["svg"].count("No events."), 1)

    def test_lsf04_render_court_ready_evidence_svg_refuses_unverified_label(self):
        self.refused("INVALID_MATTER_ID", ev.render_court_ready_evidence_svg, self.db, " ", [])
        self.refused("INVALID_MATTER_ID", ev.render_court_ready_evidence_svg, self.db, "MATTER-NONE", [])
        bad = [{"event_date": "2026-03-09", "label": "a thing that never happened", "doc_id": "DOC-1"}]
        self.refused("LABEL_QUOTE_CHECK_FAILED", ev.render_court_ready_evidence_svg, self.db, MATTER, bad)
        self.refused("MISSING_SOURCE_TRACE", ev.render_court_ready_evidence_svg, self.db, MATTER, [{"event_date": "2026-03-09", "label": QUOTE}])
        self.refused("MISSING_EVENT_FIELD", ev.render_court_ready_evidence_svg, self.db, MATTER, [{"doc_id": "DOC-1", "label": QUOTE}])
        self.refused("MISSING_EVENT_FIELD", ev.render_court_ready_evidence_svg, self.db, MATTER, "nope")
        self.refused("INVALID_ISO_DATE", ev.render_court_ready_evidence_svg, self.db, MATTER, [{"event_date": "9 March", "label": QUOTE, "doc_id": "DOC-1"}])
        self.refused("DOCUMENT_NOT_IN_MATTER", ev.render_court_ready_evidence_svg, self.db, MATTER, [{"event_date": "2026-03-09", "label": QUOTE, "doc_id": "DOC-X"}])
        many = [{"event_date": "2026-03-%02d" % (i % 28 + 1), "label": QUOTE, "doc_id": "DOC-1"} for i in range(80)]
        self.refused("TOO_MUCH_FOR_ONE_PAGE", ev.render_court_ready_evidence_svg, self.db, MATTER, many)

    # LS-F05
    def test_lsf05_enforce_ai_request_char_limit_allows_within_budget(self):
        items = ["a" * 10, "b" * 5]
        out = ev.enforce_ai_request_char_limit(self.db, MATTER, items, 15)
        self.assertEqual((out["status"], out["items"], out["char_count"], out["item_count"]), ("OK", items, 15, 2))
        eight = ["x"] * 8
        self.assertEqual(ev.enforce_ai_request_char_limit(self.db, MATTER, eight, 100)["item_count"], 8)
        conn = sqlite3.connect(str(self.db))
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(ai_request_size_log)")]
            rows = conn.execute("SELECT matter_id, item_count, char_count, max_chars, status FROM ai_request_size_log").fetchall()
        finally:
            conn.close()
        self.assertNotIn("items", cols)
        self.assertEqual(rows[0], (MATTER, 2, 15, 15, "OK"))

    def test_lsf05_enforce_ai_request_char_limit_refuses_one_char_over(self):
        items = ["a" * 10, "b" * 6]
        self.refused("CHAR_LIMIT_EXCEEDED", ev.enforce_ai_request_char_limit, self.db, MATTER, items, 15)
        self.assertEqual(items, ["a" * 10, "b" * 6])
        self.refused("ITEM_LIMIT_EXCEEDED", ev.enforce_ai_request_char_limit, self.db, MATTER, ["x"] * 9, 100)
        self.refused("ITEM_LIMIT_EXCEEDED", ev.enforce_ai_request_char_limit, self.db, MATTER, ["x"] * 3, 100, 2)
        for bad in (0, -5, True, "9", 2.5):
            self.refused("INVALID_LIMIT", ev.enforce_ai_request_char_limit, self.db, MATTER, ["x"], bad)
            self.refused("INVALID_LIMIT", ev.enforce_ai_request_char_limit, self.db, MATTER, ["x"], 10, bad)
        self.refused("INVALID_EVIDENCE_ITEMS", ev.enforce_ai_request_char_limit, self.db, MATTER, "text", 10)
        self.refused("INVALID_EVIDENCE_ITEMS", ev.enforce_ai_request_char_limit, self.db, MATTER, [1], 10)
        self.refused("INVALID_MATTER_ID", ev.enforce_ai_request_char_limit, self.db, "MATTER-NONE", ["x"], 10)
        conn = sqlite3.connect(str(self.db))
        try:
            statuses = [r[0] for r in conn.execute("SELECT status FROM ai_request_size_log ORDER BY log_id")]
        finally:
            conn.close()
        self.assertEqual(statuses, ["CHAR_LIMIT_EXCEEDED", "ITEM_LIMIT_EXCEEDED", "ITEM_LIMIT_EXCEEDED"])


if __name__ == "__main__":
    unittest.main()
