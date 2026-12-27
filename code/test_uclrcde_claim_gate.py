"""B25 job 3 (apccs #599): the claim gate, the split, labels and keeping an
opened answer. Made-up data only. Every gate gets one case that must close
and the good case that must open, at the function level and through the
Ask page (uclrcde_ui._workspace gate_check)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_claim_gate as claim_gate
import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_sources as sources
import uclrcde_ui as ui

CASE = "MATTER-SYNTH-1"
RULE = ("A defendant must file a reply within 14 days after being served, unless the registrar extends the time.\n"
        "A defendant must not file a late reply.\n"
        "The applicant must pay the respondent 100 dollars.")
QUOTE = "A defendant must file a reply within 14 days after being served, unless the registrar extends the time."
NOT_QUOTE = "A defendant must not file a late reply."
PAY_QUOTE = "The applicant must pay the respondent 100 dollars."
CTX = {"companies": ["Company A", "Company B"], "person_confirmed": True}
ON_DATE = "2026-12-25"


def _answer(says, words=QUOTE, pinpoint="para 1"):
    return json.dumps({"claims": [{"says": says, "source": 1, "exact_words": words, "pinpoint": pinpoint}],
                       "not_in_my_files": [], "missing_from_document": [], "rules_version_used": ""})


GOOD1 = _answer("A defendant must file a reply within 14 days after being served.")
GOOD2 = _answer("A reply must be filed by a defendant within 14 days after being served.")


class UclrcdeBatchB25ClaimGateTests(unittest.TestCase):
    """B25 job 3: gates 12a-19h, unknown closes, labels, split, keep."""

    @classmethod
    def setUpClass(cls):
        print("Canary check: B25 claim gate -> meaning checked, or closed", flush=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_claim_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = str(self.root / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(self.db, CASE, "Roe v Doe", "BC", "Small Claims", "DEFENDANT")
        core.ingest_and_lock_legal_source_document(self.db, CASE, "RULE-SYNTH-1", "Made-up rule", RULE, "MADE_UP")
        core.ingest_and_lock_legal_source_document(
            self.db, CASE, "CASE-SYNTH-1", "Jane Roe v John Doe (2099 BCSC 123)",
            "Jane Roe v John Doe, 2099 BCSC 123, is a made-up case about replies.", "MADE_UP")
        sources.record_law_section_dates(self.db, "RULE-SYNTH-1", "1", "2020-01-01", None,
                                         "https://example.com/rule", "person")
        self.packet = {"passages": [{"n": 1, "doc_id": "RULE-SYNTH-1", "pinpoint": "para 1",
                                     "snippet": QUOTE, "section": "1"}],
                       "package_text": QUOTE}

    # ------------------------------------------------------------- helpers
    def run_gate(self, first=GOOD1, second=GOOD2, on_date=ON_DATE, ctx=None, packet=None):
        return claim_gate.gate_answer(self.db, packet or self.packet, [first, second],
                                      on_date, CTX if ctx is None else ctx)

    def gates_failed(self, result):
        return sorted({item["gate"] for item in result.get("failed", [])})

    def assert_closes_only(self, result, gate):
        self.assertEqual(result["status"], "CLOSED", result)
        self.assertEqual(self.gates_failed(result), [gate], result)
        self.assertNotIn("answer", result)
        for item in result["failed"]:
            self.assertTrue(item["looked_at"] and item["why"])

    def _page(self, record_dates=True, in_force_to=None):
        """A fresh Ask page setup. Outputs: (ask, request, pinpoint)."""
        tmp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_page_")
        self.addCleanup(tmp.cleanup)
        db = str(Path(tmp.name) / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(db, CASE, "Roe v Doe", "BC", "Small Claims", "DEFENDANT")
        core.ingest_and_lock_legal_source_document(db, CASE, "RULE-SYNTH-1", "Made-up rule", QUOTE, "MADE_UP")
        core.ingest_and_lock_legal_source_document(
            db, CASE, "CASE-SYNTH-1", "Jane Roe v John Doe (2099 BCSC 123)",
            "Jane Roe v John Doe, 2099 BCSC 123, is a made-up case about replies.", "MADE_UP")
        if record_dates:
            sources.record_law_section_dates(db, "RULE-SYNTH-1", "1", "2020-01-01", in_force_to,
                                             "https://example.com/rule", "person")
        workspace_dir = str(Path(tmp.name) / "ws")
        ask = lambda op, **data: ui._workspace({"db_path": db, "workspace_dir": workspace_dir},
                                               {"op": op, "case_id": CASE, **data})
        request = {"revision": ask("prepare")["revision"], "question": "How long do I have?",
                   "phrases": ["must file a reply within 14 days"]}
        pinpoint = ask("preview", **request)["passages"][0]["pinpoint"]
        return ask, request, pinpoint

    def _page_gate(self, ask, request, pinpoint, says, words=QUOTE, second_says=None, **ctx_over):
        def reply(text, extra=None):
            return json.dumps({"claims": [{"says": text, "source": 1, "exact_words": words, "pinpoint": pinpoint}],
                               "not_in_my_files": extra or [], "missing_from_document": [],
                               "rules_version_used": ""})
        ctx = {"company": "Company A", "second_company": "Company B", "person_confirmed": True,
               "on_date": ON_DATE, **ctx_over}
        second = reply(second_says if second_says is not None else says, extra=["No other files."])
        return ask("gate_check", **request, reply=reply(says), reply2=second, **ctx)["gate"]

    # ------------------------------------------------------------- the good case
    def test_b25_3_good_case_opens_with_meaning_checked_label(self):
        result = self.run_gate()
        self.assertEqual(result["status"], "OPEN", result)
        self.assertTrue(result["meaning_checked"])
        self.assertEqual(result["label"], "Exact words checked; meaning checked")
        self.assertEqual(result["display"]["exact_words_first"][0]["exact_words"], QUOTE)
        self.assertEqual(result["display"]["plain_reading_under"][0]["marker"], "meaning checked")

    def test_b25_3_good_case_opens_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant must file a reply within 14 days after being served.")
        self.assertEqual(gate["status"], "OPEN", gate)
        self.assertEqual(gate["claim_gate"]["status"], "OPEN")
        self.assertEqual(gate["label"], "Exact words checked; meaning checked")

    # ------------------------------------------------------------- 12a / 12b
    def test_b25_3_12a_case_not_in_library_closes(self):
        bad = _answer("As held in 2099 BCSC 999, a defendant must file a reply within 14 days.")
        self.assert_closes_only(self.run_gate(bad), "12a")
        bad_name = _answer("Madeup v Nobody says a defendant must file a reply within 14 days.")
        self.assert_closes_only(self.run_gate(bad_name), "12a")

    def test_b25_3_12a_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "As held in 2099 BCSC 999, a defendant must file a reply within 14 days.")
        self.assertIn("12a", self.gates_failed(gate["claim_gate"]))

    def test_b25_3_12b_name_does_not_match_citation_closes(self):
        bad = _answer("Smith v Jones, 2099 BCSC 123, says a defendant must file a reply within 14 days.")
        self.assert_closes_only(self.run_gate(bad), "12b")
        good = _answer("Jane Roe v John Doe, 2099 BCSC 123, is about a defendant who must file a reply within 14 days.")
        self.assertEqual(self.run_gate(good)["status"], "OPEN")

    def test_b25_3_12b_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "Smith v Jones, 2099 BCSC 123, says a defendant must file a reply within 14 days.")
        self.assertIn("12b", self.gates_failed(gate["claim_gate"]))

    # ------------------------------------------------------------- 13a / 19c
    def test_b25_3_13a_law_not_in_force_on_case_date_closes(self):
        tmp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_13a_")
        self.addCleanup(tmp.cleanup)
        db = str(Path(tmp.name) / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(db, CASE, "Roe v Doe", "BC", "Small Claims", "DEFENDANT")
        core.ingest_and_lock_legal_source_document(db, CASE, "RULE-SYNTH-1", "Made-up rule", RULE, "MADE_UP")
        sources.record_law_section_dates(db, "RULE-SYNTH-1", "1", "2019-01-01", "2020-12-31",
                                         "https://example.com/rule", "person")
        result = claim_gate.gate_answer(db, self.packet, [GOOD1, GOOD2], ON_DATE, CTX)
        self.assert_closes_only(result, "13a")

    def test_b25_3_13a_through_the_page(self):
        ask, request, pinpoint = self._page(in_force_to="2020-12-31")
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant must file a reply within 14 days after being served.")
        self.assertIn("13a", self.gates_failed(gate["claim_gate"]))

    def test_b25_3_19c_no_date_on_record_closes(self):
        self.assert_closes_only(self.run_gate(on_date=None), "19c")
        tmp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_19c_")
        self.addCleanup(tmp.cleanup)
        db = str(Path(tmp.name) / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(db, CASE, "Roe v Doe", "BC", "Small Claims", "DEFENDANT")
        core.ingest_and_lock_legal_source_document(db, CASE, "RULE-SYNTH-1", "Made-up rule", RULE, "MADE_UP")
        result = claim_gate.gate_answer(db, self.packet, [GOOD1, GOOD2], ON_DATE, CTX)
        self.assert_closes_only(result, "19c")

    def test_b25_3_19c_through_the_page(self):
        ask, request, pinpoint = self._page(record_dates=False)
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant must file a reply within 14 days after being served.")
        self.assertIn("19c", self.gates_failed(gate["claim_gate"]))

    # ------------------------------------------------------------- 13b / 13c
    def test_b25_3_13b_binding_without_a_rule_closes(self):
        bad = _answer("This rule is binding on your judge. A defendant must file a reply within 14 days.")
        self.assert_closes_only(self.run_gate(bad), "13b")

    def test_b25_3_13b_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "This rule is binding on your judge. A defendant must file a reply within 14 days.")
        self.assertIn("13b", self.gates_failed(gate["claim_gate"]))

    def test_b25_3_13c_still_good_law_closes(self):
        bad = _answer("This rule is still good law. A defendant must file a reply within 14 days.")
        self.assert_closes_only(self.run_gate(bad), "13c")

    def test_b25_3_13c_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "This rule is still good law. A defendant must file a reply within 14 days.")
        self.assertIn("13c", self.gates_failed(gate["claim_gate"]))

    # ------------------------------------------------------------- 19b
    def test_b25_3_19b_quote_cut_before_unless_closes(self):
        truncated = "A defendant must file a reply within 14 days after being served"
        bad = _answer("A defendant must file a reply within 14 days after being served, "
                      "unless the registrar extends the time.", truncated)
        self.assert_closes_only(self.run_gate(bad), "19b")

    def test_b25_3_19b_through_the_page(self):
        ask, request, pinpoint = self._page()
        truncated = "A defendant must file a reply within 14 days after being served"
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant must file a reply within 14 days after being served, "
                               "unless the registrar extends the time.", words=truncated)
        self.assertIn("19b", self.gates_failed(gate["claim_gate"]))

    # ------------------------------------------------------------- 19d
    def test_b25_3_19d_meaning_changes_close(self):
        cases = [
            _answer("A defendant may file a reply within 14 days after being served."),
            _answer("A defendant must file a reply within 30 days after being served."),
            _answer("A defendant must file a late reply.", NOT_QUOTE),
            _answer("The respondent must pay the applicant 100 dollars.", PAY_QUOTE),
        ]
        seconds = [GOOD2, GOOD2,
                   _answer("A defendant must not file a late reply.", NOT_QUOTE),
                   _answer("The applicant must pay the respondent 100 dollars.", PAY_QUOTE)]
        for bad, second in zip(cases, seconds):
            self.assert_closes_only(self.run_gate(bad, second), "19d")

    def test_b25_3_19d_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant may file a reply within 14 days after being served.")
        self.assertIn("19d", self.gates_failed(gate["claim_gate"]))

    # ------------------------------------------------------------- 19e / 19f / step 3
    def test_b25_3_19e_same_answer_twice_closes(self):
        self.assert_closes_only(self.run_gate(GOOD1, GOOD1), "19e")
        self.assert_closes_only(self.run_gate(GOOD1, GOOD1.replace(": ", ":")), "19e")

    def test_b25_3_19e_through_the_page(self):
        ask, request, pinpoint = self._page()
        says = "A defendant must file a reply within 14 days after being served."
        gate = self._page_gate(ask, request, pinpoint, says, second_says=says)
        # _page_gate varies the second answer's not_in_my_files, so rebuild identical replies directly:
        reply = json.dumps({"claims": [{"says": says, "source": 1, "exact_words": QUOTE, "pinpoint": pinpoint}],
                            "not_in_my_files": [], "missing_from_document": [], "rules_version_used": ""})
        gate = ask("gate_check", **request, reply=reply, reply2=reply, company="Company A",
                   second_company="Company B", person_confirmed=True, on_date=ON_DATE)["gate"]
        self.assertEqual(gate["status"], "CLOSED")
        self.assertIn("19e", self.gates_failed(gate["claim_gate"]))

    def test_b25_3_19f_second_reader_objection_closes(self):
        objecting = _answer("OBJECT: the quote does not support this. A reply must be filed by a "
                            "defendant within 14 days after being served.")
        self.assert_closes_only(self.run_gate(GOOD1, objecting), "19f")
        same_company = {"companies": ["Same Co", "Same Co"], "person_confirmed": True}
        self.assert_closes_only(self.run_gate(ctx=same_company), "19f")
        no_company = {"companies": [], "person_confirmed": True}
        self.assert_closes_only(self.run_gate(ctx=no_company), "19f")

    def test_b25_3_19f_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant must file a reply within 14 days after being served.",
                               second_says="OBJECT: this reading is wrong.")
        self.assertIn("19f", self.gates_failed(gate["claim_gate"]))

    def test_b25_3_person_must_tap_yes(self):
        result = self.run_gate(ctx={"companies": ["Company A", "Company B"], "person_confirmed": False})
        self.assert_closes_only(result, "3")
        self.assertEqual(result["display"]["plain_reading_under"][0]["marker"], "meaning not checked")

    def test_b25_3_person_tap_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant must file a reply within 14 days after being served.",
                               person_confirmed=False)
        self.assertIn("3", self.gates_failed(gate["claim_gate"]))
        self.assertEqual(gate["status"], "CLOSED")

    # ------------------------------------------------------------- 19h / labels
    def test_b25_3_19h_label_promising_more_closes(self):
        self.assert_closes_only(self.run_gate(ctx={**CTX, "label": "checked answer"}), "19h")
        self.assert_closes_only(self.run_gate(ctx={**CTX, "label": "Verified in every way"}), "19h")

    def test_b25_3_19h_through_the_page(self):
        ask, request, pinpoint = self._page()
        gate = self._page_gate(ask, request, pinpoint,
                               "A defendant must file a reply within 14 days after being served.",
                               label="checked answer")
        self.assertIn("19h", self.gates_failed(gate["claim_gate"]))

    def test_b25_3_labels_come_from_the_fixed_table(self):
        self.assertIn(self.run_gate()["label"], claim_gate.LABEL_TABLE.values())
        closed = self.run_gate(GOOD1, GOOD1)
        self.assertEqual(closed["label"], "Exact words checked; meaning not checked")
        self.assertEqual(claim_gate.label_for(["case in the library"], True),
                         "Exact words checked; meaning not checked")

    # ------------------------------------------------------------- mutation: switch each rule off
    def test_b25_3_switching_each_rule_off_is_noticed(self):
        bad_cases = {
            "12a": (_answer("As held in 2099 BCSC 999, a defendant must file a reply within 14 days."), GOOD2),
            "12b": (_answer("Smith v Jones, 2099 BCSC 123, says a defendant must file a reply within 14 days."), GOOD2),
            "13b": (_answer("This rule is binding on your judge. A defendant must file a reply within 14 days."), GOOD2),
            "13c": (_answer("This rule is still good law. A defendant must file a reply within 14 days."), GOOD2),
            "19b": (_answer("A defendant must file a reply within 14 days after being served, "
                            "unless the registrar extends the time.",
                            "A defendant must file a reply within 14 days after being served"), GOOD2),
            "19d": (_answer("A defendant may file a reply within 14 days after being served."), GOOD2),
            "19f": (GOOD1, _answer("OBJECT: no. A reply must be filed by a defendant within 14 days after being served.")),
            "19h": (GOOD1, GOOD2),
        }
        extra_ctx = {"19h": {**CTX, "label": "checked answer"}}
        for gate, (first, second) in bad_cases.items():
            ctx = extra_ctx.get(gate, CTX)
            with self.subTest(gate=gate):
                self.assertIn(gate, self.gates_failed(self.run_gate(first, second, ctx=ctx)))
                reduced = {k: v for k, v in claim_gate._GATES.items() if k != gate}
                with mock.patch.dict(claim_gate._GATES, reduced, clear=True):
                    result = self.run_gate(first, second, ctx=ctx)
                self.assertNotIn(gate, self.gates_failed(result))
                self.assertEqual(result["status"], "OPEN", (gate, result))
        # 13a and 19c share the date record: switching either off is noticed on its own bad case.
        with mock.patch.dict(claim_gate._GATES,
                             {k: v for k, v in claim_gate._GATES.items() if k != "19c"}, clear=True):
            self.assertEqual(self.run_gate(on_date=None)["status"], "OPEN")
        tmp = tempfile.TemporaryDirectory(prefix="uclrcde_b25_mut13a_")
        self.addCleanup(tmp.cleanup)
        db13 = str(Path(tmp.name) / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(db13, CASE, "Roe v Doe", "BC", "Small Claims", "DEFENDANT")
        core.ingest_and_lock_legal_source_document(db13, CASE, "RULE-SYNTH-1", "Made-up rule", RULE, "MADE_UP")
        sources.record_law_section_dates(db13, "RULE-SYNTH-1", "1", "2019-01-01", "2020-12-31",
                                         "https://example.com/rule", "person")
        with mock.patch.dict(claim_gate._GATES,
                             {k: v for k, v in claim_gate._GATES.items() if k != "13a"}, clear=True):
            result = claim_gate.gate_answer(db13, self.packet, [GOOD1, GOOD2], ON_DATE, CTX)
        self.assertEqual(result["status"], "OPEN", result)
        with mock.patch.object(claim_gate, "gate_19e", lambda *a, **k: []):
            self.assertEqual(self.run_gate(GOOD1, GOOD1)["status"], "OPEN")
        with mock.patch.object(claim_gate, "gate_person", lambda *a, **k: []):
            result = self.run_gate(ctx={"companies": ["Company A", "Company B"], "person_confirmed": False})
            self.assertEqual(result["status"], "OPEN")

    # ------------------------------------------------------------- the split
    def test_b25_3_split_locked_and_work(self):
        root = self.root / "split"
        status = claim_gate.ensure_workspace_split(root)
        self.assertTrue(Path(status["locked"]).is_dir() and Path(status["work"]).is_dir())
        with self.assertRaises(ValueError):
            claim_gate.write_locked(root, "law.txt", "made-up law", via_intake=False)
        saved = claim_gate.write_locked(root, "law.txt", "made-up law", via_intake=True)
        self.assertEqual(saved["status"], "LOCKED")
        read = claim_gate.read_locked(root, "law.txt")
        self.assertEqual(read["text"], "made-up law")
        (Path(status["locked"]) / "law.txt").write_text("tampered", encoding="utf-8")
        with self.assertRaises(ValueError):
            claim_gate.read_locked(root, "law.txt")
        draft = claim_gate.write_work(root, "answer.txt", "AI draft")
        self.assertEqual(draft["status"], "WORK")
        listing = claim_gate.split_status(root)
        self.assertEqual(listing["work"], ["answer.txt"])
        self.assertFalse(listing["locked"][0]["fingerprint_ok"])

    def test_b25_3_split_through_the_page(self):
        ask, request, pinpoint = self._page()
        self.assertEqual(ask("write_work", name="draft.txt", text="AI words here")["status"], "WORK")
        status = ask("split_status")
        self.assertEqual(status["work"], ["draft.txt"])
        self.assertEqual(status["locked"], [])

    # ------------------------------------------------------------- keep this answer
    def test_b25_3_keep_answer_saves_a_verified_note(self):
        result = claim_gate.keep_answer(self.db, CASE, {**self.packet, "package_text": QUOTE},
                                        [GOOD1, GOOD2], ON_DATE, CTX, confirmed_by="MK")
        self.assertEqual(result["status"], "SAVED", result)
        notes = oracle.list_verified_notes(self.db, CASE)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["exact_words"], QUOTE)
        closed = claim_gate.keep_answer(self.db, CASE, self.packet, [GOOD1, GOOD1], ON_DATE, CTX,
                                        confirmed_by="MK")
        self.assertEqual(closed["status"], "CLOSED")
        self.assertEqual(len(oracle.list_verified_notes(self.db, CASE)), 1)

    def test_b25_3_keep_answer_through_the_page(self):
        ask, request, pinpoint = self._page()
        says = "A defendant must file a reply within 14 days after being served."
        def reply(extra=None):
            return json.dumps({"claims": [{"says": says, "source": 1, "exact_words": QUOTE, "pinpoint": pinpoint}],
                               "not_in_my_files": extra or [], "missing_from_document": [],
                               "rules_version_used": ""})
        saved = ask("keep_answer", **request, reply=reply(), reply2=reply(["No other files."]),
                    company="Company A", second_company="Company B", person_confirmed=True,
                    on_date=ON_DATE, confirmed_by="MK")
        self.assertEqual(saved["status"], "SAVED", saved)
        self.assertEqual(len(saved["notes"]), 1)

    # ------------------------------------------------------------- bad input
    def test_b25_3_bad_input_closes_or_raises(self):
        with self.assertRaises(ValueError):
            claim_gate.gate_answer(self.db, "not a packet", [GOOD1, GOOD2], ON_DATE, CTX)
        result = self.run_gate("{not json", "{not json")
        self.assertEqual(result["status"], "CLOSED")
        self.assertEqual(self.run_gate(GOOD1, GOOD2, on_date="2026-13-40")["status"], "CLOSED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
