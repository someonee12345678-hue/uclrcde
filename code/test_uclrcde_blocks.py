"""Synthetic offline tests for text blocks, page numbers and exhibit labels (Batch LS-L).

Made-up matters and documents only, in temporary folders. No network.
Run from code/ with python3 test_uclrcde_blocks.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_blocks as blocks
import uclrcde_core as core

MATTER = "MATTER-SYNTH-0001"
AFFIDAVIT = (
    "AFFIDAVIT\n\n"
    "1. I am Jane Roe and I live in Synthville.\n\n"
    '2. My made-up lease is attached as Exhibit "A".\n'
    "(a) It was signed in 2026.\n\n"
    "SWORN BEFORE ME at Synthville on 2026-01-05.\n\n"
    "1\f"
    'This is Exhibit "A" referred to in the affidavit of Jane Roe\n\n'
    "2\f"
    "Some more made-up text without a number."
)
FORM_2 = "Part 1\n\n1. First part text.\n\n1\fPart 3\n\n2. Third part text.\n\n2"


def _with_page_three_number() -> str:
    """The made-up affidavit with page 3 numbered. Inputs: none. Outputs: text. Errors: none."""
    return AFFIDAVIT + "\n\n3"


class UclrcdeBatchLSLTests(unittest.TestCase):
    """Tests for instructions LS-L-01 to LS-L-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: BLOCKS = MAPPED -> mosaic")

    def setUp(self) -> None:
        """Make a temporary database with the made-up matter. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsl_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _lock(self, doc_id: str, text: str) -> None:
        """Lock a made-up document. Inputs: an id and text. Outputs: none. Errors: none."""
        core.ingest_and_lock_legal_source_document(self.db, MATTER, doc_id, "Made-up " + doc_id, text, "MADE_UP")

    def _map(self, doc_id: str, text: str, kind: str) -> str:
        """Lock and map a document. Inputs: an id, text and a kind. Outputs: the map id. Errors: none."""
        self._lock(doc_id, text)
        return blocks.record_block_map(self.db, MATTER, doc_id, kind)["map_id"]

    # ------------------------------------------------------------ LS-L-01

    def test_lsl_01_splits_a_made_up_affidavit(self) -> None:
        """A made-up affidavit is cut into the right blocks. Inputs: none. Outputs: none. Errors: none."""
        result = blocks.split_document_blocks(AFFIDAVIT)
        kinds = [b["kind"] for b in result["blocks"]]
        self.assertEqual(kinds, ["HEADING", "PARAGRAPH", "PARAGRAPH", "SUBPARAGRAPH", "JURAT", "PAGE_NUMBER",
                                 "EXHIBIT_STAMP", "PAGE_NUMBER", "OTHER"])
        self.assertEqual([b["block_id"] for b in result["blocks"]][:2], ["B001", "B002"])
        self.assertEqual([r["label"] for r in result["exhibit_refs"]], ["A"])
        self.assertEqual(result["exhibit_refs"][0]["block_id"], "B003")
        self.assertEqual(next(b for b in result["blocks"] if b["kind"] == "EXHIBIT_STAMP")["label"], "A")
        self.assertEqual([p["status"] for p in result["pages"]], ["OK", "OK", "NO_NUMBER"])
        self.assertEqual(result["page_lines"], ["Page 3 has no page number. Add one at the bottom right."])
        for block in result["blocks"]:
            self.assertEqual(AFFIDAVIT[block["start"]:block["end"]], block["text"])
        self.assertEqual([b["label"] for b in result["blocks"] if b["kind"] == "PARAGRAPH"], ["1", "2"])
        self.assertEqual(next(b for b in result["blocks"] if b["kind"] == "SUBPARAGRAPH")["label"], "a")

    def test_lsl_01_rejects_bad_text_and_flags_wrong_numbers(self) -> None:
        """Bad text is refused and a wrong page number is reported. Inputs: none. Outputs: none. Errors: none."""
        for bad in (b"bytes", "", "x" * 2_000_001):
            with self.assertRaisesRegex(ValueError, "^BL_BAD_TEXT"):
                blocks.split_document_blocks(bad)
        result = blocks.split_document_blocks("1. First.\n\n1\f2. Second.\n\n3")
        self.assertEqual([p["status"] for p in result["pages"]], ["OK", "WRONG_NUMBER"])
        self.assertEqual(result["page_lines"], ["Page 2 is numbered 3."])
        forms = blocks.split_document_blocks("1. A.\n\nPage 1 of 2\f2. B.\n\n- 2 -")
        self.assertEqual([p["printed_number"] for p in forms["pages"]], [1, 2])

    # ------------------------------------------------------------ LS-L-02

    def test_lsl_02_maps_a_locked_document_once(self) -> None:
        """A locked document is mapped once. Inputs: none. Outputs: none. Errors: none."""
        self._lock("SYNTH-AFF-1", AFFIDAVIT)
        first = blocks.record_block_map(self.db, MATTER, "SYNTH-AFF-1", "AFFIDAVIT")
        self.assertEqual(first["status"], "RECORDED")
        self.assertEqual(first["block_count"], len(blocks.split_document_blocks(AFFIDAVIT)["blocks"]))
        self.assertEqual(first["review_line"], "NOT CHECKED: no person has reviewed this block map.")
        self.assertEqual(first["kinds"]["PARAGRAPH"], 2)
        self.assertTrue(first["map_id"].startswith("SYNTH-AFF-1:") and first["map_id"].endswith(":AFFIDAVIT"))
        self.assertEqual(blocks.record_block_map(self.db, MATTER, "SYNTH-AFF-1", "AFFIDAVIT")["status"], "ALREADY_RECORDED")
        listed = blocks.list_blocks(self.db, first["map_id"], "PARAGRAPH")
        self.assertEqual([b["label"] for b in listed["blocks"]], ["1", "2"])
        self.assertEqual(listed["form_kind"], "AFFIDAVIT")
        self.assertEqual(len(blocks.list_blocks(self.db, first["map_id"])["blocks"]), first["block_count"])

    def test_lsl_02_refuses_unknown_or_tampered_documents(self) -> None:
        """Unknown, tampered and badly kinded documents are refused. Inputs: none. Outputs: none. Errors: none."""
        self._lock("SYNTH-AFF-1", AFFIDAVIT)
        with self.assertRaisesRegex(ValueError, "^BL_UNKNOWN_DOC"):
            blocks.record_block_map(self.db, MATTER, "SYNTH-NONE", "AFFIDAVIT")
        with self.assertRaisesRegex(ValueError, "^BL_UNKNOWN_DOC"):
            blocks.record_block_map(self.db, "MATTER-SYNTH-0002", "SYNTH-AFF-1", "AFFIDAVIT")
        with self.assertRaisesRegex(ValueError, "^BL_BAD_KIND"):
            blocks.record_block_map(self.db, MATTER, "SYNTH-AFF-1", "LETTER")
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE source_documents SET raw_text = raw_text || ' changed' WHERE doc_id = 'SYNTH-AFF-1'")
        with self.assertRaisesRegex(ValueError, "^BL_TAMPERED"):
            blocks.record_block_map(self.db, MATTER, "SYNTH-AFF-1", "AFFIDAVIT")
        with self.assertRaisesRegex(ValueError, "^BL_UNKNOWN_MAP"):
            blocks.list_blocks(self.db, "SYNTH-NONE:000000000000:OTHER")
        with self.assertRaisesRegex(ValueError, "^BL_BAD_KIND"):
            blocks.list_blocks(self.db, "x", "LETTER")

    # ------------------------------------------------------------ LS-L-03

    def test_lsl_03_checks_affidavit_and_form_2(self) -> None:
        """Affidavit and Form 2 structure problems are found. Inputs: none. Outputs: none. Errors: none."""
        good = self._map("SYNTH-AFF-OK", _with_page_three_number(), "AFFIDAVIT")
        checked = blocks.check_block_map(self.db, good)
        self.assertEqual((checked["status"], checked["problems"]), ("OK", []))
        self.assertIn("information", checked["notice"].lower())
        bad_text = _with_page_three_number().replace('attached as Exhibit "A".', 'attached as Exhibit "A" and Exhibit B.')
        problems = blocks.check_block_map(self.db, self._map("SYNTH-AFF-BAD", bad_text, "AFFIDAVIT"))
        self.assertEqual(problems["status"], "PROBLEMS")
        self.assertEqual([p["code"] for p in problems["problems"]], ["REF_WITHOUT_STAMP"])
        self.assertEqual(problems["problems"][0]["block_id"], "B003")
        unnumbered = blocks.check_block_map(self.db, self._map("SYNTH-AFF-GAP", AFFIDAVIT.replace("2. My", "4. My"), "AFFIDAVIT"))
        self.assertEqual(sorted(p["code"] for p in unnumbered["problems"]), ["PAGE_NUMBER", "PARA_GAP"])
        no_jurat = AFFIDAVIT.replace("SWORN BEFORE ME at Synthville on 2026-01-05.", "Signed at Synthville.")
        codes = [p["code"] for p in blocks.check_block_map(self.db, self._map("SYNTH-AFF-NOJ", no_jurat, "AFFIDAVIT"))["problems"]]
        self.assertIn("NO_JURAT", codes)
        stamps = ('1. See Exhibit B and Exhibit A.\n\nSWORN BEFORE ME at Synthville.\n\n1\f'
                  'This is Exhibit B referred to in the affidavit\n\n2\fThis is Exhibit A referred to in the affidavit\n\n3\fExtra\n\n4')
        order = blocks.check_block_map(self.db, self._map("SYNTH-AFF-ORD", stamps, "AFFIDAVIT"))
        self.assertEqual([p["code"] for p in order["problems"]], ["STAMP_ORDER"])
        unreferenced = '1. Nothing is mentioned.\n\nSWORN BEFORE ME at Synthville.\n\n1\fThis is Exhibit A referred to\n\n2'
        self.assertEqual([p["code"] for p in blocks.check_block_map(self.db, self._map("SYNTH-AFF-NR", unreferenced, "AFFIDAVIT"))["problems"]],
                         ["STAMP_NOT_REFERENCED"])
        form = self._map("SYNTH-FORM-2", FORM_2, "FORM_2")
        missing = blocks.check_block_map(self.db, form, ["Part 1", "Part 2", "Part 3"])
        self.assertEqual([(p["code"], p["line"]) for p in missing["problems"]],
                         [("MISSING_PART", 'The form has no part headed "Part 2".')])
        swapped = blocks.check_block_map(self.db, form, ["Part 3", "Part 1"])
        self.assertEqual([p["code"] for p in swapped["problems"]], ["PART_ORDER"])
        self.assertEqual(blocks.check_block_map(self.db, form, ["Part 1", "Part 3"])["status"], "OK")
        other = self._map("SYNTH-OTHER", "1. One.\n\n1\f3. Three.\n\n2", "OTHER")
        self.assertEqual([p["code"] for p in blocks.check_block_map(self.db, other)["problems"]], ["PARA_GAP"])
        repeat = self._map("SYNTH-REPEAT", "1. One.\n\n2. Two.\n\n2. Two again.\n\n1", "OTHER")
        self.assertEqual([p["code"] for p in blocks.check_block_map(self.db, repeat)["problems"]], ["PARA_REPEAT"])

    def test_lsl_03_rejects_bad_outline(self) -> None:
        """Bad outlines and unknown maps are refused. Inputs: none. Outputs: none. Errors: none."""
        form = self._map("SYNTH-FORM-2", FORM_2, "FORM_2")
        with self.assertRaisesRegex(ValueError, "^BL_BAD_OUTLINE"):
            blocks.check_block_map(self.db, form)
        with self.assertRaisesRegex(ValueError, "^BL_BAD_OUTLINE"):
            blocks.check_block_map(self.db, form, [f"Part {n}" for n in range(1, 22)])
        with self.assertRaisesRegex(ValueError, "^BL_BAD_OUTLINE"):
            blocks.check_block_map(self.db, form, [""])
        other = self._map("SYNTH-OTHER", "1. One.\n\n1", "OTHER")
        with self.assertRaisesRegex(ValueError, "^BL_BAD_OUTLINE"):
            blocks.check_block_map(self.db, other, ["Part 1"])
        with self.assertRaisesRegex(ValueError, "^BL_UNKNOWN_MAP"):
            blocks.check_block_map(self.db, "SYNTH-NONE:000000000000:OTHER")

    # ------------------------------------------------------------ LS-L-04

    def test_lsl_04_finds_labels_and_lines_for_a_person(self) -> None:
        """Labels are found and uncertain lines go to a person. Inputs: none. Outputs: none. Errors: none."""
        pages = [
            {"page_index": 1, "lines": [{"text": "1. Made-up first paragraph.", "confidence": 0.95, "kind": "TEXT"},
                                         {"text": "1", "confidence": 0.99, "kind": "TEXT"}]},
            {"page_index": 2, "lines": [{"text": 'This is Exhibit "C" referred to', "confidence": 0.9, "kind": "TEXT"},
                                         {"text": "RECEIVED", "confidence": 0.9, "kind": "STAMP"},
                                         {"text": "2", "confidence": 0.99, "kind": "TEXT"}]},
            {"page_index": 3, "lines": [{"text": "Blurry made-up words", "confidence": 0.42, "kind": "TEXT"}]},
        ]
        result = blocks.check_scanned_pages(pages, {})
        self.assertEqual(result["labels"], [{"label": "C", "page_index": 2, "line_no": 1}])
        self.assertEqual([(n["page_index"], n["line_no"]) for n in result["needs_a_person"]], [(2, 2), (3, 1)])
        self.assertEqual(result["needs_a_person"][0]["reason"], "stamp: check it by eye")
        self.assertEqual(result["needs_a_person"][1]["reason"], "low confidence 0.42")
        self.assertEqual([p["status"] for p in result["pages"]], ["OK", "OK", "NO_NUMBER"])
        self.assertEqual(result["page_lines"], ["Page 3 has no page number. Add one at the bottom right."])
        self.assertEqual(result["text"].count("\f"), 2)
        self.assertEqual(result["engine"], "none: this checker reads any engine's lines")
        self.assertFalse(result["ai_used"])
        extra = blocks.check_scanned_pages([{"page_index": 1, "lines": [
            {"text": "Signed by hand", "confidence": None, "kind": "HANDWRITING"}]}, {"page_index": 2, "lines": []}], {"min_confidence": 0.5})
        self.assertEqual([n["reason"] for n in extra["needs_a_person"]],
                         ["confidence not given; handwriting: check it by eye", "no text on this page"])

    def test_lsl_04_rejects_bad_page_lists(self) -> None:
        """Bad page lists and settings are refused. Inputs: none. Outputs: none. Errors: none."""
        def page(index: int, confidence: object = 0.9, kind: str = "TEXT") -> dict:
            """A made-up page. Inputs: an index, a confidence and a kind. Outputs: a page. Errors: none."""
            return {"page_index": index, "lines": [{"text": "Made-up line", "confidence": confidence, "kind": kind}]}
        for bad in ([page(1), page(3)], [page(1), page(1)], [page(1, 1.5)], [page(1, kind="BARCODE")], [page(1, True)],
                    [{"page_index": 1}], "pages", [page(1)] * 0 + [page(n) for n in range(1, 2002)]):
            with self.assertRaisesRegex(ValueError, "^BL_BAD_PAGES"):
                blocks.check_scanned_pages(bad, {})
        for bad_settings in ({"min_confidence": 0.2}, {"min_confidence": 1}, {"min_confidence": True}, {"other": 1}, "x"):
            with self.assertRaisesRegex(ValueError, "^BL_BAD_SETTINGS"):
                blocks.check_scanned_pages([page(1)], bad_settings)

    # ------------------------------------------------------------ LS-L-05

    def test_lsl_05_review_changes_only_the_label(self) -> None:
        """A review changes the label and nothing else. Inputs: none. Outputs: none. Errors: none."""
        map_id = self._map("SYNTH-AFF-1", AFFIDAVIT, "AFFIDAVIT")
        before = blocks.list_blocks(self.db, map_id)
        self.assertEqual(before["review_line"], "NOT CHECKED: no person has reviewed this block map.")
        confirmed = {"reviewed_by": "JR", "reviewed_on": "2026-11-20", "decision": "CONFIRMED", "note": ""}
        first = blocks.record_block_review(self.db, map_id, confirmed)
        self.assertEqual(first["status"], "RECORDED")
        after = blocks.list_blocks(self.db, map_id)
        self.assertEqual(after["review_line"], "Reviewed by JR on 2026-11-20: confirmed.")
        self.assertEqual(after["blocks"], before["blocks"])
        self.assertEqual(blocks.record_block_review(self.db, map_id, confirmed)["review_id"], first["review_id"])
        self.assertEqual(blocks.record_block_review(self.db, map_id, confirmed)["status"], "ALREADY_RECORDED")
        later = {"reviewed_by": "KM", "reviewed_on": "2026-11-21", "decision": "CORRECTIONS_NEEDED", "note": "Paragraph 2 is cut off."}
        blocks.record_block_review(self.db, map_id, later)
        self.assertEqual(blocks.list_blocks(self.db, map_id)["review_line"],
                         "Reviewed by KM on 2026-11-21: corrections needed: Paragraph 2 is cut off.")
        reviews = blocks.get_block_review(self.db, map_id)
        self.assertEqual([r["reviewed_by"] for r in reviews["reviews"]], ["JR", "KM"])
        self.assertEqual(blocks.check_block_map(self.db, map_id)["review_line"], reviews["review_line"])
        self.assertEqual(blocks.get_block_review(self.db, self._map("SYNTH-OTHER", "1. One.\n\n1", "OTHER"))["reviews"], [])

    def test_lsl_05_rejects_bad_reviews(self) -> None:
        """Bad reviews and unknown maps are refused. Inputs: none. Outputs: none. Errors: none."""
        map_id = self._map("SYNTH-AFF-1", AFFIDAVIT, "AFFIDAVIT")
        good = {"reviewed_by": "JR", "reviewed_on": "2026-11-20", "decision": "CONFIRMED", "note": ""}
        for changes in ({"reviewed_by": "J1"}, {"decision": "OK"}, {"reviewed_on": "2026-13-01"}, {"note": "x" * 501}, {"reviewed_by": "ABCDEFGHI"}):
            with self.assertRaisesRegex(ValueError, "^BL_BAD_REVIEW"):
                blocks.record_block_review(self.db, map_id, dict(good, **changes))
        with self.assertRaisesRegex(ValueError, "^BL_BAD_REVIEW"):
            blocks.record_block_review(self.db, map_id, {"reviewed_by": "JR"})
        with self.assertRaisesRegex(ValueError, "^BL_UNKNOWN_MAP"):
            blocks.record_block_review(self.db, "SYNTH-NONE:000000000000:OTHER", good)
        with self.assertRaisesRegex(ValueError, "^BL_UNKNOWN_MAP"):
            blocks.get_block_review(self.db, "SYNTH-NONE:000000000000:OTHER")


if __name__ == "__main__":
    unittest.main(verbosity=2)
