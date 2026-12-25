"""B22 gate part (apccs #591): quote-checker false-drop fixes, the fail-closed
quality gate, negative controls, and the connected checkers. Made-up data only."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uclrcde_core as core
import uclrcde_quality_gate as gate
import uclrcde_quote_check as quote_check
import uclrcde_sources as sources

SNIPPET = "The court may order payment within 14 days of the hearing."
PACKET = {"passages": [{"n": 1, "doc_id": None, "pinpoint": "para 1", "snippet": SNIPPET}],
          "rules_version": "synthetic-rules-1"}


def good_answer(**overrides):
    answer = {"claims": [{"says": "Payment may be ordered within 14 days.",
                          "source": 1, "exact_words": SNIPPET, "pinpoint": "para 1"}],
              "not_in_my_files": [], "missing_from_document": [],
              "rules_version_used": "synthetic-rules-1"}
    answer.update(overrides)
    return json.dumps(answer)


class UclrcdeQualityGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(self.db, "MATTER-SYNTH-1", "Roe v Doe",
                                                 "BC", "Supreme", "APPLICANT")

    def run_gate(self, answers, packet=PACKET):
        return gate.gate_answer(self.db, packet, answers, "2026-12-25")

    # --- the passing case + negative controls ------------------------------
    def test_good_answers_open_the_gate(self):
        result = self.run_gate([good_answer(), good_answer()])
        self.assertEqual(result["status"], "OPEN", result)
        self.assertEqual(result["controls_failed"], [])
        self.assertEqual(result["answer"]["claims"][0]["source"], 1)

    def test_one_answer_alone_never_opens(self):
        result = self.run_gate([good_answer()])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "consistency" for f in result["failed"]))

    # --- one closing case per check -----------------------------------------
    def test_changed_quote_word_closes(self):
        bad = good_answer()
        bad = bad.replace("within 14 days", "within 14 weeks")
        result = self.run_gate([bad, bad])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "exact quotes" for f in result["failed"]), result)

    def test_untraced_claim_closes(self):
        bad = json.loads(good_answer())
        bad["claims"][0]["source"] = 99
        result = self.run_gate([json.dumps(bad), json.dumps(bad)])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "traced" for f in result["failed"]), result)

    def test_outside_citation_closes(self):
        bad = json.loads(good_answer())
        bad["claims"][0]["says"] = "As held in 2024 BCCA 999, payment follows."
        bad["claims"][0]["exact_words"] = SNIPPET
        result = self.run_gate([json.dumps(bad), json.dumps(bad)])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "nothing outside the packet" for f in result["failed"]), result)

    def test_changed_number_closes(self):
        bad = json.loads(good_answer())
        bad["claims"][0]["says"] = "Payment may be ordered within 30 days."
        result = self.run_gate([json.dumps(bad), json.dumps(bad)])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "numbers and dates" for f in result["failed"]), result)

    def test_disagreement_closes(self):
        other = json.loads(good_answer())
        other["claims"][0]["says"] = "Payment may be ordered within 14 days, in two parts."
        result = self.run_gate([good_answer(), json.dumps(other)])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "consistency" for f in result["failed"]), result)

    def test_missing_part_closes(self):
        bad = json.loads(good_answer())
        del bad["missing_from_document"]
        result = self.run_gate([json.dumps(bad), json.dumps(bad)])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "form" for f in result["failed"]), result)

    def test_malformed_closes(self):
        result = self.run_gate(["{not json", "{not json"])
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "malformed" for f in result["failed"]), result)

    def test_closed_result_holds_no_answer_text(self):
        bad = good_answer().replace("within 14 days", "within 14 weeks")
        result = self.run_gate([bad, bad])
        self.assertEqual(result["status"], "CLOSED")
        self.assertNotIn("answer", result)
        self.assertNotIn("Payment may be ordered", json.dumps(result))
        self.assertIn("Please answer again", result["correction_message"])

    # --- O3 connection --------------------------------------------------------
    def test_o3_rejection_closes_when_packet_is_a_unit_packet(self):
        import uclrcde_oracle_engine as engine

        unit = engine.make_unit("FACT", 3, 30, "DOC-SYNTH-1", SNIPPET)
        built = engine.build_unit_packet([unit], "What may the court order?")
        packet = {**PACKET, **built}
        result = self.run_gate([good_answer(), good_answer()], packet=packet)
        self.assertEqual(result["status"], "CLOSED")
        self.assertTrue(any(f["check"] == "O3 reply check" for f in result["failed"]), result)


class QuoteFixTests(unittest.TestCase):
    def test_numbered_list_marker_accepted(self):
        found = sources.verify_quote_in_passage(
            "the court ordered the child returned",
            "12. The court ordered the child returned to the applicant.")
        self.assertTrue(found["verified"])

    def test_bracketed_anonymising_accepted(self):
        found = sources.verify_quote_in_passage(
            "I find [the Child] was living in Kelowna",
            "I find A.B. was living in Kelowna at the time.")
        self.assertTrue(found["verified"])

    def test_changed_word_still_fails(self):
        found = sources.verify_quote_in_passage(
            "the court ordered the child sent away",
            "12. The court ordered the child returned to the applicant.")
        self.assertFalse(found["verified"])

    def test_check_quote_match_with_bracketed_quote(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = str(Path(tmp.name) / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(db, "MATTER-SYNTH-1", "Roe v Doe",
                                                 "BC", "Supreme", "APPLICANT")
        text = ("1. I find A.B. was living in Kelowna at the time.\n"
                "2. The court ordered the child returned to the applicant.")
        conn = core.open_uclrcde_db(db)
        with conn:
            conn.execute("INSERT INTO source_documents (doc_id, case_id, title, sha256, source_type, "
                         "raw_text, locked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         ("DOC-SYNTH-9", "MATTER-SYNTH-1", "Synthetic reasons",
                          core._sha256_text(text), "REASONS", text, "2026-01-01T00:00:00Z"))
        conn.close()
        result = quote_check.check_quote(db, "DOC-SYNTH-9",
                                         "I find [the Child] was living in Kelowna", "para 1")
        self.assertEqual(result["status"], "MATCH", result)
        changed = quote_check.check_quote(db, "DOC-SYNTH-9",
                                          "I find [the Child] was living in Burnaby", "para 1")
        self.assertNotEqual(changed["status"], "MATCH")


class UclrcdeBatchB25GateTests(unittest.TestCase):
    """B25 job 1: the live gate, tested on the packet the Ask screen really makes, not on a hand-made one."""

    RULE = "A defendant must file a reply within 14 days after being served.\nA late reply needs the leave of the registrar."
    QUOTE = "A defendant must file a reply within 14 days after being served."

    @classmethod
    def setUpClass(cls):
        print("Canary check: B25 gate -> no quote, no answer")

    def setUp(self):
        import uclrcde_ui as ui

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = str(Path(tmp.name) / "case.sqlite3")
        core.init_uclrcde_db_and_register_matter(db, "MATTER-SYNTH-1", "Roe v Doe", "BC", "Small Claims", "DEFENDANT")
        core.ingest_and_lock_legal_source_document(db, "MATTER-SYNTH-1", "RULE-SYNTH-1", "Made-up rule", self.RULE, "MADE_UP")
        self.db = db
        self.ask = lambda op, **data: ui._workspace({"db_path": db}, {"op": op, "case_id": "MATTER-SYNTH-1", **data})
        self.request = {"revision": self.ask("prepare")["revision"], "question": "How long do I have?",
                        "phrases": ["must file a reply within 14 days"]}
        self.pinpoint = self.ask("preview", **self.request)["passages"][0]["pinpoint"]

    def _gate(self, says, words):
        reply = json.dumps({"claims": [{"says": says, "source": 1, "exact_words": words, "pinpoint": self.pinpoint}],
                            "not_in_my_files": [], "missing_from_document": [], "rules_version_used": ""})
        return self.ask("gate_check", **self.request, reply=reply, reply2=reply, on_date="2026-12-25")["gate"]

    def test_b25_1a_real_packet_pinpoint_names_no_paragraph(self):
        self.assertRegex(self.pinpoint, r"^line \d+, characters")

    def test_b25_1b_true_quote_opens(self):
        self.assertEqual(self._gate("A reply is due within 14 days.", self.QUOTE)["status"], "OPEN")

    def test_b25_1c_invented_and_changed_quotes_close(self):
        for words in ("A reply is always due within 14 days of the hearing.", self.QUOTE.replace("must", "may")):
            result = self._gate("A reply is due within 14 days.", words)
            self.assertEqual(result["status"], "CLOSED", words)
            self.assertNotIn("answer", result)

    def test_b25_1d_claim_without_a_quote_closes(self):
        for words in ("", "   ", None):
            self.assertEqual(self._gate("You do not have to reply at all.", words)["status"], "CLOSED", repr(words))

    def test_b25_1e_broken_checker_closes_the_gate(self):
        from unittest import mock

        with mock.patch.object(gate, "_check_numbers", side_effect=RuntimeError("made-up fault")):
            result = self._gate("A reply is due within 14 days.", self.QUOTE)
        self.assertEqual(result["status"], "CLOSED")
        self.assertIn("checker down", [item["check"] for item in result["failed"]])


if __name__ == "__main__":
    print("Canary check: B22 gate -> closed")
    unittest.main(verbosity=2)
