"""Synthetic offline tests for UCLRCDE legal-source helpers.

HTTP is restricted to a mock server on 127.0.0.1. Run from code/ with
python3 test_uclrcde_sources.py.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import uclrcde_core as core
import uclrcde_sources as sources


class _A2AJMockHandler(BaseHTTPRequestHandler):
    request_count = 0
    paths = []
    mode = "normal"

    def log_message(self, format, *args):
        return

    def do_GET(self):
        type(self).request_count += 1
        type(self).paths.append(self.path)
        if self.mode == "garbled":
            body = "{not-json"
        elif self.mode == "no_results":
            body = json.dumps({"items": []})
        elif self.path.startswith("/search"):
            body = json.dumps({"results": [{
                "dataset": "synthetic-law-set",
                "citation_en": "2099 BCCA 9999",
                "name_en": "Roe v. Doe (made-up)",
                "document_date_en": "2099-01-02",
                "url_en": "https://law.example.invalid/case/2099-9999",
                "upstream_license": "Non-commercial synthetic terms",
                "score": 0.75,
            }]})
        elif self.path.startswith("/fetch"):
            result = {
                "dataset": "synthetic-law-set",
                "citation_en": "2099 BCCA 9999",
                "name_en": "Roe v. Doe (made-up)",
                "document_date_en": "2099-01-02",
                "url_en": "https://law.example.invalid/case/2099-9999",
                "source_url_en": "https://law.example.invalid/act/family/section/1",
                "upstream_license": "Non-commercial synthetic terms",
                "score": 0.75,
                "unofficial_text_en": "Synthetic public-law document. Section 1 says family care is recorded.",
            }
            if self.mode == "empty_text":
                result["unofficial_text_en"] = " "
            if self.mode == "wrong_citation":
                result["citation_en"] = "2099 BCCA 8888"
            results = [result, dict(result)] if self.mode == "multiple" else [result]
            body = json.dumps({"results": results})
        else:
            self.send_response(404)
            self.end_headers()
            return
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class _Clock:
    def __init__(self, current=1_800_000_000.0):
        self.current = current
        self.sleeps = []

    def __call__(self):
        return self.current

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.current += seconds


class UclrcdeBatchLSATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _A2AJMockHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"
        print("Canary check: LAW = SOURCE -> keystone")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsa_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, "MATTER-SYNTH-0001", "Roe v. Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        _A2AJMockHandler.request_count = 0
        _A2AJMockHandler.paths = []
        _A2AJMockHandler.mode = "normal"
        self.clock = _Clock()
        with sources._RATE_LOCK:
            sources._RATE_STATE.update(day=None, count=0, last_request=None)

    def tearDown(self):
        self.temp.cleanup()

    def add_doc(self, doc_id="DOC-SYNTH-1", text="Synthetic source text."):
        return core.ingest_and_lock_legal_source_document(
            self.db, "MATTER-SYNTH-0001", doc_id, "Synthetic source title", text, "PUBLIC_LAW"
        )

    def test_lsa01_normalizes_typography_spacing_and_maps_expansions(self):
        passage = "A “safe—quote”\u00a0for section."
        quote = 'a "safe-quote" for section.'
        result = sources.verify_quote_in_passage(quote, passage)
        self.assertTrue(result["verified"])
        self.assertEqual(passage[result["char_offset"]:result["end_offset"]], result["original_text"])
        self.assertEqual(result["original_text"], passage)
        normalized, mapping = sources.normalize_for_quote_match("ﬁ Straße")
        self.assertEqual(normalized, "fi strasse")
        self.assertEqual(mapping[0:2], [0, 0])
        self.assertEqual(mapping[7:9], [6, 6])

    def test_lsa01_rejects_changed_words_empty_quote_and_tampered_locked_document(self):
        self.assertEqual(sources.verify_quote_in_passage("different phrase", "Synthetic source text."), {"verified": False, "status": "NOT_FOUND"})
        with self.assertRaises(ValueError):
            sources.verify_quote_in_passage("  ", "Synthetic source text.")
        self.add_doc(text="Synthetic exact phrase in a locked record.")
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute("UPDATE source_documents SET raw_text = ? WHERE doc_id = ?", ("Synthetic altered phrase.", "DOC-SYNTH-1"))
        finally:
            conn.close()
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            sources.verify_quote_in_locked_document(self.db, "DOC-SYNTH-1", "Synthetic exact phrase")

    def test_lsa02_refuses_without_evidence_and_never_calls_writer(self):
        calls = []
        result = sources.build_evidence_first_answer(
            self.db, "MATTER-SYNTH-0001", ["missing phrase"], ["uncovered point"],
            writer=lambda evidence, phrases: calls.append((evidence, phrases)) or "draft",
        )
        self.assertEqual(result["status"], "REFUSED_NO_EVIDENCE")
        self.assertEqual(result["evidence"], [])
        self.assertEqual(result["writer_calls"], 0)
        self.assertEqual(calls, [])
        self.assertEqual(result["does_not_address"], ["uncovered point"])
        self.assertIs(result["needs_person_confirmation"], True)
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_lsa02_highlights_exact_offsets_and_checks_writer_citations_and_quotes(self):
        text = "Opening. Synthetic exact phrase is supported here."
        self.add_doc(text=text)
        good = sources.build_evidence_first_answer(
            self.db, "MATTER-SYNTH-0001", ["Synthetic exact phrase"], ["absent subject"],
            writer=lambda evidence, phrases: 'The record says "Synthetic exact phrase" [1] [9].', context_chars=5,
        )
        item = good["evidence"][0]
        self.assertEqual(text[item["char_offset"]:item["end_offset"]], "Synthetic exact phrase")
        self.assertEqual(good["status"], "OK")
        self.assertEqual(good["writer_calls"], 1)
        self.assertEqual(good["removed_markers"], ["[9]"])
        self.assertEqual(good["does_not_address"], ["absent subject"])
        invented = sources.build_evidence_first_answer(
            self.db, "MATTER-SYNTH-0001", ["Synthetic exact phrase"],
            writer=lambda evidence, phrases: 'The record says "invented wording" [1].',
        )
        self.assertEqual(invented["status"], "NEEDS_REVIEW")
        self.assertEqual(invented["unverified_quotes"], ["invented wording"])
        invalid_only = sources.build_evidence_first_answer(
            self.db, "MATTER-SYNTH-0001", ["Synthetic exact phrase"],
            writer=lambda evidence, phrases: "A result [9].",
        )
        self.assertEqual(invalid_only["status"], "NOT_FOUND")
        self.assertNotIn("draft", invalid_only)

    def test_lsa02_rejects_invalid_limits_and_writer(self):
        for kwargs in ({"max_items": 0}, {"context_chars": -1}, {"writer": "not callable"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                sources.build_evidence_first_answer(self.db, "MATTER-SYNTH-0001", ["phrase"], **kwargs)

    def test_lsa03_reports_all_point_in_time_states_from_person_entered_periods(self):
        self.add_doc()
        first = sources.record_law_section_dates(
            self.db, "DOC-SYNTH-1", "section 1", "2020-01-01", "2022-12-31",
            "https://laws.example.invalid/synthetic/point-in-time", "Owner",
        )
        sources.record_law_section_dates(
            self.db, "DOC-SYNTH-1", "section 1", "2024-01-01", None,
            "https://laws.example.invalid/synthetic/current", "Owner",
        )
        self.assertEqual(first["entered_by"], "Owner")
        self.assertEqual(sources.check_section_in_force_on(self.db, "DOC-SYNTH-1", "section 1", "2019-01-01")["status"], "NOT_YET_IN_FORCE")
        in_force = sources.check_section_in_force_on(self.db, "DOC-SYNTH-1", "section 1", "2021-07-01")
        self.assertEqual(in_force["status"], "IN_FORCE")
        self.assertIsNone(in_force["warning"])
        self.assertEqual(sources.check_section_in_force_on(self.db, "DOC-SYNTH-1", "section 1", "2023-06-01")["status"], "NO_LONGER_IN_FORCE")
        unchecked = sources.check_section_in_force_on(self.db, "DOC-SYNTH-1", "section 9", "2023-06-01")
        self.assertEqual(unchecked["status"], "DATE_NOT_CHECKED")
        self.assertTrue(unchecked["warning"])

    def test_lsa03_refuses_bad_dates_overlaps_unlocked_docs_and_non_https_sources(self):
        self.add_doc()
        valid = {"source_url": "https://laws.example.invalid/synthetic", "entered_by": "Owner"}
        sources.record_law_section_dates(self.db, "DOC-SYNTH-1", "s. 1", "2020-01-01", "2021-12-31", **valid)
        with self.assertRaises(ValueError):
            sources.record_law_section_dates(self.db, "DOC-SYNTH-1", "s. 1", "2026-02-30", **valid)
        with self.assertRaisesRegex(ValueError, "earlier"):
            sources.record_law_section_dates(self.db, "DOC-SYNTH-1", "s. 1", "2024-01-01", "2023-12-31", **valid)
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            sources.record_law_section_dates(self.db, "DOC-SYNTH-1", "s. 1", "2020-01-01", source_url="http://laws.example.invalid/x", entered_by="Owner")
        with self.assertRaisesRegex(ValueError, "overlaps"):
            sources.record_law_section_dates(self.db, "DOC-SYNTH-1", "s. 1", "2020-01-01", "2025-01-01", **valid)
        with self.assertRaisesRegex(ValueError, "not a locked"):
            sources.record_law_section_dates(self.db, "DOC-SYNTH-404", "s. 1", "2020-01-01", **valid)
        with self.assertRaises(ValueError):
            sources.record_law_section_dates(self.db, "DOC-SYNTH-1", "s. 1", "2020-01-01", source_url=valid["source_url"], entered_by="")

    def test_lsa04_selects_act_before_searching_its_locked_sections(self):
        family = "Family Act passage: family care schedule is described in section 1."
        vehicle = "Vehicle Act passage: traffic speed rules are described in section 2."
        self.add_doc("DOC-FAMILY-1", family)
        self.add_doc("DOC-VEHICLE-1", vehicle)
        sources.register_act(self.db, "ACT-FAMILY", "Family Arrangements Act (made-up)", "Family care schedule arrangements.", "Owner", ["DOC-FAMILY-1"])
        sources.register_act(self.db, "ACT-VEHICLE", "Road Rules Act (made-up)", "Vehicle traffic and speed rules.", "Owner", ["DOC-VEHICLE-1"])
        result = sources.two_step_law_search(self.db, "MATTER-SYNTH-0001", "family care schedule")
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["act_id"], "ACT-FAMILY")
        self.assertEqual(result["doc_ids"], ["DOC-FAMILY-1"])

    def test_lsa04_equal_acts_clarify_no_match_and_bad_input(self):
        self.add_doc("DOC-FAMILY-1", "family care section synthetic text")
        common = "family care arrangement"
        sources.register_act(self.db, "ACT-A", "Family Plan Act (made-up)", common, "Owner", ["DOC-FAMILY-1"])
        sources.register_act(self.db, "ACT-B", "Family Support Act (made-up)", common, "Owner", ["DOC-FAMILY-1"])
        tied = sources.two_step_law_search(self.db, "MATTER-SYNTH-0001", "family care")
        self.assertEqual(tied["status"], "CLARIFY")
        self.assertEqual(tied["doc_ids"], [])
        self.assertEqual(tied["question"], "Is this about Family Plan Act (made-up) or Family Support Act (made-up)?")
        self.assertEqual(sources.two_step_law_search(self.db, "MATTER-SYNTH-0001", "unicorn asteroid")["status"], "NO_ACT_MATCH")
        with self.assertRaises(ValueError):
            sources.two_step_law_search(self.db, "MATTER-SYNTH-0001", "   ")
        with self.assertRaisesRegex(ValueError, "locked"):
            sources.register_act(self.db, "ACT-BAD", "Made-up Act", "some summary", "Owner", ["DOC-MISSING"])

    def test_lsa05_disabled_approval_privacy_and_terms_gates_send_zero_requests(self):
        default_settings = {"a2aj_enabled": False, "a2aj_terms_checked_on": "2026-11-04"}
        disabled = sources.a2aj_search("family law", default_settings, base_url=self.base_url)
        self.assertEqual(disabled["status"], "DISABLED")
        self.assertEqual(disabled["would_send"]["params"]["query"], "family law")
        no_terms = sources.a2aj_search("family law", {"a2aj_enabled": True}, approved_by_person=True, base_url=self.base_url)
        self.assertEqual(no_terms["status"], "NEEDS_APPROVAL")
        no_person = sources.a2aj_search("family law", {"a2aj_enabled": True, "a2aj_terms_checked_on": "2026-11-04"}, base_url=self.base_url)
        self.assertEqual(no_person["status"], "NEEDS_APPROVAL")
        settings = {"a2aj_enabled": True, "a2aj_terms_checked_on": "2026-11-04"}
        bad_queries = [
            ("person@example.com", (), "PUBLIC_LAW"),
            ("123 Example Road family law", (), "PUBLIC_LAW"),
            ("phone 555-010-0100", (), "PUBLIC_LAW"),
            ("search /private/files/record", (), "PUBLIC_LAW"),
            ("case lookup", (), "CASE_FILE"),
            ("Roe family case", ("Roe",), "PUBLIC_LAW"),
            ("x" * 201, (), "PUBLIC_LAW"),
        ]
        for query, blocked, kind in bad_queries:
            with self.subTest(query=query[:25]):
                self.assertFalse(sources.check_public_law_query(query, blocked, kind)["allowed"])
                result = sources.a2aj_search(query, settings, True, base_url=self.base_url, blocked_terms=blocked, data_class=kind)
                self.assertEqual(result["status"], "REFUSED")
        self.assertEqual(_A2AJMockHandler.request_count, 0)

    def test_lsa05_approved_search_uses_expected_get_shape_and_rate_limit(self):
        settings = {"a2aj_enabled": True, "a2aj_terms_checked_on": "2026-11-04", "a2aj_daily_cap": 10}
        first = sources.a2aj_search("family law", settings, True, base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep)
        second = sources.a2aj_search("family law", settings, True, base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep)
        self.assertEqual(first[0]["citation"], "2099 BCCA 9999")
        self.assertEqual(first[0]["upstream_license"], "Non-commercial synthetic terms")
        params = parse_qs(urlsplit(_A2AJMockHandler.paths[0]).query)
        self.assertEqual(params["query"], ["family law"])
        self.assertEqual(params["search_type"], ["full_text"])
        self.assertEqual(params["doc_type"], ["cases"])
        self.assertEqual(params["size"], ["10"])
        self.assertEqual(len(second), 1)
        self.assertEqual(self.clock.sleeps, [1.0])
        self.assertEqual(_A2AJMockHandler.request_count, 2)
        remote_http = sources.a2aj_search("family law", settings, True, base_url="http://example.invalid")
        self.assertEqual(remote_http["status"], "REFUSED")

    def test_lsa05_daily_cap_refuses_without_an_extra_request(self):
        settings = {"a2aj_enabled": True, "a2aj_terms_checked_on": "2026-11-04", "a2aj_daily_cap": 1}
        first = sources.a2aj_search("family law", settings, True, base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep)
        second = sources.a2aj_search("family law", settings, True, base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep)
        self.assertIsInstance(first, list)
        self.assertEqual(second["status"], "DAILY_CAP_REACHED")
        self.assertEqual(_A2AJMockHandler.request_count, 1)

    def test_lsa05_wrong_reply_shapes_garbled_json_and_multi_fetch_lock_nothing(self):
        settings = {"a2aj_enabled": True, "a2aj_terms_checked_on": "2026-11-04"}
        _A2AJMockHandler.mode = "no_results"
        wrong_shape = sources.a2aj_search("family law", settings, True, base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep)
        self.assertEqual(wrong_shape["status"], "REFUSED")
        _A2AJMockHandler.mode = "garbled"
        garbled = sources.a2aj_search("family law", settings, True, base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep)
        self.assertEqual(garbled["status"], "REFUSED")
        _A2AJMockHandler.mode = "multiple"
        multiple = sources.fetch_and_lock_a2aj_document(
            self.db, "MATTER-SYNTH-0001", "2099 BCCA 9999", settings, True,
            base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep,
        )
        self.assertEqual(multiple["status"], "REFUSED")
        self.assertEqual(core.search_locked_documents(self.db, "MATTER-SYNTH-0001", "Synthetic public-law document"), [])

    def test_lsa05_z_fetch_locks_one_unofficial_copy_with_license_and_offline_search(self):
        settings = {"a2aj_enabled": True, "a2aj_terms_checked_on": "2026-11-04"}
        result = sources.fetch_and_lock_a2aj_document(
            self.db, "MATTER-SYNTH-0001", "2099 BCCA 9999", settings, True,
            base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep,
        )
        self.assertEqual(result["status"], "LOCKED")
        self.assertEqual(result["document"]["doc_id"], "A2AJ:2099 BCCA 9999")
        self.assertEqual(result["provenance"]["label"], "Unofficial copy — check against the court or BC Laws page.")
        self.assertTrue(result["provenance"]["noncommercial"])
        layers = json.loads(result["provenance"]["license_layers"])
        self.assertEqual(layers["text"], "Non-commercial synthetic terms")
        self.server.shutdown()
        self.assertEqual(core.search_locked_documents(self.db, "MATTER-SYNTH-0001", "family care is recorded"), ["A2AJ:2099 BCCA 9999"])
        conn = core.open_uclrcde_db(self.db)
        try:
            row = conn.execute("SELECT upstream_license, label, noncommercial FROM source_provenance WHERE doc_id = ?", ("A2AJ:2099 BCCA 9999",)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row, ("Non-commercial synthetic terms", "Unofficial copy — check against the court or BC Laws page.", 1))


if __name__ == "__main__":
    unittest.main()
