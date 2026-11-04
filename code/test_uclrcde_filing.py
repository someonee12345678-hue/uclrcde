"""Synthetic offline tests for Batch LS-C (page reader, federal law, filing checks).

Made-up data only. HTTP goes only to a pretend server on 127.0.0.1. Run from
code/ with python3 test_uclrcde_filing.py.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uclrcde_core as core
import uclrcde_filing as filing
import uclrcde_oracle as oracle
import uclrcde_sources as sources


MADE_UP_ACT = """<?xml version="1.0" encoding="UTF-8"?>
<Statute xmlns:lims="http://justice.gc.ca/lims" lims:current-date="2099-01-15" in-force="yes" xml:lang="en">
  <Identification>
    <ShortTitle status="official">Made-Up Fairness Act</ShortTitle>
    <Chapter><ConsolidatedNumber official="yes">Z-99.9</ConsolidatedNumber></Chapter>
  </Identification>
  <Body>
    <Heading level="1"><TitleText>Short Title</TitleText></Heading>
    <Section lims:inforce-start-date="2098-01-01" lims:lastAmendedDate="2098-06-01">
      <MarginalNote>Short title</MarginalNote>
      <Label>1</Label>
      <Text>This Act may be cited as the Made-Up Fairness Act.</Text>
    </Section>
    <Section lims:inforce-start-date="2098-03-01">
      <MarginalNote>Notice to parties</MarginalNote>
      <Label>2</Label>
      <Subsection><Label>(1)</Label><Text>A <DefinedTermEn>party</DefinedTermEn> must give written notice within 30 days.</Text></Subsection>
    </Section>
  </Body>
</Statute>
"""


class _JusticeLawsHandler(BaseHTTPRequestHandler):
    request_count = 0
    paths = []
    mode = "normal"

    def log_message(self, format, *args):
        return

    def do_GET(self):
        type(self).request_count += 1
        type(self).paths.append(self.path)
        body = MADE_UP_ACT
        if self.mode == "doctype":
            body = body.replace("<Statute ", '<!DOCTYPE Statute [<!ENTITY x "made-up">]>\n<Statute ', 1)
        elif self.mode == "wrong_root":
            body = body.replace("<Statute ", "<Regulation ", 1).replace("</Statute>", "</Regulation>")
        elif self.mode == "wrong_chapter":
            body = body.replace(">Z-99.9<", ">Z-99.8<")
        elif self.mode == "duplicate_label":
            body = body.replace("<Label>2</Label>", "<Label>1</Label>")
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class _Clock:
    def __init__(self, current=5_000.0):
        self.current = current
        self.sleeps = []

    def __call__(self):
        return self.current

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.current += seconds


def _liteparse(pages):
    return json.dumps({"pages": pages})


def _page(number, text, items=None):
    page = {"page": number, "width": 612, "height": 792, "text": text}
    page["text_items"] = items if items is not None else [{"text": text[:20], "x": 72, "y": 200, "width": 150, "height": 12}]
    return page


class UclrcdeBatchLSCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _JusticeLawsHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"
        print("Canary check: RECEIPT = SOURCES -> ledger")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsc_")
        self.root = Path(self.temp.name)
        self.db = self.root / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, "MATTER-SYNTH-0001", "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        _JusticeLawsHandler.request_count = 0
        _JusticeLawsHandler.paths = []
        _JusticeLawsHandler.mode = "normal"
        self.clock = _Clock()
        with sources._JUSTICE_LAWS_RATE_LOCK:
            sources._JUSTICE_LAWS_RATE_STATE.update(day=None, count=0, last_request=None)
        self.settings = {"justice_laws_enabled": True}

    def tearDown(self):
        self.temp.cleanup()

    # Helpers -------------------------------------------------------------

    def count(self, sql, params=()):
        conn = sqlite3.connect(str(self.db))
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (sql.split(" FROM ")[1].split()[0],)
            ).fetchone()
            return conn.execute(sql, params).fetchone()[0] if exists else 0
        finally:
            conn.close()

    def lock(self, doc_id, title, text, source_type="PUBLIC_LAW"):
        return core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0001", doc_id, title, text, source_type)

    def fetch(self, settings=None, approved=True, chapter="Z-99.9"):
        return sources.fetch_and_lock_federal_act(
            self.db, "MATTER-SYNTH-0001", chapter, self.settings if settings is None else settings,
            approved_by_person=approved, base_url=self.base_url, clock=self.clock, sleep=self.clock.sleep,
        )

    def guide(self):
        folder = self.root / "bc-sc-made-up-form"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(
            "---\nname: bc-sc-made-up-form\ndescription: Made-up British Columbia procedure guide.\n"
            'metadata:\n  rules-current-to: "2026-11-04"\n---\nUse the official form instructions.\n',
            encoding="utf-8",
        )
        return folder

    def add_case(self):
        self.lock(
            "CASE-SYNTH-9999",
            "Jane Roe v. John Doe, 2099 BCCA 9999 (made-up)",
            "Made-up reasons. At para. 4 the court said the response deadline must be read fairly.",
            "CASE_LAW",
        )

    def draft(self, text, authorities=None, signed_off=True, doc_type="BRIEF"):
        if authorities is None:
            authorities = [
                {"citation": "2099 BCCA 9999", "exact_words": "the response deadline must be read fairly", "pinpoint": "para. 4"}
            ]
        return {"doc_type": doc_type, "text": text, "signed_off": signed_off, "points": [{"point": "Fair reading", "authorities": authorities}]}

    def codes(self, result):
        return [warning["code"] for warning in result["warnings"]]

    # LS-C01 --------------------------------------------------------------

    def test_lsc01_two_page_file_locks_each_page_and_a_quote_stays_on_its_page(self):
        file_text = _liteparse(
            [_page(1, "Jane Roe affidavit, page one (made-up)."), _page(2, "Exhibit A shows the made-up notice was served.")]
        )
        result = sources.lock_liteparse_pages(self.db, "MATTER-SYNTH-0001", "AFF-SYNTH-1", "Affidavit of Jane Roe", file_text)
        self.assertEqual(
            result,
            {
                "locked_pages": [{"page": 1, "doc_id": "AFF-SYNTH-1:p1"}, {"page": 2, "doc_id": "AFF-SYNTH-1:p2"}],
                "pages_without_text": [],
                "page_count": 2,
            },
        )
        self.assertTrue(sources.verify_quote_in_locked_document(self.db, "AFF-SYNTH-1:p2", "the made-up notice was served")["verified"])
        self.assertFalse(sources.verify_quote_in_locked_document(self.db, "AFF-SYNTH-1:p1", "the made-up notice was served")["verified"])
        conn = core.open_uclrcde_db(self.db)
        try:
            title, source_type = conn.execute(
                "SELECT title, source_type FROM source_documents WHERE doc_id = 'AFF-SYNTH-1:p2'"
            ).fetchone()
            rows = conn.execute("SELECT page, doc_id, width, height, item_count FROM document_pages ORDER BY page").fetchall()
        finally:
            conn.close()
        self.assertEqual((title, source_type), ("Affidavit of Jane Roe, page 2", "CASE_DOCUMENT_PAGE"))
        self.assertEqual(rows, [(1, "AFF-SYNTH-1:p1", 612.0, 792.0, 1), (2, "AFF-SYNTH-1:p2", 612.0, 792.0, 1)])
        again = sources.lock_liteparse_pages(self.db, "MATTER-SYNTH-0001", "AFF-SYNTH-1", "Affidavit of Jane Roe", file_text)
        self.assertEqual(again, result)
        self.assertEqual(self.count("SELECT COUNT(*) FROM source_documents"), 2)
        self.assertEqual(self.count("SELECT COUNT(*) FROM document_pages"), 2)

    def test_lsc01_a_page_with_empty_text_is_listed_for_ocr_and_not_locked(self):
        file_text = _liteparse([_page(1, "Made-up page text."), _page(2, "   ", items=[])])
        result = sources.lock_liteparse_pages(self.db, "MATTER-SYNTH-0001", "AFF-SYNTH-2", "Made-up affidavit", file_text)
        self.assertEqual(result["pages_without_text"], [2])
        self.assertEqual(result["locked_pages"], [{"page": 1, "doc_id": "AFF-SYNTH-2:p1"}])
        self.assertEqual(self.count("SELECT COUNT(*) FROM source_documents WHERE doc_id = 'AFF-SYNTH-2:p2'"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM document_pages WHERE page = 2 AND doc_id IS NULL"), 1)

    def test_lsc01_bad_files_and_clashes_store_nothing(self):
        bad_files = {
            "not json": "{pages: oops",
            "no pages list": json.dumps({"pages": []}),
            "missing page": json.dumps({"pages": [{"text": "Made-up text."}]}),
            "duplicate page": _liteparse([_page(1, "Made-up one."), _page(1, "Made-up two.")]),
            "non-string text": json.dumps({"pages": [{"page": 1, "text": 42}]}),
            "bad text item": _liteparse([_page(1, "Made-up text.", items=[{"text": "x", "x": "left", "y": 1, "width": 1, "height": 1}])]),
            "all empty": _liteparse([_page(1, " ", items=[]), _page(2, "\n", items=[])]),
        }
        for label, file_text in bad_files.items():
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    sources.lock_liteparse_pages(self.db, "MATTER-SYNTH-0001", "BAD-SYNTH", "Made-up file", file_text)
                self.assertEqual(self.count("SELECT COUNT(*) FROM source_documents"), 0)
                self.assertEqual(self.count("SELECT COUNT(*) FROM document_pages"), 0)
        self.lock("CLASH-SYNTH:p1", "Made-up earlier copy", "Different made-up page text.")
        clash = _liteparse([_page(1, "New made-up page text."), _page(2, "Second made-up page.")])
        with self.assertRaises(ValueError):
            sources.lock_liteparse_pages(self.db, "MATTER-SYNTH-0001", "CLASH-SYNTH", "Made-up file", clash)
        self.assertEqual(self.count("SELECT COUNT(*) FROM source_documents WHERE doc_id = 'CLASH-SYNTH:p2'"), 0)

    # LS-C02 --------------------------------------------------------------

    def test_lsc02_off_by_default_or_without_approval_and_bad_chapters_send_nothing(self):
        disabled = self.fetch(settings={})
        self.assertEqual(disabled["status"], "DISABLED")
        self.assertEqual(disabled["would_send"]["url"], self.base_url + "/eng/acts/Z-99.9.xml")
        self.assertEqual(self.fetch(approved=False)["status"], "NEEDS_APPROVAL")
        for chapter in ("person@example.com", "../x", "z-99.9", "Z-99.9\n", "ZZZ-1"):
            with self.subTest(chapter=chapter):
                with self.assertRaises(ValueError):
                    self.fetch(chapter=chapter)
        refused = sources.fetch_and_lock_federal_act(
            self.db, "MATTER-SYNTH-0001", "Z-99.9", self.settings, True, base_url="http://law.example.invalid"
        )
        self.assertEqual(refused["status"], "REFUSED")
        self.assertEqual(_JusticeLawsHandler.request_count, 0)

    def test_lsc02_approved_fetch_locks_sections_with_official_dates_and_provenance(self):
        result = self.fetch()
        self.assertEqual(result["status"], "LOCKED")
        self.assertEqual(result["doc_ids"], ["JL:Z-99.9@2099-01-15:s1", "JL:Z-99.9@2099-01-15:s2"])
        self.assertEqual(_JusticeLawsHandler.paths, ["/eng/acts/Z-99.9.xml"])
        conn = core.open_uclrcde_db(self.db)
        try:
            title, text, source_type = conn.execute(
                "SELECT title, raw_text, source_type FROM source_documents WHERE doc_id = 'JL:Z-99.9@2099-01-15:s2'"
            ).fetchone()
            provenance = conn.execute(
                "SELECT doc_id, chapter, short_title, section_label, consolidated_to, last_amended, source_url, fetched_from, licence "
                "FROM official_law_provenance ORDER BY doc_id"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(title, "Made-Up Fairness Act, s. 2 (Z-99.9)")
        self.assertEqual(text, "Notice to parties 2 (1) A party must give written notice within 30 days.")
        self.assertEqual(source_type, "CONSOLIDATED_FEDERAL_LAW")
        public = sources.JUSTICE_LAWS_XML_BASE + "/eng/acts/Z-99.9.xml"
        self.assertEqual(
            provenance,
            [
                ("JL:Z-99.9@2099-01-15:s1", "Z-99.9", "Made-Up Fairness Act", "1", "2099-01-15", "2098-06-01",
                 public, self.base_url + "/eng/acts/Z-99.9.xml", "Open Government Licence – Canada"),
                ("JL:Z-99.9@2099-01-15:s2", "Z-99.9", "Made-Up Fairness Act", "2", "2099-01-15", None,
                 public, self.base_url + "/eng/acts/Z-99.9.xml", "Open Government Licence – Canada"),
            ],
        )
        in_force = sources.check_section_in_force_on(self.db, "JL:Z-99.9@2099-01-15:s1", "1", "2099-01-01")
        self.assertEqual(in_force["status"], "IN_FORCE")
        early = sources.check_section_in_force_on(self.db, "JL:Z-99.9@2099-01-15:s2", "2", "2098-02-01")
        self.assertEqual(early["status"], "NOT_YET_IN_FORCE")

    def test_lsc02_same_consolidation_twice_is_already_locked_without_an_overlap_error(self):
        self.assertEqual(self.fetch()["status"], "LOCKED")
        again = self.fetch()
        self.assertEqual(again["status"], "ALREADY_LOCKED")
        self.assertEqual(self.count("SELECT COUNT(*) FROM law_section_dates"), 2)
        self.assertEqual(self.count("SELECT COUNT(*) FROM official_law_provenance"), 2)
        self.assertEqual(self.clock.sleeps, [1.0])

    def test_lsc02_daily_cap_stops_the_next_request(self):
        capped = {"justice_laws_enabled": True, "justice_laws_daily_cap": 1}
        self.assertEqual(self.fetch(settings=capped)["status"], "LOCKED")
        self.assertEqual(self.fetch(settings=capped)["status"], "DAILY_CAP_REACHED")
        self.assertEqual(_JusticeLawsHandler.request_count, 1)

    def test_lsc02_unsafe_or_wrong_replies_lock_nothing(self):
        expected = {"doctype": "REFUSED", "wrong_root": "FORMAT_ERROR", "wrong_chapter": "FORMAT_ERROR", "duplicate_label": "FORMAT_ERROR"}
        for mode, status in expected.items():
            with self.subTest(mode=mode):
                _JusticeLawsHandler.mode = mode
                self.assertEqual(self.fetch()["status"], status)
                self.assertEqual(self.count("SELECT COUNT(*) FROM source_documents WHERE doc_id LIKE 'JL:%'"), 0)
                self.assertEqual(self.count("SELECT COUNT(*) FROM official_law_provenance"), 0)

    def test_lsc02_preferred_copy_picks_the_official_copy_and_the_notice_says_so(self):
        official = self.fetch()["doc_ids"][0]
        self.lock("A2AJ:Z-99.9:s1", "Made-Up Fairness Act s. 1 (unofficial)", "Unofficial made-up copy of section 1.")
        self.lock("OWN-SYNTH-1", "My made-up notes", "My own made-up notes about section 1.")
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO source_provenance (doc_id, citation, dataset, source_url, upstream_license, license_layers, "
                    "noncommercial, label, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("A2AJ:Z-99.9:s1", "Z-99.9", "synthetic-law-set", "https://law.example.invalid/z-99-9",
                     "Made-up terms", "{}", 0, "Unofficial copy (made-up)", "2099-01-16T00:00:00+00:00"),
                )
        finally:
            conn.close()
        self.assertEqual(sources.preferred_copy(self.db, ["OWN-SYNTH-1", "A2AJ:Z-99.9:s1", official]), official)
        self.assertEqual(sources.preferred_copy(self.db, ["OWN-SYNTH-1", "A2AJ:Z-99.9:s1"]), "A2AJ:Z-99.9:s1")
        self.assertEqual(sources.preferred_copy(self.db, ["OWN-SYNTH-1"]), "OWN-SYNTH-1")
        for bad in ([], ["NOT-LOCKED-SYNTH"], "OWN-SYNTH-1"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    sources.preferred_copy(self.db, bad)
        self.assertEqual(
            oracle.source_notice_for(self.db, official),
            "Consolidated federal law published by Justice Canada, current to 2099-01-15. "
            "Contains information licensed under the Open Government Licence – Canada.",
        )
        self.assertEqual(oracle.source_notice_for(self.db, "OWN-SYNTH-1"), "Your own document")
        self.assertEqual(oracle.source_notice_for(self.db, "A2AJ:Z-99.9:s1"), "Unofficial copy (made-up)")

    # LS-C03 --------------------------------------------------------------

    def test_lsc03_closest_wording_finds_the_near_miss_and_never_verifies(self):
        passage = "Rule 90-2 (made-up). A respondent must file a response within 21 days after service."
        near = filing.closest_wording("must file a response within 21 day", passage)
        self.assertEqual(near["status"], "NOT_EXACT")
        self.assertEqual(near["closest_text"], "must file a response within 21 days")
        self.assertEqual(passage[near["char_offset"]:near["end_offset"]], near["closest_text"])
        self.assertEqual((near["char_offset"], near["end_offset"]), (34, 69))
        self.assertGreater(near["similarity"], 0.9)
        exact = filing.closest_wording("must file a response", passage)
        self.assertEqual(exact, {"status": "EXACT", "char_offset": 34, "end_offset": 54})
        self.assertEqual(filing.closest_wording("the moon is made of cheese", passage), {"status": "NO_CLOSE_MATCH"})
        for result in (near, exact):
            self.assertNotIn("verified", result)

    def test_lsc03_hint_is_added_while_the_claim_stays_not_verified(self):
        self.lock(
            "RULE-SYNTH-90-2",
            "Made-up Rule 90-2",
            "Rule 90-2 (made-up). A respondent must file a response within 21 days after service.",
        )
        package = oracle.build_prompt_package(
            self.db, "MATTER-SYNTH-0001", self.guide(), ["must file a response"], "When is the made-up response due?"
        )
        self.assertEqual(package["status"], "READY")
        pinpoint = package["passages"][0]["pinpoint"]

        def claim(exact):
            return {"says": "The made-up rule sets a response time.", "source": 1, "exact_words": exact, "pinpoint": pinpoint}

        def reply(*claims):
            return json.dumps({"claims": list(claims), "not_in_my_files": [], "missing_from_document": [], "rules_version_used": "2026-11-04"})

        checked = oracle.check_answer(self.db, package, reply(claim("must file a response"), claim("must file a response within 21 day")))
        self.assertEqual(checked["status"], "PARTLY_CHECKED")
        explained = filing.explain_unverified_claims(checked, package)
        self.assertEqual([item["status"] for item in explained["claims"]], ["CHECKED", "NOT_VERIFIED"])
        self.assertNotIn("hint", explained["claims"][0])
        hint = explained["claims"][1]["hint"]
        self.assertEqual(
            hint["message"], "Not an exact quote. The closest wording in the source is: must file a response within 21 days"
        )
        self.assertEqual(hint["passage"], 1)
        snippet = package["passages"][0]["snippet"]
        self.assertEqual(snippet[hint["char_offset"]:hint["end_offset"]], "must file a response within 21 days")
        self.assertNotIn("hint", checked["claims"][1])
        withheld = oracle.check_answer(self.db, package, reply(claim("must file a response within 21 day")))
        self.assertEqual(withheld["status"], "WITHHELD")
        self.assertIs(filing.explain_unverified_claims(withheld, package), withheld)

    def test_lsc03_bad_ratio_and_empty_inputs_are_refused(self):
        for ratio in (0, -0.1, 1.01, True, "0.6", None):
            with self.subTest(ratio=ratio):
                with self.assertRaises(ValueError):
                    filing.closest_wording("must file", "A party must file.", min_ratio=ratio)
        self.assertEqual(filing.closest_wording("must file", "A party must file.", min_ratio=1)["status"], "EXACT")
        for quote, passage in (("", "A party must file."), ("must file", ""), ("   ", "A party must file.")):
            with self.assertRaises(ValueError):
                filing.closest_wording(quote, passage)
        with self.assertRaises(ValueError):
            filing.explain_unverified_claims("not a result", {})

    # LS-C04 --------------------------------------------------------------

    def test_lsc04_clean_signed_draft_is_ready_only_when_a_length_limit_is_set(self):
        self.add_case()
        text = "Jane Roe relies on Roe v. Doe, 2099 BCCA 9999. The made-up deadline must be read fairly."
        ready = filing.pre_filing_check(self.db, self.draft(text), {"max_words": {"BRIEF": 200}})
        self.assertEqual(ready["status"], "READY_TO_EXPORT")
        self.assertEqual(ready["warnings"], [])
        self.assertEqual(ready["word_count"], 17)
        self.assertEqual(ready["notice"], core.LEGAL_INFORMATION_NOTICE)
        no_limit = filing.pre_filing_check(self.db, self.draft(text))
        self.assertEqual(no_limit["status"], "NEEDS_ATTENTION")
        self.assertEqual(self.codes(no_limit), ["NO_LENGTH_LIMIT_SET"])

    def test_lsc04_each_warning_is_raised_by_its_own_problem(self):
        self.add_case()
        base = "Jane Roe relies on Roe v. Doe, 2099 BCCA 9999."
        limits = {"max_words": {"BRIEF": 500}}
        untied = filing.pre_filing_check(self.db, self.draft(base + " See also 2099 BCSC 8888."), limits)
        self.assertEqual(self.codes(untied), ["UNTIED_AUTHORITY"])
        warning = untied["warnings"][0]
        self.assertEqual(warning["detail"], "remove or explain")
        self.assertEqual((base + " See also 2099 BCSC 8888.")[warning["start"]:warning["end"]], "2099 BCSC 8888")
        four = [{"citation": "2099 BCCA 9999", "exact_words": "the response deadline must be read fairly", "pinpoint": "para. 4"}] * 4
        self.assertIn("TOO_MANY_AUTHORITIES", self.codes(filing.pre_filing_check(self.db, self.draft(base, four), limits)))
        self.assertIn("TOO_LONG", self.codes(filing.pre_filing_check(self.db, self.draft(base + " One two three."), {"max_words": {"BRIEF": 10}})))
        long_sentence = " ".join(["made-up"] * 45) + "."
        long_result = filing.pre_filing_check(self.db, self.draft(base + " " + long_sentence), limits)
        self.assertEqual(self.codes(long_result), ["LONG_SENTENCE"])
        jargon = {"max_words": {"BRIEF": 500}, "jargon": {"affidavit": "a written statement sworn to be true"}}
        self.assertEqual(self.codes(filing.pre_filing_check(self.db, self.draft(base + " See my Affidavit."), jargon)), ["JARGON_UNEXPLAINED"])
        explained = base + " See my affidavit, a written statement sworn to be true."
        self.assertEqual(self.codes(filing.pre_filing_check(self.db, self.draft(explained), jargon)), [])
        tone = {"max_words": {"BRIEF": 500}, "aggressive_phrases": ["utterly outrageous"]}
        self.assertEqual(self.codes(filing.pre_filing_check(self.db, self.draft(base + " This is Utterly Outrageous."), tone)), ["TONE"])
        blocked = filing.pre_filing_check(self.db, self.draft(base, signed_off=False), limits)
        self.assertEqual(blocked["status"], "BLOCKED_NO_SIGN_OFF")

    def test_lsc04_unverified_authorities_are_flagged(self):
        self.add_case()
        text = "Jane Roe relies on Roe v. Doe, 2099 BCCA 9999."
        limits = {"max_words": {"BRIEF": 500}}
        cases = {
            "wrong words": {"citation": "2099 BCCA 9999", "exact_words": "the deadline is flexible", "pinpoint": "para. 4"},
            "no pinpoint": {"citation": "2099 BCCA 9999", "exact_words": "the response deadline must be read fairly", "pinpoint": " "},
            "no locked document": {"citation": "2099 BCCA 1234", "exact_words": "anything", "pinpoint": "para. 1"},
            "unknown doc_id": {"doc_id": "NOT-LOCKED-SYNTH", "exact_words": "anything", "pinpoint": "para. 1"},
        }
        for label, authority in cases.items():
            with self.subTest(label):
                result = filing.pre_filing_check(self.db, self.draft(text, [authority]), limits)
                self.assertIn("AUTHORITY_NOT_VERIFIED", self.codes(result))
                self.assertEqual(result["status"], "NEEDS_ATTENTION")
        by_doc = {"doc_id": "CASE-SYNTH-9999", "exact_words": "the response deadline must be read fairly", "pinpoint": "para. 4"}
        self.assertEqual(self.codes(filing.pre_filing_check(self.db, self.draft(text, [by_doc]), limits)), [])

    def test_lsc04_bad_input_is_refused(self):
        good = self.draft("Made-up text.")
        bad_drafts = ["not a draft", {**good, "text": None}, {key: value for key, value in good.items() if key != "text"}, {**good, "points": "none"}]
        for bad in bad_drafts:
            with self.assertRaises(ValueError):
                filing.pre_filing_check(self.db, bad)
        for limits in ({"max_authorities_per_point": -1}, {"max_sentence_words": 2.5}, {"max_words": {"BRIEF": -10}}, {"max_sentence_words": True}, "strict"):
            with self.subTest(limits=limits):
                with self.assertRaises(ValueError):
                    filing.pre_filing_check(self.db, good, limits)

    # LS-C05 --------------------------------------------------------------

    def test_lsc05_receipt_lists_exactly_the_given_checks_and_sources_and_matches(self):
        official = self.fetch()["doc_ids"][1]
        self.lock("OWN-SYNTH-2", "My made-up evidence", "My own made-up evidence.")
        checks = [{"name": "pre_filing_check", "status": "READY_TO_EXPORT"}, {"name": "check_answer", "status": "CHECKED"}]
        document = "Made-up response for MATTER-SYNTH-0001."
        receipt = filing.build_receipt(self.db, "MATTER-SYNTH-0001", document, [official, "OWN-SYNTH-2"], checks, "JR", "2099-02-01")
        self.assertEqual(receipt["checks"], checks)
        self.assertEqual([item["doc_id"] for item in receipt["sources"]], [official, "OWN-SYNTH-2"])
        self.assertEqual(receipt["sources"][0]["link"], sources.JUSTICE_LAWS_XML_BASE + "/eng/acts/Z-99.9.xml")
        self.assertTrue(receipt["sources"][0]["notice"].startswith("Consolidated federal law published by Justice Canada"))
        self.assertEqual(receipt["sources"][1]["link"], "own document")
        self.assertEqual(receipt["sources"][1]["notice"], "Your own document")
        self.assertEqual(receipt["statement"], filing.RECEIPT_STATEMENT)
        receipt_json = json.dumps(receipt)
        self.assertEqual(filing.verify_receipt(self.db, receipt_json, document)["status"], "MATCH")
        filing.build_receipt(self.db, "MATTER-SYNTH-0001", document, [official, "OWN-SYNTH-2"], checks, "JR", "2099-02-01")
        self.assertEqual(self.count("SELECT COUNT(*) FROM care_receipts"), 1)

    def test_lsc05_changes_to_the_document_or_receipt_are_caught_and_rows_never_change(self):
        self.lock("OWN-SYNTH-3", "My made-up evidence", "My own made-up evidence.")
        document = "Made-up response, version one."
        receipt = filing.build_receipt(self.db, "MATTER-SYNTH-0001", document, ["OWN-SYNTH-3"], [{"name": "manual", "status": "DONE"}], "JR", "2099-02-01")
        receipt_json = json.dumps(receipt)
        self.assertEqual(filing.verify_receipt(self.db, receipt_json, document[:-1] + "!")["status"], "DOCUMENT_CHANGED")
        edited = json.loads(receipt_json)
        edited["signed_by"] = "XX"
        self.assertEqual(filing.verify_receipt(self.db, json.dumps(edited), document)["status"], "RECEIPT_ALTERED")
        self.assertEqual(filing.verify_receipt(self.db, "{not json", document)["status"], "RECEIPT_ALTERED")
        other_db = self.root / "other" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(other_db, "MATTER-SYNTH-0001", "Made-up other copy", "BC", "Supreme Court", "APPLICANT")
        self.assertEqual(filing.verify_receipt(other_db, receipt_json, document)["status"], "UNKNOWN_RECEIPT")
        conn = core.open_uclrcde_db(self.db)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                with conn:
                    conn.execute("UPDATE care_receipts SET case_id = 'MATTER-SYNTH-0002'")
            with self.assertRaises(sqlite3.DatabaseError):
                with conn:
                    conn.execute("DELETE FROM care_receipts")
        finally:
            conn.close()
        self.assertEqual(self.count("SELECT COUNT(*) FROM care_receipts"), 1)

    def test_lsc05_bad_input_is_refused(self):
        self.lock("OWN-SYNTH-4", "My made-up evidence", "My own made-up evidence.")
        good = {"name": "manual", "status": "DONE"}
        args = ("MATTER-SYNTH-0001", "Made-up text.", ["OWN-SYNTH-4"], [good], "JR", "2099-02-01")
        bad_cases = {
            "unknown doc": (args[0], args[1], ["NOT-LOCKED-SYNTH"], args[3], args[4], args[5]),
            "empty initials": (args[0], args[1], args[2], args[3], "  ", args[5]),
            "not an ISO date": (args[0], args[1], args[2], args[3], args[4], "Feb 1, 2099"),
            "check without status": (args[0], args[1], args[2], [{"name": "manual"}], args[4], args[5]),
        }
        for label, bad in bad_cases.items():
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    filing.build_receipt(self.db, *bad)
        conn = sqlite3.connect(str(self.db))
        try:
            with conn:
                conn.execute("UPDATE source_documents SET raw_text = 'Tampered made-up text.' WHERE doc_id = 'OWN-SYNTH-4'")
        finally:
            conn.close()
        with self.assertRaises(ValueError):
            filing.build_receipt(self.db, *args)
        self.assertEqual(self.count("SELECT COUNT(*) FROM care_receipts"), 0)


if __name__ == "__main__":
    unittest.main()
