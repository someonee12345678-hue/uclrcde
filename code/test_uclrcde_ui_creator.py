"""Synthetic offline tests for the document creator screen (Batch UI-2).

Made-up matters, documents and answers only, in temporary folders. No network.
Run from code/ with python3 test_uclrcde_ui_creator.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_ui as ui
import uclrcde_ui_creator as creator

UI_FOLDER = Path(__file__).resolve().parents[1] / "ui"
MATTER = "MATTER-SYNTH-0001"
NOTICE_TEXT = "The tenant must pay 500 dollars on the first day of each month."
AT = "2026-11-20T09:00:00-08:00"
H1_LINES = ["The made-up notice was sent on 2026-01-05.", "A reply was due a week later."]
QUOTE_OK = "SYNTH-NOTICE: must pay 500 dollars"
QUOTE_BAD = "SYNTH-NOTICE: must pay 600 dollars"


def _set_json(**changes) -> str:
    """The default question set as JSON text. Inputs: changes. Outputs: JSON text. Errors: none."""
    built = copy.deepcopy(creator.DEFAULT_QUESTION_SET)
    built.update(changes)
    return json.dumps(built)


def _full_answers(**changes) -> dict:
    """Made-up answers to every default question. Inputs: changes. Outputs: a dict. Errors: none."""
    built = {"H1": list(H1_LINES), "H2": "2026-01-12", "C1": "The made-up notice dated 2026-01-05, received that week.",
             "C2": "I disagree with the third paragraph of the notice.", "R1": "An order that the made-up notice is set aside.",
             "S1": [QUOTE_OK, QUOTE_BAD], "R2": "NO", "S2": "NO"}
    built.update(changes)
    return built


class UclrcdeBatchUI2Tests(unittest.TestCase):
    """Tests for instructions UI-2-01 to UI-2-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: DRAFT = COMPLETE -> quill")

    def setUp(self) -> None:
        """Make a temporary database with the made-up matter and locked document. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ui2_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "SYNTH-NOTICE", "Made-up notice", NOTICE_TEXT, "MADE_UP")
        self.loaded = creator.load_question_set(_set_json())

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _pick_all(self) -> dict:
        """Pick every preset question. Inputs: none. Outputs: the pick. Errors: none."""
        ids = [q["question_id"] for s in self.loaded["sections"] for q in s["questions"]]
        return creator.pick_questions(self.loaded, ids, [])

    def _complete_draft(self, **changes) -> dict:
        """Record a complete draft. Inputs: answer changes. Outputs: the result. Errors: none."""
        return creator.record_creator_draft(self.db, MATTER, self._pick_all(), _full_answers(**changes), AT)

    # ------------------------------------------------------------ UI-2-01

    def test_ui2_01_default_set_and_picking(self) -> None:
        """The default set loads and picks keep order. Inputs: none. Outputs: none. Errors: none."""
        self.assertEqual(len(self.loaded["sections"]), 4)
        self.assertEqual(sum(len(s["questions"]) for s in self.loaded["sections"]), 8)
        self.assertEqual(self.loaded["set_id"], "general-response")
        picked = creator.pick_questions(self.loaded, ["S1", "H1", "C1", "R1"], ["What did the clerk say on the phone?"])
        self.assertEqual(picked["question_count"], 5)
        order = [q["question_id"] for s in picked["sections"] for q in s["questions"]]
        self.assertEqual(order, ["H1", "C1", "R1", "S1", "OWN1"])
        self.assertEqual(picked["sections"][-1]["heading"], "Your own questions")
        self.assertEqual(picked["review_line"], "NOT CHECKED: no person has reviewed this question set.")
        self.assertTrue(all(s["meaning"] for s in picked["sections"]))
        reviewed = creator.load_question_set(_set_json(reviewed_by="REVIEWER"))
        self.assertEqual(creator.pick_questions(reviewed, ["H1"], [])["review_line"], "Reviewed by REVIEWER.")

    def test_ui2_01_refuses_bad_sets_and_picks(self) -> None:
        """Bad sets and picks are refused. Inputs: none. Outputs: none. Errors: none."""
        many = copy.deepcopy(creator.DEFAULT_QUESTION_SET)
        many["sections"][0]["questions"] += [
            {"question_id": "X1", "text": "One more?", "required": False, "answer": "TEXT"},
            {"question_id": "X2", "text": "Another?", "required": False, "answer": "TEXT"},
            {"question_id": "X3", "text": "A last one?", "required": False, "answer": "TEXT"}]
        with self.assertRaisesRegex(ValueError, "^DC_BAD_SET"):
            creator.load_question_set(json.dumps(many))
        repeated = copy.deepcopy(creator.DEFAULT_QUESTION_SET)
        repeated["sections"][1]["questions"][0]["question_id"] = "H1"
        with self.assertRaisesRegex(ValueError, "^DC_BAD_SET"):
            creator.load_question_set(json.dumps(repeated))
        with self.assertRaisesRegex(ValueError, "^DC_BAD_SET"):
            creator.load_question_set("not json")
        with self.assertRaisesRegex(ValueError, "^DC_BAD_SET"):
            creator.load_question_set(_set_json(written_on="2026-13-01"))
        advice = copy.deepcopy(creator.DEFAULT_QUESTION_SET)
        advice["sections"][0]["meaning"] = "You should file now."
        with self.assertRaisesRegex(ValueError, "^DC_NOT_CLERK"):
            creator.load_question_set(json.dumps(advice))
        with self.assertRaisesRegex(ValueError, "^DC_BAD_PICK"):
            creator.pick_questions(self.loaded, ["Z9"], [])
        with self.assertRaisesRegex(ValueError, "^DC_BAD_PICK"):
            creator.pick_questions(self.loaded, [], [])
        with self.assertRaisesRegex(ValueError, "^DC_BAD_PICK"):
            creator.pick_questions(self.loaded, ["H1"], [f"Question number {n}?" for n in range(11)])
        with self.assertRaisesRegex(ValueError, "^DC_BAD_PICK"):
            creator.pick_questions(self.loaded, ["H1"], ["   "])
        with self.assertRaisesRegex(ValueError, "^DC_NOT_CLERK"):
            creator.pick_questions(self.loaded, ["H1"], ["You should file now."])

    # ------------------------------------------------------------ UI-2-02

    def test_ui2_02_keeps_versions_and_reports_missing(self) -> None:
        """Versions are kept and missing answers are named. Inputs: none. Outputs: none. Errors: none."""
        picked = self._pick_all()
        first = creator.record_creator_draft(self.db, MATTER, picked, {"H1": list(H1_LINES), "C1": "A made-up notice."}, AT)
        self.assertEqual(first["version"], 1)
        self.assertFalse(first["complete"])
        self.assertEqual(first["missing"], ["H2", "C2", "R1", "S1"])
        second = creator.record_creator_draft(self.db, MATTER, picked, _full_answers(), AT)
        self.assertEqual((second["version"], second["complete"], second["missing"]), (2, True, []))
        self.assertNotEqual(first["draft_id"], second["draft_id"])
        warned = creator.record_creator_draft(self.db, MATTER, picked, _full_answers(R1="You will win this case."), AT)
        self.assertEqual(warned["warnings"], ["Question R1: this reads like a prediction or advice. Courts expect facts. Change it if you can."])
        self.assertTrue(warned["complete"])
        with sqlite3.connect(self.db) as conn:
            kept = conn.execute("SELECT version, answers_json, overrides_json FROM dc_drafts ORDER BY version").fetchall()
        self.assertEqual([row[0] for row in kept], [1, 2, 3])
        self.assertIn("You will win this case.", kept[2][1])
        self.assertEqual(kept[0][2], "{}")

    def test_ui2_02_refuses_wrong_kinds(self) -> None:
        """Wrong kinds of answer, ids and times are refused. Inputs: none. Outputs: none. Errors: none."""
        picked = self._pick_all()
        for bad in ({"H2": "next Friday"}, {"R2": "maybe"}, {"Q99": "text"}, {"C1": ""}, {"H1": []}, {"H2": "2026-02-30"}):
            with self.assertRaisesRegex(ValueError, "^DC_BAD_ANSWERS"):
                creator.record_creator_draft(self.db, MATTER, picked, bad, AT)
        with self.assertRaisesRegex(ValueError, "^DC_BAD_TIME"):
            creator.record_creator_draft(self.db, MATTER, picked, {"H1": ["One event."]}, "2026-11-20T09:00:00")
        with self.assertRaisesRegex(ValueError, "^DC_UNKNOWN_MATTER"):
            creator.record_creator_draft(self.db, "MATTER-SYNTH-NONE", picked, {"H1": ["One event."]}, AT)
        with self.assertRaisesRegex(ValueError, "^DC_BAD_ANSWERS"):
            creator.record_creator_draft(self.db, MATTER, {"sections": []}, {}, AT)

    # ------------------------------------------------------------ UI-2-03

    def test_ui2_03_preview_numbers_paragraphs_and_checks_quotes(self) -> None:
        """The preview numbers paragraphs and checks quotes. Inputs: none. Outputs: none. Errors: none."""
        draft = self._complete_draft()
        preview = creator.build_document_preview(self.db, draft["draft_id"])
        blocks = preview["blocks"]
        self.assertEqual(blocks[0]["text"], f"BC · Small Claims · {MATTER}")
        self.assertEqual(blocks[1]["text"], "Made-up matter")
        self.assertEqual(blocks[2]["text"], "Response to a document")
        paragraphs = [b for b in blocks if b["type"] == "paragraph"]
        self.assertEqual([p["number"] for p in paragraphs], list(range(1, 11)))
        self.assertEqual([p["text"] for p in paragraphs[:2]], H1_LINES)
        self.assertEqual([p["question_id"] for p in paragraphs[:2]], ["H1", "H1"])
        self.assertEqual(blocks[-2]["text"], "Signed: ____________   Date: ____________")
        self.assertEqual(blocks[-1], {"type": "notice", "text": core.LEGAL_INFORMATION_NOTICE})
        self.assertEqual(preview["text_sha256"], hashlib.sha256(preview["text"].encode("utf-8")).hexdigest())
        self.assertEqual([q["status"] for q in preview["checks"]["quote_checks"]], ["FOUND", "NOT FOUND"])
        self.assertEqual(preview["checks"]["incomplete"], [])
        self.assertIn("warnings", preview["checks"]["filing"])
        self.assertEqual(preview["print"], {"paper": "8.5 x 11 in", "margins_in": 1, "font_pt": 12, "line_spacing": 1.5})
        self.assertTrue(preview["preview_closed_by_default"])

    def test_ui2_03_marks_incomplete_and_unknown(self) -> None:
        """Incomplete drafts preview with their gaps; unknown drafts are refused. Inputs: none. Outputs: none. Errors: none."""
        draft = creator.record_creator_draft(self.db, MATTER, self._pick_all(), {"H1": ["Only one event."]}, AT)
        preview = creator.build_document_preview(self.db, draft["draft_id"])
        self.assertEqual(preview["checks"]["incomplete"], ["H2", "C1", "C2", "R1", "S1"])
        self.assertEqual(preview["checks"]["quote_checks"], [])
        self.assertEqual([b["type"] for b in preview["blocks"]].count("paragraph"), 1)
        with self.assertRaisesRegex(ValueError, "^DC_UNKNOWN_DRAFT"):
            creator.build_document_preview(self.db, 999)
        with self.assertRaisesRegex(ValueError, "^DC_UNKNOWN_DRAFT"):
            creator.build_document_preview(self.db, True)

    # ------------------------------------------------------------ UI-2-04

    def test_ui2_04_switch_off_by_default_then_packet_and_check(self) -> None:
        """The AI switch starts off; the packet, return check and accept work. Inputs: none. Outputs: none. Errors: none."""
        incomplete = creator.record_creator_draft(self.db, MATTER, self._pick_all(), {"H1": list(H1_LINES)}, AT)
        complete = self._complete_draft()
        self.assertEqual(creator.build_rewording_packet(self.db, complete["draft_id"], {})["status"], "OFF")
        blocked = creator.build_rewording_packet(self.db, incomplete["draft_id"], {"ai_rewording": True})
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertIn("H2", blocked["reason"])
        packet = creator.build_rewording_packet(self.db, complete["draft_id"], {"ai_rewording": True})
        self.assertEqual(packet["status"], "READY")
        self.assertFalse(packet["ai_used"])
        for line in creator.PACKET_LINES:
            self.assertIn(line, packet["packet_text"])
        self.assertIn("1. " + H1_LINES[0], packet["packet_text"])
        self.assertEqual(packet["packet_sha256"], hashlib.sha256(packet["packet_text"].encode("utf-8")).hexdigest())
        reply = ("1. The made-up notice was sent on 2026-01-05, as the record shows.\nReason: Smoother wording.\n"
                 "2. A reply was due a week later, on 2026-01-09.\nReason: More detail.\n"
                 "4. The made-up notice dated 2026-01-05, received that week.\nReason: no change\n"
                 "11. A new paragraph.\nReason: Added.\n")
        checked = creator.check_returned_rewording(self.db, complete["draft_id"], reply)
        by_number = {p["number"]: p for p in checked["paragraphs"]}
        self.assertEqual(by_number[1]["flags"], [])
        self.assertTrue(by_number[1]["changed"])
        self.assertEqual(by_number[2]["flags"], ["NEW_FACT"])
        self.assertEqual(by_number[3]["flags"], ["MISSING"])
        self.assertEqual(by_number[4]["flags"], [])
        self.assertFalse(by_number[4]["changed"])
        self.assertEqual(by_number[11]["flags"], ["EXTRA"])
        self.assertEqual(checked["ready_to_accept"], [1])
        accepted = creator.accept_rewording(self.db, complete["draft_id"], [1], AT)
        self.assertEqual(accepted["version"], complete["version"] + 1)
        self.assertTrue(accepted["complete"])
        preview = creator.build_document_preview(self.db, accepted["draft_id"])
        first = next(b for b in preview["blocks"] if b["type"] == "paragraph")
        self.assertEqual(first["text"], "The made-up notice was sent on 2026-01-05, as the record shows.")
        with sqlite3.connect(self.db) as conn:
            answers, overrides = conn.execute("SELECT answers_json, overrides_json FROM dc_drafts WHERE draft_id = ?", (accepted["draft_id"],)).fetchone()
            old_answers = conn.execute("SELECT answers_json FROM dc_drafts WHERE draft_id = ?", (complete["draft_id"],)).fetchone()[0]
        self.assertEqual(answers, old_answers)
        self.assertEqual(json.loads(overrides), {"1": "The made-up notice was sent on 2026-01-05, as the record shows."})
        flagged = creator.check_returned_rewording(self.db, complete["draft_id"], "1. Fine.\n2. Also fine, you will win.\nReason: ok")
        flags = {p["number"]: p["flags"] for p in flagged["paragraphs"]}
        self.assertIn("NO_REASON", flags[1])
        self.assertIn("NOT_CLERK", flags[2])

    def test_ui2_04_refuses_unready_accepts(self) -> None:
        """Unready accepts, bad replies and bad settings are refused. Inputs: none. Outputs: none. Errors: none."""
        draft = self._complete_draft()
        with self.assertRaisesRegex(ValueError, "^DC_NOT_READY"):
            creator.accept_rewording(self.db, draft["draft_id"], [1], AT)
        creator.check_returned_rewording(self.db, draft["draft_id"], "2. A reply was due a week later, on 2026-01-09.\nReason: More detail.")
        with self.assertRaisesRegex(ValueError, "^DC_NOT_READY"):
            creator.accept_rewording(self.db, draft["draft_id"], [2], AT)
        with self.assertRaisesRegex(ValueError, "^DC_NOT_READY"):
            creator.accept_rewording(self.db, draft["draft_id"], [], AT)
        with self.assertRaisesRegex(ValueError, "^DC_BAD_RETURN"):
            creator.check_returned_rewording(self.db, draft["draft_id"], "Looks good to me")
        with self.assertRaisesRegex(ValueError, "^DC_BAD_SETTINGS"):
            creator.build_rewording_packet(self.db, draft["draft_id"], {"ai_rewording": "yes"})
        with self.assertRaisesRegex(ValueError, "^DC_BAD_SETTINGS"):
            creator.build_rewording_packet(self.db, draft["draft_id"], {"other": True})
        with self.assertRaisesRegex(ValueError, "^DC_UNKNOWN_DRAFT"):
            creator.build_rewording_packet(self.db, 999, {})
        with self.assertRaisesRegex(ValueError, "^DC_BAD_TIME"):
            creator.accept_rewording(self.db, draft["draft_id"], [2], "2026-11-20")

    # ------------------------------------------------------------ UI-2-05

    def test_ui2_05_save_reminder_and_screen(self) -> None:
        """Saving, the reminder and the screen routes work. Inputs: none. Outputs: none. Errors: none."""
        draft = self._complete_draft()
        saved = creator.build_saved_copy(self.db, draft["draft_id"], AT)
        self.assertEqual(saved["file_name"], f"{MATTER}-v1.txt")
        self.assertEqual(saved["text_sha256"], hashlib.sha256(saved["text"].encode("utf-8")).hexdigest())
        with sqlite3.connect(self.db) as conn:
            receipts = conn.execute("SELECT draft_id, text_sha256 FROM dc_saved_copies").fetchall()
        self.assertEqual(receipts, [(draft["draft_id"], saved["text_sha256"])])
        ics = creator.build_reminder_ics("File reply, part 2; check rule", "2026-12-29", "Counted last day.", AT)
        self.assertEqual(ics["file_name"], "reminder.ics")
        lines = ics["text"].split("\r\n")
        self.assertEqual(lines[-1], "")
        self.assertNotIn("\n", "".join(lines))
        for expected in ("DTSTART;VALUE=DATE:20261229", "DTEND;VALUE=DATE:20261230", "SUMMARY:File reply\\, part 2\\; check rule",
                         "TRIGGER:-P1D", "DTSTAMP:20261120T170000Z", "BEGIN:VCALENDAR", "VERSION:2.0", "ACTION:DISPLAY"):
            self.assertIn(expected, lines)
        self.assertTrue(any(line.startswith("UID:") and line.endswith("@uclrcde.local") and len(line) == 4 + 16 + 14 for line in lines))
        long_note = creator.build_reminder_ics("A title", "2026-12-29", "Long note, " * 30 + "é" * 40, AT)
        self.assertTrue(all(len(line.encode("utf-8")) <= 75 for line in long_note["text"].split("\r\n")))
        self.assertIn("\r\n ", long_note["text"])
        self.assertIn("creator", ui.build_screen_handlers())
        checked = ui.check_legal_ui_files(str(UI_FOLDER))
        self.assertEqual(checked["status"], "PASS", checked["problems"])
        self.assertIn("screen_creator.js", checked["files_checked"])
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        request = {"method": "GET", "path": "/api/legal/screens", "headers": {"Host": "127.0.0.1:8530"}, "body": None, "client_ip": "127.0.0.1"}
        screens = json.loads(ui.handle_legal_request(config, request, ui.build_screen_handlers())["body"])["screens"]
        self.assertTrue(next(s for s in screens if s["screen_id"] == "creator")["built"])
        sets = creator.handle_screen_request(config, {"method": "GET", "path": "/sets", "query": {}, "body": None})
        self.assertEqual(json.loads(sets["body"])["sets"][0]["set_id"], "general-response")
        picked = creator.handle_screen_request(config, {"method": "POST", "path": "/pick", "query": {}, "body": {
            "question_set": json.loads(sets["body"])["sets"][0], "picked_ids": ["H1", "C1"], "own_questions": []}})
        self.assertEqual(picked["http_status"], 200)
        made = creator.handle_screen_request(config, {"method": "POST", "path": "/draft", "query": {}, "body": {
            "case_id": MATTER, "picked": json.loads(picked["body"]), "answers": {"H1": "First event.\nSecond event."}, "at": AT}})
        self.assertEqual(made["http_status"], 200)
        draft_id = json.loads(made["body"])["draft_id"]
        preview = creator.handle_screen_request(config, {"method": "GET", "path": "/preview", "query": {"draft_id": str(draft_id)}, "body": None})
        self.assertEqual(preview["http_status"], 200)
        self.assertEqual(preview["headers"]["Cache-Control"], "no-store")
        packet = creator.handle_screen_request(config, {"method": "POST", "path": "/packet", "query": {}, "body": {"draft_id": draft_id, "settings": {}}})
        self.assertEqual(json.loads(packet["body"])["status"], "OFF")
        reminder = creator.handle_screen_request(config, {"method": "POST", "path": "/reminder", "query": {}, "body": {
            "title": "Reply due", "on_date": "2026-12-29", "note": "", "made_at": AT}})
        self.assertEqual(reminder["http_status"], 200)

    def test_ui2_05_refuses_bad_reminders_and_paths(self) -> None:
        """Bad reminders, paths and request shapes are refused. Inputs: none. Outputs: none. Errors: none."""
        with self.assertRaisesRegex(ValueError, "^DC_BAD_REMINDER"):
            creator.build_reminder_ics("Reply due", "2026-13-01", "", AT)
        with self.assertRaisesRegex(ValueError, "^DC_BAD_REMINDER"):
            creator.build_reminder_ics("", "2026-12-29", "", AT)
        with self.assertRaisesRegex(ValueError, "^DC_BAD_REMINDER"):
            creator.build_reminder_ics("x" * 201, "2026-12-29", "", AT)
        with self.assertRaisesRegex(ValueError, "^DC_BAD_REMINDER"):
            creator.build_reminder_ics("Reply due", "2026-12-29", "", "2026-11-20T09:00:00")
        with self.assertRaisesRegex(ValueError, "^DC_UNKNOWN_DRAFT"):
            creator.build_saved_copy(self.db, 999, AT)
        config = {"db_path": self.db, "ui_dir": str(UI_FOLDER), "port": 8530}
        nothing = creator.handle_screen_request(config, {"method": "GET", "path": "/nothing", "query": {}, "body": None})
        self.assertEqual(nothing["http_status"], 404)
        wrong = creator.handle_screen_request(config, {"method": "POST", "path": "/sets", "query": {}, "body": {}})
        self.assertEqual(wrong["http_status"], 405)
        for path, query in (("/preview", {}), ("/preview", {"draft_id": "1a"}), ("/preview", {"draft_id": "1", "x": "2"})):
            refused = creator.handle_screen_request(config, {"method": "GET", "path": path, "query": query, "body": None})
            self.assertEqual(refused["http_status"], 400)
        extra = creator.handle_screen_request(config, {"method": "POST", "path": "/reminder", "query": {}, "body": {
            "title": "Reply due", "on_date": "2026-12-29", "note": "", "made_at": AT, "db_path": "x"}})
        self.assertEqual(extra["http_status"], 400)
        bad = creator.handle_screen_request(config, {"method": "POST", "path": "/reminder", "query": {}, "body": {
            "title": "Reply due", "on_date": "2026-13-01", "note": "", "made_at": AT}})
        self.assertEqual(bad["http_status"], 400)
        self.assertIn("DC_BAD_REMINDER", json.loads(bad["body"])["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
