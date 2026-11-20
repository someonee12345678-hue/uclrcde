"""Synthetic offline tests for the review screen (Batch UI-5).

Made-up matters, documents, issue tables and exhibits only, in temporary folders. No network.
Run from code/ with python3 test_uclrcde_ui_review.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_blocks as blocks
import uclrcde_core as core
import uclrcde_ui as ui
import uclrcde_ui_review as review

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
MATTER = "MATTER-SYNTH-0001"
OTHER_MATTER = "MATTER-SYNTH-0002"
BIG_MATTER = "MATTER-SYNTH-0003"
AT = "2026-11-20T09:00:00-08:00"
LETTER_TEXT = "The tenant must pay 500 dollars on the first day of each month. The landlord gave notice on 2026-01-05."
AFFIDAVIT_TEXT = "AFFIDAVIT\n\n1. I am Jane Roe and I live in Synthville.\n\n2. My made-up lease is attached as Exhibit \"A\".\n\nSWORN BEFORE ME at Synthville on 2026-01-05."
PHOTO_TEXT = "A made-up photograph description of the front door."
QUOTE = "must pay 500 dollars"


def _table(issue_id: str = "ISSUE-1", claimant: int = 2, respondent: int = 3, **changes) -> dict:
    """A made-up issue table. Inputs: an id, point counts and changes. Outputs: a dict. Errors: none."""
    built = {"issue_id": issue_id, "title": "Is rent owed?",
             "claimant_points": [{"text": f"Claimant point {n}.", "refs": [{"doc_id": "SYNTH-LETTER", "quote": QUOTE}] if n == 1 else []}
                                 for n in range(1, claimant + 1)],
             "respondent_points": [{"text": f"Respondent point {n}.", "refs": []} for n in range(1, respondent + 1)]}
    built.update(changes)
    return built


def _mark(importance: str = "NORMAL", finished: bool = False, refers_to: list | None = None, passage: dict | None = None) -> dict:
    """A made-up importance mark. Inputs: the mark fields. Outputs: a dict. Errors: none."""
    return {"importance": importance, "finished": finished, "refers_to": refers_to or [], "passage": passage}


def _questionnaire(**changes) -> dict:
    """A made-up lawyer-review questionnaire. Inputs: changes. Outputs: a dict. Errors: none."""
    built = {"dealing_with": "A made-up rent notice.", "doc_ids": ["SYNTH-LETTER", "SYNTH-AFFIDAVIT"],
             "question_for_lawyer": "Is the notice in the right form?", "map_id": None}
    built.update(changes)
    return built


class UclrcdeBatchUI5Tests(unittest.TestCase):
    """Tests for instructions UI-5-01 to UI-5-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: BINDER = BOUND -> satchel")

    def setUp(self) -> None:
        """Make a temporary database with two made-up matters and documents. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ui5_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")
        core.init_uclrcde_db_and_register_matter(self.db, OTHER_MATTER, "Another made-up matter", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-LETTER", "Made-up letter", LETTER_TEXT, "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-AFFIDAVIT", "Made-up affidavit", AFFIDAVIT_TEXT, "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-PHOTO", "Made-up photo note", PHOTO_TEXT, "MADE_UP")
        core.ingest_and_lock_legal_source_document(self.db, OTHER_MATTER, "OTHER-DOC", "Other made-up document", "Other text.", "MADE_UP")
        self.config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _exhibits(self, pages: tuple = (5, 18, 30)) -> list:
        """Three made-up exhibits. Inputs: their page counts. Outputs: a list. Errors: none."""
        names = ("SYNTH-LETTER", "SYNTH-AFFIDAVIT", "SYNTH-PHOTO")
        return [{"exhibit_id": names[i], "title": f"Exhibit document {i + 1}", "pages": pages[i], "linked_point": 1 + i % 2} for i in range(3)]

    def _book(self, **changes) -> dict:
        """Record an issue table and build its exhibit book. Inputs: table changes. Outputs: the book. Errors: none."""
        review.record_issue_table(self.db, MATTER, _table(claimant=2, respondent=2, **changes), AT)
        return review.build_exhibit_book(self.db, MATTER, "ISSUE-1", self._exhibits(), {}, AT)

    def _binder_count(self) -> int:
        """Count the stored binders. Inputs: none. Outputs: a number. Errors: none."""
        with sqlite3.connect(self.db) as conn:
            return conn.execute("SELECT COUNT(*) FROM rv_binders").fetchone()[0]

    # ------------------------------------------------------------ UI-5-01

    def test_ui5_01_builds_a_short_focused_review(self) -> None:
        """The review holds the scope, the paragraph count and the notice on one short page. Inputs: none. Outputs: none. Errors: none."""
        blocks.record_block_map(self.db, MATTER, "SYNTH-AFFIDAVIT", "AFFIDAVIT")
        result = review.build_lawyer_review(self.db, MATTER, _questionnaire())
        text = result["text"]
        self.assertTrue(text.startswith(f"Lawyer review: Made-up matter ({MATTER})\nDealing with: A made-up rent notice.\nQuestion for you: Is the notice in the right form?\n"))
        self.assertIn("Documents in scope:", text)
        self.assertIn("Made-up letter (SYNTH-LETTER, SHA-256 ", text)
        self.assertIn("Made-up affidavit (SYNTH-AFFIDAVIT, SHA-256 ", text)
        self.assertIn("2 numbered paragraphs", text)
        self.assertEqual(text.count(core.LEGAL_INFORMATION_NOTICE), 1)
        self.assertTrue(text.rstrip("\n").endswith(core.LEGAL_INFORMATION_NOTICE))
        self.assertLessEqual(result["line_count"], 90)
        self.assertEqual(result["warnings"], [])
        self.assertEqual(len(result["text_sha256"]), 64)
        advising = review.build_lawyer_review(self.db, MATTER, _questionnaire(question_for_lawyer="You will win this, right?"))
        self.assertEqual(len(advising["warnings"]), 1)
        self.assertIn("You will win this, right?", advising["text"])

    def test_ui5_01_refuses_out_of_scope_documents(self) -> None:
        """Documents of another matter, too many documents and a bad level are refused. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^RV_BAD_QUESTIONNAIRE"):
            review.build_lawyer_review(self.db, MATTER, _questionnaire(doc_ids=["OTHER-DOC"]))
        with self.assertRaisesRegex(ValueError, "^RV_BAD_QUESTIONNAIRE"):
            review.build_lawyer_review(self.db, MATTER, _questionnaire(doc_ids=[f"SYNTH-{n}" for n in range(11)]))
        with self.assertRaisesRegex(ValueError, "^RV_BAD_QUESTIONNAIRE"):
            review.build_lawyer_review(self.db, MATTER, {"dealing_with": "x"})
        with self.assertRaisesRegex(ValueError, "level must be"):
            review.build_lawyer_review(self.db, MATTER, _questionnaire(), "GENIUS")
        with self.assertRaisesRegex(ValueError, "^PE_UNKNOWN_MAP"):
            review.build_lawyer_review(self.db, MATTER, _questionnaire(map_id="MAP-SYNTH-NONE"))
        with self.assertRaisesRegex(ValueError, "^RV_UNKNOWN_MATTER"):
            review.build_lawyer_review(self.db, "MATTER-SYNTH-9999", _questionnaire())

    # ------------------------------------------------------------ UI-5-02

    def test_ui5_02_pairs_both_sides_with_checked_refs(self) -> None:
        """Both sides sit side by side with offsets for the checked quote, and each call adds a version. Inputs: none. Outputs: none. Errors: none."""
        first = review.record_issue_table(self.db, MATTER, _table(), AT)
        self.assertEqual((first["issue_id"], first["version"], first["refs_checked"]), ("ISSUE-1", 1, 1))
        self.assertEqual(len(first["rows"]), 3)
        self.assertIsNone(first["rows"][2]["claimant"])
        self.assertEqual(first["rows"][2]["respondent"]["text"], "Respondent point 3.")
        ref = first["rows"][0]["claimant"]["refs"][0]
        self.assertEqual(LETTER_TEXT[ref["char_offset"]:ref["end_offset"]], QUOTE)
        second = review.record_issue_table(self.db, MATTER, _table(), AT)
        self.assertEqual(second["version"], 2)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM rv_issue_tables").fetchone()[0], 2)

    def test_ui5_02_refuses_unverified_refs(self) -> None:
        """A changed quote, another matter's document and bad shapes are refused and nothing is stored. Inputs: none. Outputs: none. Errors: none."""
        changed = _table()
        changed["claimant_points"][0]["refs"][0]["quote"] = "must pay 600 dollars"
        with self.assertRaisesRegex(ValueError, "^RV_UNVERIFIED_REF: claimant point 1 ref 1"):
            review.record_issue_table(self.db, MATTER, changed, AT)
        elsewhere = _table()
        elsewhere["respondent_points"][1]["refs"] = [{"doc_id": "OTHER-DOC", "quote": "Other text."}]
        with self.assertRaisesRegex(ValueError, "^RV_UNVERIFIED_REF: respondent point 2 ref 1"):
            review.record_issue_table(self.db, MATTER, elsewhere, AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_TABLE"):
            review.record_issue_table(self.db, MATTER, _table(claimant_points=[]), AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_TIME"):
            review.record_issue_table(self.db, MATTER, _table(), "2026-11-20")
        with self.assertRaisesRegex(ValueError, "^RV_UNKNOWN_MATTER"):
            review.record_issue_table(self.db, "MATTER-SYNTH-9999", _table(), AT)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM rv_issue_tables").fetchone()[0], 0)

    # ------------------------------------------------------------ UI-5-03

    def test_ui5_03_stamps_pages_and_bundles(self) -> None:
        """Exhibits get letters, page ranges, fingerprints and bundles. Inputs: none. Outputs: none. Errors: none."""
        book = self._book()
        self.assertEqual([e["stamp"] for e in book["exhibits"]], ["A", "B", "C"])
        self.assertEqual([e["page_range"] for e in book["exhibits"]], ["1 to 5", "6 to 23", "24 to 53"])
        self.assertEqual([b["stamps"] for b in book["bundles"]], [["A"], ["B"], ["C"]])
        self.assertEqual(book["warnings"], ["Exhibit C has 30 pages, more than 20; it is a bundle by itself."])
        with sqlite3.connect(self.db) as conn:
            for item in book["exhibits"]:
                stored = conn.execute("SELECT sha256 FROM source_documents WHERE doc_id = ?", (item["exhibit_id"],)).fetchone()[0]
                self.assertEqual(item["sha256"], stored)
        self.assertIn("Exhibit A (Page 1 to 5)", book["response_text"])
        packed = review.build_exhibit_book(self.db, MATTER, "ISSUE-1", self._exhibits((5, 6, 7)), {"max_pages_per_bundle": 12}, AT)
        self.assertEqual([b["stamps"] for b in packed["bundles"]], [["A", "B"], ["C"]])
        self.assertEqual(packed["warnings"], [])
        self.assertGreater(packed["book_id"], book["book_id"])

    def test_ui5_03_refuses_unpaired_or_unlocked(self) -> None:
        """Unequal lists, unlocked documents, zero pages and bad settings are refused. Inputs: none. Outputs: none. Errors: none."""
        review.record_issue_table(self.db, MATTER, _table("ISSUE-UNEVEN", claimant=2, respondent=3), AT)
        with self.assertRaisesRegex(ValueError, "^RV_UNPAIRED"):
            review.build_exhibit_book(self.db, MATTER, "ISSUE-UNEVEN", self._exhibits(), {}, AT)
        review.record_issue_table(self.db, MATTER, _table(claimant=2, respondent=2), AT)
        unlocked = self._exhibits()
        unlocked[0]["exhibit_id"] = "NOT-LOCKED"
        with self.assertRaisesRegex(ValueError, "^RV_UNKNOWN_DOC"):
            review.build_exhibit_book(self.db, MATTER, "ISSUE-1", unlocked, {}, AT)
        elsewhere = self._exhibits()
        elsewhere[0]["exhibit_id"] = "OTHER-DOC"
        with self.assertRaisesRegex(ValueError, "^RV_UNKNOWN_DOC"):
            review.build_exhibit_book(self.db, MATTER, "ISSUE-1", elsewhere, {}, AT)
        with self.assertRaisesRegex(ValueError, "above zero"):
            review.build_exhibit_book(self.db, MATTER, "ISSUE-1", self._exhibits((0, 5, 5)), {}, AT)
        with self.assertRaisesRegex(ValueError, "^RV_UNKNOWN_ISSUE"):
            review.build_exhibit_book(self.db, MATTER, "ISSUE-NONE", self._exhibits(), {}, AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_SETTINGS"):
            review.build_exhibit_book(self.db, MATTER, "ISSUE-1", self._exhibits(), {"max_pages_per_bundle": 501}, AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_SETTINGS"):
            review.build_exhibit_book(self.db, MATTER, "ISSUE-1", self._exhibits(), {"pages": 5}, AT)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM rv_exhibit_books").fetchone()[0], 0)

    # ------------------------------------------------------------ UI-5-04

    def test_ui5_04_binds_parts_with_a_manifest(self) -> None:
        """The binder has eight parts, a manifest and a stable fingerprint, and redaction leaves the receipts alone. Inputs: none. Outputs: none. Errors: none."""
        self._book()
        core.add_and_list_legal_docket_events(self.db, MATTER, "2026-01-06", "LETTER", "Call person@example.com or 604-555-0100", "SYNTH-LETTER")
        first = review.build_case_binder(self.db, MATTER, "ISSUE-1", {}, AT)
        self.assertEqual([p["part"] for p in first["parts"]], ["Matter", "Timeline", "Exhibit index", "Point-by-point response",
                                                               "Issue table", "Quote receipts", "Service", "Lawyer brief"])
        self.assertEqual(len(first["manifest"]), 8)
        self.assertTrue(all(len(item["sha256"]) == 64 for item in first["manifest"]))
        self.assertEqual(first["file_name"], f"{MATTER}-binder.txt")
        second = review.build_case_binder(self.db, MATTER, "ISSUE-1", {}, AT)
        self.assertEqual(first["binder_sha256"], second["binder_sha256"])
        self.assertIn("person@example.com", first["parts"][1]["text"])
        hidden = review.build_case_binder(self.db, MATTER, "ISSUE-1", {"redact": True}, AT)
        self.assertEqual(hidden["redactions"]["Timeline"], 2)
        self.assertEqual(hidden["parts"][1]["text"].count("[REDACTED]"), 2)
        for part in hidden["parts"]:
            if part["part"] != "Quote receipts":
                self.assertNotIn("person@example.com", part["text"])
                self.assertNotIn("604-555-0100", part["text"])
        self.assertEqual(hidden["parts"][5], first["parts"][5])
        self.assertIn(QUOTE, hidden["parts"][5]["text"])
        self.assertNotEqual(hidden["binder_sha256"], first["binder_sha256"])
        self.assertEqual(self._binder_count(), 3)

    def test_ui5_04_refuses_when_a_quote_no_longer_matches(self) -> None:
        """A changed document stops the binder; a missing book and bad settings are refused. Inputs: none. Outputs: none. Errors: none."""
        review.record_issue_table(self.db, MATTER, _table(claimant=2, respondent=2), AT)
        with self.assertRaisesRegex(ValueError, "^RV_NO_EXHIBIT_BOOK"):
            review.build_case_binder(self.db, MATTER, "ISSUE-1", {}, AT)
        review.build_exhibit_book(self.db, MATTER, "ISSUE-1", self._exhibits(), {}, AT)
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE source_documents SET raw_text = ? WHERE doc_id = 'SYNTH-LETTER'", (LETTER_TEXT.replace("500", "900"),))
        with self.assertRaisesRegex(ValueError, "^RV_UNVERIFIED_REF"):
            review.build_case_binder(self.db, MATTER, "ISSUE-1", {}, AT)
        self.assertEqual(self._binder_count(), 0)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_SETTINGS"):
            review.build_case_binder(self.db, MATTER, "ISSUE-1", {"redact": "yes"}, AT)
        with self.assertRaisesRegex(ValueError, "^RV_UNKNOWN_ISSUE"):
            review.build_case_binder(self.db, MATTER, "ISSUE-NONE", {}, AT)

    # ------------------------------------------------------------ UI-5-05

    def _big_matter(self) -> None:
        """Make a matter with four documents of 4,000 characters (1,000 tokens each). Inputs: none. Outputs: none. Errors: none."""
        core.init_uclrcde_db_and_register_matter(self.db, BIG_MATTER, "Big made-up matter", "BC", "Small Claims", "APPLICANT")
        for number in range(1, 5):
            core.ingest_and_lock_legal_source_document(self.db, BIG_MATTER, f"D{number}", f"Document {number}", f"D{number} " + "x" * 3997, "MADE_UP")

    def test_ui5_05_reads_all_when_small_and_linked_when_large(self) -> None:
        """A small case is read whole; a big one is read through the marks and links. Inputs: none. Outputs: none. Errors: none."""
        small = review.decide_reading_scope(self.db, MATTER, ["SYNTH-LETTER"], {})
        self.assertEqual(small["decision"], "READ_ALL")
        self.assertEqual(len(small["read"]), 3)
        self.assertEqual(small["limit_tokens"], 30000)
        self.assertIs(small["ai_used"], False)
        self._big_matter()
        review.record_importance(self.db, BIG_MATTER, "D1", _mark(refers_to=["D2"]), AT)
        review.record_importance(self.db, BIG_MATTER, "D3", _mark("HIGH"), AT)
        review.record_importance(self.db, BIG_MATTER, "D4", _mark(finished=True), AT)
        big = review.decide_reading_scope(self.db, BIG_MATTER, ["D1"], {"model_total_tokens": 100000})
        self.assertEqual((big["decision"], big["limit_tokens"], big["total_tokens"]), ("READ_LINKED", 3000, 4000))
        self.assertEqual([item["doc_id"] for item in big["read"]], ["D1", "D2", "D3"])
        self.assertEqual(big["left_out"], [{"doc_id": "D4", "why": "marked finished"}])
        self.assertEqual(big["line"], "The case is 4,000 tokens, over the 3,000 limit, so read the 3 linked documents and the notes first.")
        review.record_importance(self.db, BIG_MATTER, "D4", _mark(), AT)
        tighter = review.decide_reading_scope(self.db, BIG_MATTER, ["D1"], {"model_total_tokens": 100000, "full_read_basis_points": 200})
        self.assertEqual([item["doc_id"] for item in tighter["read"]], ["D1", "D2"])
        self.assertIn({"doc_id": "D3", "why": "over the limit"}, tighter["left_out"])

    def test_ui5_05_screen_plugs_in(self) -> None:
        """The review screen shows as built in the side panel and answers its addresses. Inputs: none. Outputs: none. Errors: none."""
        handlers = ui.build_screen_handlers()
        self.assertIn("review", handlers)
        self.assertEqual(next(s for s in ui.SCREEN_PLAN if s["screen_id"] == "review")["tab"], "side")
        self.assertEqual(ui.check_legal_ui_files(str(UI_FOLDER))["status"], "PASS")
        self.assertTrue((UI_FOLDER / "screen_review.js").is_file())

        def call(method: str, path: str, body: dict | None = None) -> dict:
            """Send one request through the legal server's own handler. Inputs: a method, a path and a body. Outputs: the reply. Errors: none."""
            headers = {"Host": "127.0.0.1:8530"}
            data = b""
            if body is not None:
                headers.update({"Origin": "http://127.0.0.1:8530", "Content-Type": "application/json"})
                data = json.dumps(body).encode("utf-8")
            return ui.handle_legal_request(self.config, {"method": method, "path": path, "headers": headers, "body": data, "client_ip": "127.0.0.1"}, handlers)

        screens = json.loads(call("GET", "/api/legal/screens")["body"])["screens"]
        self.assertTrue(next(s for s in screens if s["screen_id"] == "review")["built"])
        made = call("POST", "/api/legal/review/lawyer", {"case_id": MATTER, "questionnaire": _questionnaire(), "level": "BEGINNER"})
        self.assertEqual(made["http_status"], 200)
        table = call("POST", "/api/legal/review/issue", {"case_id": MATTER, "table": _table(claimant=2, respondent=2), "at": AT})
        self.assertEqual(table["http_status"], 200)
        book = call("POST", "/api/legal/review/exhibits", {"case_id": MATTER, "issue_id": "ISSUE-1", "exhibits": self._exhibits(), "settings": {}, "at": AT})
        self.assertEqual(book["http_status"], 200)
        binder = call("POST", "/api/legal/review/binder", {"case_id": MATTER, "issue_id": "ISSUE-1", "settings": {}, "at": AT})
        self.assertEqual(json.loads(binder["body"])["file_name"], f"{MATTER}-binder.txt")
        marked = call("POST", "/api/legal/review/importance", {"case_id": MATTER, "doc_id": "SYNTH-LETTER", "mark": _mark("HIGH"), "at": AT})
        self.assertEqual(marked["http_status"], 200)
        scoped = call("POST", "/api/legal/review/scope", {"case_id": MATTER, "focus_doc_ids": ["SYNTH-LETTER"], "settings": {}})
        self.assertEqual(json.loads(scoped["body"])["decision"], "READ_ALL")
        listed = json.loads(call("GET", f"/api/legal/review/documents?case_id={MATTER}")["body"])["documents"]
        self.assertEqual([d["doc_id"] for d in listed], ["SYNTH-AFFIDAVIT", "SYNTH-LETTER", "SYNTH-PHOTO"])
        self.assertEqual(next(d for d in listed if d["doc_id"] == "SYNTH-LETTER")["mark"]["importance"], "HIGH")
        self.assertEqual(call("POST", "/api/legal/review/nothing", {})["http_status"], 404)
        self.assertEqual(call("GET", "/api/legal/review/binder")["http_status"], 405)
        self.assertEqual(call("POST", "/api/legal/review/binder", {"case_id": MATTER})["http_status"], 400)

    def test_ui5_05_refuses_bad_marks_and_focus(self) -> None:
        """Bad marks, bad focus lists and bad settings are refused and nothing is kept. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^RV_BAD_MARK"):
            review.record_importance(self.db, MATTER, "SYNTH-LETTER", _mark(passage={"doc_id": "SYNTH-LETTER", "quote": "must pay 600 dollars"}), AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_MARK"):
            review.record_importance(self.db, MATTER, "SYNTH-LETTER", _mark(refers_to=["OTHER-DOC"]), AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_MARK"):
            review.record_importance(self.db, MATTER, "SYNTH-LETTER", _mark("URGENT"), AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_MARK"):
            review.record_importance(self.db, MATTER, "OTHER-DOC", _mark(), AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_MARK"):
            review.record_importance(self.db, MATTER, "SYNTH-LETTER", {"importance": "HIGH"}, AT)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_TIME"):
            review.record_importance(self.db, MATTER, "SYNTH-LETTER", _mark(), "now")
        kept = review.record_importance(self.db, MATTER, "SYNTH-LETTER", _mark(passage={"doc_id": "SYNTH-LETTER", "quote": QUOTE}), AT)
        self.assertEqual(kept["mark"]["passage"]["quote"], QUOTE)
        with self.assertRaisesRegex(ValueError, "^RV_BAD_FOCUS"):
            review.decide_reading_scope(self.db, MATTER, [f"SYNTH-{n}" for n in range(11)], {})
        with self.assertRaisesRegex(ValueError, "^RV_BAD_FOCUS"):
            review.decide_reading_scope(self.db, MATTER, [], {})
        with self.assertRaisesRegex(ValueError, "^RV_BAD_FOCUS"):
            review.decide_reading_scope(self.db, MATTER, ["OTHER-DOC"], {})
        with self.assertRaisesRegex(ValueError, "^RV_BAD_SETTINGS"):
            review.decide_reading_scope(self.db, MATTER, ["SYNTH-LETTER"], {"model_total_tokens": 999})
        with self.assertRaisesRegex(ValueError, "^RV_BAD_SETTINGS"):
            review.decide_reading_scope(self.db, MATTER, ["SYNTH-LETTER"], {"full_read_basis_points": 5001})
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM rv_importance").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
