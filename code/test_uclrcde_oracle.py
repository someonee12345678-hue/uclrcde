"""Synthetic offline tests for the LS-B Oracle helpers; no network is used."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_oracle as oracle
import uclrcde_sources as sources


class UclrcdeBatchLSBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ORACLE = CHECKED -> beacon")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsb_")
        self.root = Path(self.temp.name)
        self.db = self.root / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, "MATTER-SYNTH-0001", "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )

    def tearDown(self):
        self.temp.cleanup()

    def add_doc(self, doc_id="DOC-SYNTH-1", title="Synthetic source", text="Synthetic rule alpha is recorded."):
        return core.ingest_and_lock_legal_source_document(
            self.db, "MATTER-SYNTH-0001", doc_id, title, text, "PUBLIC_LAW"
        )

    def guide(self, folder_name="bc-sc-made-up-form", name=None, include_rules_date=True, body=None):
        folder = self.root / folder_name
        folder.mkdir(parents=True, exist_ok=True)
        shown_name = name if name is not None else folder_name
        metadata = 'metadata:\n  rules-current-to: "2026-11-04"\n' if include_rules_date else "metadata:\n  author: \"Synthetic guide\"\n"
        content = (
            "---\n"
            f"name: {shown_name}\n"
            "description: Made-up British Columbia procedure guide.\n"
            f"{metadata}"
            "---\n"
            + ((body if body is not None else "Use the official form instructions.\n"))
        )
        (folder / "SKILL.md").write_text(content, encoding="utf-8")
        return folder

    def package(self, phrases=("Synthetic rule alpha",), docs=None, question="What does the synthetic source say?", max_chars=24000):
        if docs:
            for item in docs:
                self.add_doc(*item)
        return oracle.build_prompt_package(
            self.db,
            "MATTER-SYNTH-0001",
            self.guide(),
            list(phrases),
            question,
            max_chars=max_chars,
        )

    def answer_text(self, package, claims, not_in=None, missing=None):
        return json.dumps(
            {
                "claims": claims,
                "not_in_my_files": not_in or [],
                "missing_from_document": missing or [],
                "rules_version_used": "2026-11-04",
            }
        )

    def claim(self, package, n=1, says="The synthetic source contains this point.", exact="Synthetic rule alpha", pinpoint=None):
        passage = next(item for item in package["passages"] if item["n"] == n)
        return {
            "says": says,
            "source": n,
            "exact_words": exact,
            "pinpoint": pinpoint if pinpoint is not None else passage["pinpoint"],
        }

    def test_lsb01_only_whole_word_quote_matches_pass_and_keep_original_offsets(self):
        self.assertFalse(sources.verify_quote_in_passage("the file", "The filed claim was late.")["verified"])
        found = sources.verify_quote_in_passage("the file", "See the file, please.")
        self.assertTrue(found["verified"])
        self.assertEqual("See the file, please."[found["char_offset"]:found["end_offset"]], found["original_text"])
        curved = "A “safe—quote”\u00a0is here."
        normalized = sources.verify_quote_in_passage('a "safe-quote" is here.', curved)
        self.assertTrue(normalized["verified"])
        self.assertEqual(curved[normalized["char_offset"]:normalized["end_offset"]], normalized["original_text"])
        self.add_doc(text="The filed claim was late.")
        self.assertFalse(sources.verify_quote_in_locked_document(self.db, "DOC-SYNTH-1", "the file")["verified"])

    def test_lsb01_empty_quote_is_still_rejected(self):
        for value in ("", "   ", None):
            with self.subTest(quote=value), self.assertRaises(ValueError):
                sources.verify_quote_in_passage(value, "Synthetic text.")

    def test_lsb02_finds_citations_with_exact_offsets_normalization_and_malformed_status(self):
        text = "Start 2099   bcca 9999, then 2099 BCZZ 1, then 2101 SCC 100000."
        found = oracle.find_canadian_citations(text)
        self.assertEqual(len(found), 3)
        self.assertEqual(text[found[0]["start"]:found[0]["end"]], "2099   bcca 9999")
        self.assertEqual(found[0]["citation"], "2099   bcca 9999")
        self.assertEqual(found[0]["normalized"], "2099 BCCA 9999")
        self.assertEqual(found[0]["status"], "FORMAT_OK")
        self.assertEqual(found[1]["status"], "MALFORMED")
        self.assertEqual(found[2]["status"], "MALFORMED")
        self.assertEqual((found[0]["year"], found[0]["court"], found[0]["number"]), (2099, "BCCA", 9999))

    def test_lsb02_library_check_never_calls_unlocked_or_malformed_citations_found(self):
        self.add_doc(doc_id="A2AJ:2099 BCCA 9999", title="Roe v. Doe (made-up), 2099 BCCA 9999", text="Synthetic law passage.")
        text = "See 2099 BCCA 9999 and 2099 BCZZ 1."
        result = oracle.check_citations_in_library(self.db, text)
        self.assertEqual([item["status"] for item in result], ["FOUND_LOCKED", "MALFORMED"])
        self.assertEqual(result[0]["normalized"], "2099 BCCA 9999")
        self.assertEqual(oracle.check_citations_in_library(self.db, "2098 SCC 17")[0]["status"], "NOT_IN_LIBRARY")
        with self.assertRaisesRegex(ValueError, "64,000"):
            oracle.find_canadian_citations("x" * 64001)
        with self.assertRaises(ValueError):
            oracle.find_canadian_citations(None)

    def test_lsb03_builds_five_part_package_from_guide_and_two_locked_documents(self):
        first = "First source says Synthetic rule alpha applies."
        second = "Second source says Synthetic rule beta applies."
        self.add_doc("DOC-SYNTH-1", "Made-up source one", first)
        self.add_doc("DOC-SYNTH-2", "Made-up source two", second)
        sources._ensure_tables(self.db)
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license, license_layers, noncommercial, label, fetched_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("DOC-SYNTH-1", "2099 BCCA 9999", "LEGISLATION-BC", "https://laws.example.invalid/x", "Synthetic licence", "{}", 0, "Synthetic source label", "2099-01-01T00:00:00+00:00"),
                )
        finally:
            conn.close()
        package = oracle.build_prompt_package(
            self.db, "MATTER-SYNTH-0001", self.guide(), ["Synthetic rule alpha", "Synthetic rule beta"],
            "What do the made-up sources say?",
        )
        self.assertEqual(package["status"], "READY")
        self.assertEqual(len(package["passages"]), 2)
        self.assertEqual(len(package["package_sha256"]), 64)
        ordered = [package["package_text"].index(head) for head in ("RULES CARD\n", "GUIDE PAGE\n", "PASSAGES\n", "QUESTION\n", "ANSWER FORM\n")]
        self.assertEqual(ordered, sorted(ordered))
        self.assertIn(oracle.RULES_CARD, package["package_text"])
        self.assertIn("Use the official form instructions.", package["package_text"])
        self.assertIn(oracle.BC_KPL_STATEMENT, package["package_text"])
        self.assertEqual(set(json.loads(oracle.ANSWER_FORM)), {"claims", "not_in_my_files", "missing_from_document", "rules_version_used"})
        self.assertEqual(oracle.source_notice_for(self.db, "DOC-SYNTH-2"), "Your own document")

    def test_lsb03_refuses_bad_guide_question_prediction_missing_evidence_and_oversize(self):
        self.add_doc(text="Synthetic rule alpha applies.")
        bad_name = self.guide(name="Wrong_name")
        with self.assertRaisesRegex(ValueError, "guide name"):
            oracle.load_guide_page(bad_name)
        no_date = self.guide(folder_name="bc-sc-no-date", include_rules_date=False)
        with self.assertRaisesRegex(ValueError, "rules-current-to"):
            oracle.load_guide_page(no_date)
        question = oracle.build_prompt_package(
            self.db, "MATTER-SYNTH-0001", self.guide(), ["Synthetic rule alpha"],
            "Please review person@example.com and explain the rule.",
        )
        self.assertEqual(question["status"], "NEEDS_EDIT")
        self.assertIn("email address", question["remove"])
        predicted = oracle.build_prompt_package(
            self.db, "MATTER-SYNTH-0001", self.guide(), ["Synthetic rule alpha"], "Will I win?",
        )
        self.assertEqual(predicted["status"], "REFUSED_PREDICTION")
        missing = oracle.build_prompt_package(
            self.db, "MATTER-SYNTH-0001", self.guide(), ["phrase absent from all files"], "What is the procedure?",
        )
        self.assertEqual(missing["status"], "REFUSED_NO_EVIDENCE")
        narrow = oracle.build_prompt_package(
            self.db, "MATTER-SYNTH-0001", self.guide(), ["Synthetic rule alpha"], "What is the procedure?", max_chars=20,
        )
        self.assertEqual(narrow["status"], "NARROW_EVIDENCE")
        self.assertGreater(narrow["chars"], narrow["max_chars"])

    def test_lsb04_checks_reply_claims_and_returns_partial_with_failed_rule_names(self):
        self.add_doc("DOC-SYNTH-1", "Synthetic source one", "Synthetic rule alpha appears here.")
        self.add_doc("DOC-SYNTH-2", "Synthetic source two", "Synthetic rule beta appears here.")
        package = self.package(("Synthetic rule alpha", "Synthetic rule beta"))
        good = self.claim(package, 1)
        bad = self.claim(package, 2, exact="invented quote")
        result = oracle.check_answer(self.db, package, self.answer_text(package, [good, bad]))
        self.assertEqual(result["status"], "PARTLY_CHECKED")
        self.assertEqual([item["status"] for item in result["claims"]], ["CHECKED", "NOT_VERIFIED"])
        self.assertIn("CHECK_2_EXACT_WORDS", result["claims"][1]["reasons"])
        self.assertEqual(result["not_in_my_files"], [])
        self.assertEqual(result["missing_from_document"], [])
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_lsb04_withholds_form_error_bad_source_bad_pinpoint_and_unchecked_citation(self):
        self.add_doc("DOC-SYNTH-1", "Synthetic source one", "Synthetic rule alpha appears here.")
        self.add_doc("DOC-SYNTH-2", "Synthetic source two", "Synthetic rule beta appears here.")
        package = self.package(("Synthetic rule alpha", "Synthetic rule beta"))
        prose = oracle.check_answer(self.db, package, "Here is some prose, not JSON.")
        self.assertEqual((prose["status"], prose["reason"]), ("WITHHELD", "FORM_ERROR"))
        bad_source = self.claim(package, 1)
        bad_source["source"] = 9
        source_result = oracle.check_answer(self.db, package, self.answer_text(package, [bad_source]))
        self.assertEqual(source_result["status"], "WITHHELD")
        self.assertIn("CHECK_1_SOURCE", source_result["reasons"][0]["reasons"])
        wrong_pinpoint = self.claim(package, 1, pinpoint="line 999, characters 1–2")
        pin_result = oracle.check_answer(self.db, package, self.answer_text(package, [wrong_pinpoint]))
        self.assertIn("CHECK_3_PINPOINT", pin_result["reasons"][0]["reasons"])
        bad_citation = self.claim(package, 1, says="This cites 2099 BCZZ 1.")
        cite_result = oracle.check_answer(self.db, package, self.answer_text(package, [bad_citation]))
        self.assertIn("CHECK_5_CITATIONS", cite_result["reasons"][0]["reasons"])

    def test_lsb04_fails_law_outside_dates_and_only_saves_checked_claims_with_initials(self):
        text = "Synthetic rule alpha appears here."
        self.add_doc("DOC-SYNTH-1", "Synthetic source one", text)
        sources.record_law_section_dates(
            self.db, "DOC-SYNTH-1", "section 1", "2020-01-01", "2020-12-31",
            "https://laws.example.invalid/synthetic", "Owner",
        )
        package = self.package(("Synthetic rule alpha",))
        checked_reply = self.answer_text(package, [self.claim(package)])
        date_result = oracle.check_answer(self.db, package, checked_reply, event_date="2021-01-01")
        self.assertEqual(date_result["status"], "WITHHELD")
        self.assertIn("CHECK_4_IN_FORCE_DATE", date_result["reasons"][0]["reasons"])
        good_result = oracle.check_answer(self.db, package, checked_reply, event_date="2020-06-01")
        self.assertEqual(good_result["status"], "CHECKED")
        with self.assertRaisesRegex(ValueError, "CHECKED"):
            oracle.save_verified_note(self.db, "MATTER-SYNTH-0001", {"status": "NOT_VERIFIED"}, "JR")
        with self.assertRaisesRegex(ValueError, "initials"):
            oracle.save_verified_note(self.db, "MATTER-SYNTH-0001", good_result["claims"][0], "")
        saved = oracle.save_verified_note(self.db, "MATTER-SYNTH-0001", good_result["claims"][0], "JR")
        self.assertEqual(saved["claim_text"], "The synthetic source contains this point.")
        self.assertEqual(saved["confirmed_by"], "JR")
        listed = oracle.list_verified_notes(self.db, "MATTER-SYNTH-0001")
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["package_sha256"], package["package_sha256"])

    def test_lsb05_reordering_detects_persuasion_and_prediction_phrases(self):
        seen = []

        def flips(parts):
            seen.append(list(parts))
            return "FIRST_LABEL" if len(seen) == 1 else "SECOND_LABEL"

        unstable = oracle.ask_twice_order_swapped(["passage one", "passage two"], flips)
        self.assertEqual(unstable["status"], "UNSTABLE")
        self.assertIsNone(unstable["label"])
        self.assertEqual(seen[1], ["passage two", "passage one"])
        self.assertNotIn("FIRST_LABEL", seen[1])
        stable = oracle.ask_twice_order_swapped(["passage one", "passage two"], lambda parts: "same label")
        self.assertEqual(stable, {"status": "STABLE", "label": "same label"})
        predictions = (
            "Will I win?", "What is my chance of winning?", "What are my chances of winning?",
            "Am I likely to win?", "What are the odds?", "How will the judge respond?",
            "This judge usually dismisses it?", "What will the judge decide?",
        )
        self.assertTrue(all(oracle.is_prediction_request(item) for item in predictions))
        self.assertFalse(oracle.is_prediction_request("When is my response due?"))

    def test_lsb05_rejects_invalid_parts_and_ask_callable(self):
        with self.assertRaises(ValueError):
            oracle.ask_twice_order_swapped("not a list", lambda parts: "x")
        with self.assertRaises(ValueError):
            oracle.ask_twice_order_swapped(["synthetic text"], None)


if __name__ == "__main__":
    unittest.main()
