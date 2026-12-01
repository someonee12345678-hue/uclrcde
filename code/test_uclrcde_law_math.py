"""Synthetic LC-1 tests. Network requests stay on the local fixture server."""

import hashlib
import json
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import uclrcde_core as core
import uclrcde_court_days as court_days
import uclrcde_gold_set as gold_set
import uclrcde_law_math as law
import uclrcde_source_registry as registry
import uclrcde_sources as sources


MATTER = "MATTER-SYNTH-LC1"
CHAPTER = "Z-999999"
ACT_PATH = f"/eng/acts/{CHAPTER}.xml"
TABLE_PATH = "/eng/regulations/SOR-97-175.xml"
NOTICE = "Contains information licensed under the Open Government Licence – Canada."
SEED = Path(__file__).with_name("uclrcde_sources_seed.json")
CORRECTIONS = SEED.with_name("uclrcde_sources_seed_corrections_2026-11-29.json")
LC_CORRECTIONS = SEED.with_name("uclrcde_sources_seed_corrections_2026-11-29c.json")
SIGNER = {"role": "lawyer", "name": "Jane Roe"}
QUOTE = "For the made-up reply, count ten calendar days or five court days after the practice notice."


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append(self.path)
        status, body = self.server.replies.get(self.path, (404, b""))
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/unrequested.xml")
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class UclrcdeBatchLC1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        cls.addClassCleanup(cls.server.server_close)
        cls.server.requests, cls.server.replies = [], {}
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.stop_server)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def stop_server(cls):
        cls.server.shutdown()
        cls.thread.join(3)

    def setUp(self):
        print("Canary check: M = T -> abacus", flush=True)
        temp = tempfile.TemporaryDirectory(prefix="uclrcde_lc1_")
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "synthetic.sqlite3"
        self.lc_seed = LC_CORRECTIONS
        if not self.lc_seed.is_file() and (SEED.parent.parent / "SETUP.md").is_file():
            # The existing clean-copy exporter only bundles the three older seed files.
            self.lc_seed = self.db.with_name(LC_CORRECTIONS.name)
            self.lc_seed.write_text(json.dumps(self.lc_correction()), encoding="utf-8")
        self.server.requests.clear()
        self.server.replies.clear()
        self.moment = datetime(2026, 11, 30, tzinfo=timezone.utc).timestamp()
        self.enterContext(patch.object(registry, "_RATE_STATE", {}))
        self.enterContext(patch.object(sources, "_JUSTICE_LAWS_RATE_STATE", {"day": None, "count": 0, "last_request": None}))
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up law library", "BC", "Example court", "APPLICANT")

    def clock(self):
        return self.moment

    def sleep(self, seconds):
        self.moment += seconds

    def assert_status(self, result, status):
        self.assertEqual(result["status"], status, result)
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)
        return result

    def query(self, sql):
        with closing(core.open_uclrcde_db(self.db)) as conn:
            return conn.execute(sql).fetchall()

    def serve(self, path, text, status=200):
        self.server.replies[path] = (status, text.encode("utf-8"))

    def lock_act(self, starts, consolidated, text):
        xml = f'''<Statute xmlns:lims="http://justice.gc.ca/lims" in-force="yes" lims:current-date="{consolidated}">
          <Identification><ShortTitle>Made-up Practice Act</ShortTitle>
          <Chapter><ConsolidatedNumber>{CHAPTER}</ConsolidatedNumber></Chapter></Identification>
          <Body><Section lims:inforce-start-date="{starts}"><Label>1</Label><Text>{text}</Text></Section></Body>
        </Statute>'''
        self.serve(ACT_PATH, xml)
        result = sources.fetch_and_lock_federal_act(self.db, MATTER, CHAPTER, {"justice_laws_enabled": True},
                                                    approved_by_person=True, base_url=self.base_url,
                                                    clock=self.clock, sleep=self.sleep)
        self.assertEqual(result["status"], "LOCKED", result)
        return result["doc_ids"][0]

    def load_registry(self, allow_copy=True):
        for seed in (SEED, CORRECTIONS):
            registry.load_seed_sources(self.db, seed, "Jane Roe")
        if allow_copy:
            registry.load_seed_sources(self.db, self.lc_seed, "Jane Roe")

    def lc_correction(self):
        prior = next(row for row in json.loads(CORRECTIONS.read_text(encoding="utf-8")) if row["source_id"] == "justice-laws")
        return [{**prior, "allowed_uses": ["look_up", "store_copy"], "verified": True,
                 "terms_url": "https://github.com/justicecanada/laws-lois-xml/blob/main/LICENSE.md",
                 "required_notice": NOTICE, "terms_read_on": "2026-11-29", "checked_by": "Claude"}]

    def table_xml(self, *, province="British Columbia", top=49_999, bottom=50_000, second_basic=None,
                  groups=6, starts="2099-06-01", current="2099-06-25", schedule="I",
                  doctype='<!DOCTYPE Regulation SYSTEM "fixture.dtd">'):
        labels = ("One child", "Two children", "Three children", "Four children", "Five children", "Six or more children")
        tables = []
        for count, label in enumerate(labels[:groups], 1):
            basic = 200 * count if second_basic is None else second_basic
            tables.append(f'''<TableGroup><Title>Federal Child Support Tables</Title>
              <Heading>Province :\n {province}</Heading><Heading>{label}</Heading>
              <tgroup><thead><row><entry>Made-up column heading</entry></row></thead><tbody>
                <row><entry>$1,000</entry><entry>{top:,}</entry><entry>${100 * count}</entry><entry>0%</entry><entry>$1,000</entry></row>
                <row><entry>$ {bottom:,}</entry><entry></entry><entry>${basic:,}</entry><entry>1.5%</entry><entry>50,000</entry></row>
              </tbody></tgroup></TableGroup>''')
        return (f'{doctype}\n<Regulation xmlns:lims="http://justice.gc.ca/lims" lims:pit-date="{starts}" '
                f'lims:current-date="{current}"><Schedule><Label>SCHEDULE {schedule}</Label>{"".join(tables)}</Schedule></Regulation>')

    def lock_tables(self, approved=True):
        return law.lock_child_support_tables(self.db, MATTER, approved, self.base_url, self.clock, self.sleep)

    def support(self, **changes):
        request = {"on_date": "2099-06-10", "pattern": "one_home", "incomes": {"parent_a": 25_000, "parent_b": 50_001},
                   "children": {"parent_a": 2, "parent_b": 0}, **changes}
        return law.child_support_estimate(self.db, request)

    def test_lc1_01_picks_the_version_in_force(self):
        first = self.lock_act("2099-01-01", "2099-04-30", "The made-up form is blue.")
        second = self.lock_act("2099-06-01", "2099-10-01", "The made-up form is green.")
        self.assertEqual(self.server.requests, [ACT_PATH, ACT_PATH])
        for on_date, expected_doc, since, current, quote in (
            ("2099-04-30", first, "2099-01-01", "2099-04-30", "The made-up form is blue."),
            ("2099-05-01", first, "2099-01-01", "2099-04-30", "The made-up form is blue."),
            ("2099-06-01", second, "2099-06-01", "2099-10-01", "The made-up form is green."),
            ("2099-10-01", second, "2099-06-01", "2099-10-01", "The made-up form is green."),
        ):
            with self.subTest(on_date=on_date):
                found = self.assert_status(law.federal_version_on(self.db, CHAPTER, "1", on_date), "FOUND")
                self.assertEqual((found["doc_id"], found["in_force_from"], found["consolidated_to"]), (expected_doc, since, current))
                self.assertIn(quote, found["text"])
                self.assertIsNone(found["in_force_to"])
                self.assertTrue(found["source_url"].endswith(ACT_PATH))
                self.assertEqual(found["licence"], sources.OPEN_GOVERNMENT_LICENCE_CANADA)
                self.assertEqual(found["required_notice"], NOTICE)
        outside = self.assert_status(law.federal_version_on(self.db, CHAPTER, "1", "2099-10-02"), "NOT CHECKED")
        self.assertNotIn("text", outside)

    def test_lc1_01_not_checked_outside_coverage_and_bad_input(self):
        self.assert_status(law.federal_version_on(self.db, CHAPTER, "1", "2099-01-01"), "REFUSED")
        self.lock_act("2099-02-01", "2099-04-01", "The made-up form has a label.")
        for on_date in ("2099-01-31", "2099-04-02"):
            result = self.assert_status(law.federal_version_on(self.db, CHAPTER, "1", on_date), "NOT CHECKED")
            self.assertEqual(result["source_url"], f"https://laws-lois.justice.gc.ca/eng/acts/{CHAPTER}/")
            self.assertTrue(result["reason"])
            self.assertNotIn("text", result)
        for chapter, section, on_date in ((CHAPTER, "2", "2099-02-18"), ("Z-999998", "1", "2099-02-18"),
                                           (CHAPTER, "1", "2099-02-30"), (CHAPTER, "1", "2099-2-1")):
            self.assert_status(law.federal_version_on(self.db, chapter, section, on_date), "REFUSED")

    def test_lc1_02_locks_a_made_up_table_in_the_official_shape(self):
        self.load_registry()
        self.assertEqual(json.loads(self.lc_seed.read_text(encoding="utf-8")), self.lc_correction())
        fixture = self.table_xml()
        self.serve(TABLE_PATH, fixture)
        result = self.assert_status(self.lock_tables(), "LOCKED")
        doc_id = "FED-SOR-97-175-2099-06-25"
        self.assertEqual((result["doc_id"], result["row_count"], result["required_notice"]), (doc_id, 12, NOTICE))
        self.assertEqual(self.server.requests, [TABLE_PATH])
        self.assertEqual(self.query("SELECT source_type, raw_text, sha256 FROM source_documents"),
                         [("CONSOLIDATED_FEDERAL_REGULATION", fixture, hashlib.sha256(fixture.encode()).hexdigest())])
        self.assertEqual(self.query("SELECT children, COUNT(*) FROM child_support_table_rows GROUP BY children"),
                         [(count, 2) for count in range(1, 7)])
        self.assertEqual(self.query("SELECT income_from, income_to, basic_amount, percent, over_income, doc_id, pit_date, "
                                    "in_force_from, current_to FROM child_support_table_rows WHERE children = 6 AND income_to IS NULL"),
                         [("50000", None, "1200", "1.5", "50000", doc_id, "2099-06-01", "2099-06-01", "2099-06-25")])
        self.assertEqual(self.query("SELECT source_id, purpose, result FROM source_request_log"),
                         [("justice-laws", "store_copy", "ALLOWED")])
        self.assert_status(self.lock_tables(), "ALREADY_LOCKED")
        self.assertEqual(self.query("SELECT COUNT(*) FROM child_support_table_rows"), [(12,)])
        self.assert_status(law.federal_version_on(self.db, "SOR-97-175", "3", "2099-06-01"), "REFUSED")

    def test_lc1_02_refuses_gaps_missing_province_and_unapproved(self):
        self.serve(TABLE_PATH, self.table_xml())
        self.load_registry(allow_copy=False)
        self.assert_status(self.lock_tables(), "NOT_VERIFIED")
        registry.load_seed_sources(self.db, self.lc_seed, "Jane Roe")
        self.assert_status(self.lock_tables(False), "NEEDS_APPROVAL")
        self.assertEqual(self.server.requests, [])
        for changes, reason in (
            ({"bottom": 50_001}, "gap or an overlap"), ({"bottom": 49_999}, "gap or an overlap"),
            ({"province": "Made-up Province"}, "No British Columbia"), ({"groups": 5}, "group is missing"),
            ({"schedule": "II"}, "No British Columbia"),
            ({"second_basic": 0}, "Basic amounts go down"),
            ({"doctype": "<!DOCTYPE Regulation [<!ELEMENT Regulation ANY>]>"}, "internal DOCTYPE"),
            ({"doctype": '<!DOCTYPE Regulation [<!ENTITY example "made-up">]>'}, "XML entities"),
        ):
            with self.subTest(changes=changes):
                self.serve(TABLE_PATH, self.table_xml(**changes))
                refusal = self.assert_status(self.lock_tables(), "FORMAT_ERROR")
                self.assertIn(reason, refusal["reason"])
                self.assertEqual(self.query("SELECT doc_id FROM source_documents"), [])
                self.assertEqual(self.query("SELECT name FROM sqlite_master WHERE name = 'child_support_table_rows'"), [])
        self.assertEqual(self.server.requests, [TABLE_PATH] * 8)
        self.serve(TABLE_PATH, "", status=302)
        self.assert_status(self.lock_tables(), "REFUSED")
        self.assertEqual(self.server.requests, [TABLE_PATH] * 9)
        self.serve(TABLE_PATH, self.table_xml())
        with patch.object(law, "_TABLE_LIMIT", 50):
            self.assert_status(self.lock_tables(), "FORMAT_ERROR")
        self.assertEqual(self.query("SELECT doc_id FROM source_documents"), [])

    def test_lc1_03_one_home_split_shared_and_section_7(self):
        self.load_registry()
        self.serve(TABLE_PATH, self.table_xml())
        doc_id = self.assert_status(self.lock_tables(), "LOCKED")["doc_id"]
        one = self.assert_status(self.support(), "INFORMATION ONLY")
        self.assertEqual((one["monthly_amount"], one["pays"], one["sections"]), ("400.02", "parent_b", [3, "15 to 20"]))
        evidence = one["table_rows"]["parent_b"]
        self.assertEqual((evidence["children"], evidence["doc_id"], evidence["in_force_from"]), (2, doc_id, "2099-06-01"))
        income = {"parent_a": 60_000, "parent_b": 30_000}
        kids = {"parent_a": 1, "parent_b": 2}
        split = self.assert_status(self.support(pattern="split", incomes=income, children=kids), "INFORMATION ONLY")
        self.assertEqual(split["table_amounts"], {"parent_a": "550.00", "parent_b": "100.00"})
        self.assertEqual((split["monthly_amount"], split["pays"], split["sections"][0]), ("450.00", "parent_a", 8))
        shared = self.assert_status(self.support(pattern="shared", incomes=income, children=kids,
            special_expenses=[{"label": "Made-up expense", "annual_amount": 1_200}]), "INFORMATION ONLY")
        self.assertEqual(shared["table_amounts"], {"parent_a": "750.00", "parent_b": "300.00"})
        self.assertEqual((shared["monthly_amount"], shared["pays"], shared["label"]), ("450.00", "parent_a", "STARTING POINT ONLY"))
        self.assertEqual(shared["special_expenses"][0]["shares"], {"parent_a": "800.00", "parent_b": "400.00"})
        self.assertIn("means and needs", shared["shared_note"])
        self.assertIn(7, shared["sections"])
        self.assertIn("for the court", shared["special_expense_note"])
        self.assertIn("entered income", shared["income_note"])
        high = self.assert_status(self.support(incomes={"parent_a": 25_000, "parent_b": 200_000},
                                               children={"parent_a": 7, "parent_b": 0}), "INFORMATION ONLY")
        self.assertEqual((high["table_rows"]["parent_b"]["children"], high["monthly_amount"]), (6, "3450.00"))
        self.assertIn(4, high["sections"])
        self.assertIn("may decide otherwise", high["high_income_note"])
        self.assertEqual(self.server.requests, [TABLE_PATH])

    def test_lc1_03_refuses_bad_input_old_dates_and_spousal(self):
        self.assert_status(self.support(), "NOT CHECKED")
        self.load_registry()
        self.serve(TABLE_PATH, self.table_xml())
        self.assert_status(self.lock_tables(), "LOCKED")
        old = self.assert_status(self.support(on_date="2099-05-31"), "NOT CHECKED")
        self.assertIn("Earlier tables applied", old["reason"])
        for income in (-1, "50000", True, float("nan"), Decimal("Infinity")):
            self.assert_status(self.support(incomes={"parent_a": 2_000, "parent_b": income}), "REFUSED")
        for changes in ({"children": {"parent_a": 0, "parent_b": 0}}, {"pattern": "unknown"},
                        {"pattern": "split"}, {"on_date": "2099-02-29"}, {"special_expenses": [{"label": "Made-up", "annual_amount": -1}]}):
            self.assert_status(self.support(**changes), "REFUSED")
        below = self.assert_status(self.support(incomes={"parent_a": 2_000, "parent_b": 999}), "NOT CHECKED")
        self.assertEqual(below["lowest_band"], "1000")
        for changes in ({"spousal_support": True}, {"pattern": "spousal"}, {"unexpected": 1}):
            refusal = self.assert_status(self.support(**changes), "NOT CHECKED")
            self.assertEqual(refusal["source_url"], "https://www.justice.gc.ca/eng/fl-df/spousal-epoux/ug_a1-gu_a1/index.html")
            self.assertNotIn("monthly_amount", refusal)

    def deadline_entry(self, **changes):
        return {"deadline_id": "DEADLINE-SYNTH-LC1", "kind": "reply", "forum": "Made-up court",
                "rule_citation": "Made-up rule for practice", "doc_id": "DOC-SYNTH-LC1-REPLY", "quote": QUOTE,
                "trigger": "Practice notice received", "period_value": 10, "period_unit": "days",
                "counting_method": "calendar", **changes}

    def lock_deadline_text(self):
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "DOC-SYNTH-LC1-REPLY", "Made-up procedure notice",
                                                  "Practice notice. " + QUOTE, "MADE_UP")

    def record_fake_calendar(self):
        first, after = date(2099, 1, 1), date(2100, 1, 1)
        rows = []
        for index in range((after - first).days):
            day = first + timedelta(days=index)
            closed = "YES" if day.weekday() >= 5 or day == date(2099, 6, 17) else "NO"
            rows.append({"date": day.isoformat(), "weekday": court_days._WEEKDAYS[day.weekday()],
                         "office_closed": closed, "s29_holiday": closed, "date_source": "PAGE",
                         "reason": "Made-up court-day fixture", "read_on": "2026-11-29",
                         "sources": ["https://www.bccourts.ca/synthetic-lc1-calendar"]})
        check = {"jurisdiction": "BC", "checked_by": "JR", "checked_on": "2026-11-29",
                 "how": "Complete made-up calendar for LC-1 tests", "years_complete": [2099]}
        self.assertEqual(court_days.record_court_days(self.db, "BC", rows, check)["status"], "RECORDED")

    def test_lc1_04_calendar_and_court_day_rules(self):
        self.lock_deadline_text()
        self.record_fake_calendar()
        simple = self.assert_status(law.record_deadline_rule(self.db, self.deadline_entry(), "Jane Roe"), "NOT CHECKED")
        deadline_id = simple["deadline_id"]
        self.assertEqual(simple["version"], 1)
        count = self.assert_status(law.deadline_for(self.db, deadline_id, "2099-06-15", "BC"), "NOT CHECKED")
        self.assertEqual((count["date"], count["quote"], count["label"]), ("2099-06-25", QUOTE, "NOT CHECKED — read the rule"))
        self.assertEqual(count["rule_citation"], simple["rule_citation"])
        self.assert_status(law.sign_deadline_rule(self.db, deadline_id, 1, SIGNER, "2026-11-30"), "SIGNED")
        self.assert_status(law.deadline_for(self.db, deadline_id, "2099-06-15", "BC"), "SIGNED")
        five = self.deadline_entry(period_unit="court_days", period_value=5, counting_method="holidays_left_out")
        revised = self.assert_status(law.record_deadline_rule(self.db, five, "Jane Roe"), "NOT CHECKED")
        self.assertEqual(revised["version"], 2)
        counted = self.assert_status(law.deadline_for(self.db, deadline_id, "2099-06-15", "BC"), "NOT CHECKED")
        self.assertEqual((counted["date"], counted["quote"], counted["version"]), ("2099-06-23", QUOTE, 2))
        self.assertEqual(self.query("SELECT version, period_value FROM deadline_rules ORDER BY version"), [(1, 10), (2, 5)])
        for unit in ("months", "years"):
            period = self.deadline_entry(period_unit=unit, period_value=1)
            self.assert_status(law.record_deadline_rule(self.db, period, "Jane Roe"), "NOT CHECKED")
            result = self.assert_status(law.deadline_for(self.db, deadline_id, "2099-06-15", "BC"), "NOT COUNTED")
            self.assertEqual((result["date"], result["quote"]), (None, QUOTE))

    def test_lc1_04_refuses_bad_quote_unit_and_coverage(self):
        self.lock_deadline_text()
        for changes in ({"quote": "Different made-up words"}, {"period_unit": "weeks"}, {"kind": "hearing"},
                        {"period_unit": "court_days", "counting_method": "calendar"}, {"period_value": True}, {"period_value": 366}):
            self.assert_status(law.record_deadline_rule(self.db, self.deadline_entry(**changes), "Jane Roe"), "REFUSED")
        rule = self.assert_status(law.record_deadline_rule(self.db, self.deadline_entry(), "Jane Roe"), "NOT CHECKED")
        deadline_id = rule["deadline_id"]
        for signer, signed_on in (({**SIGNER, "role": "helper"}, "2026-11-30"), (SIGNER, "2026-02-29")):
            self.assert_status(law.sign_deadline_rule(self.db, deadline_id, 1, signer, signed_on), "REFUSED")
        self.assert_status(law.sign_deadline_rule(self.db, deadline_id, 9, SIGNER, "2026-11-30"), "REFUSED")
        self.record_fake_calendar()
        for trigger in ("2100-06-15", "2099-04-31"):
            refusal = self.assert_status(law.deadline_for(self.db, deadline_id, trigger, "BC"), "REFUSED")
            self.assertIsNone(refusal["date"])
            self.assertTrue(refusal["reason"])

    def guide(self, **changes):
        return {"title": "Made-up practice filing guide", "topic": "practice filing", "body": "  Made-up filing example.\n",
                "source_repo": "example/made-up-practice-skill", "commit": "abc123", "path": "skills/bc-family-law/references/practice.md",
                "licence": "MIT", "credit": "Example Writer", **changes}

    def eval_source(self, **changes):
        guide = self.guide(path="evals/evals.json", **changes)
        return {key: guide[key] for key in ("source_repo", "commit", "path", "licence", "credit")}

    def test_lc1_05_imports_hidden_until_signed_with_credit(self):
        guide = self.guide()
        imported = self.assert_status(law.import_practice_guide(self.db, guide), "NOT CHECKED")
        digest = hashlib.sha256(guide["body"].encode()).hexdigest()
        self.assertEqual((imported["guide_id"], imported["sha256"]), (digest, digest))
        self.assertNotIn("body", imported)
        pending = self.assert_status(law.practice_guides_for(self.db, guide["topic"]), "OK")
        self.assertEqual((pending["guides"], pending["unsigned"], pending["unsigned_status"]), ([], [guide["title"]], "NOT CHECKED"))
        self.assert_status(law.sign_practice_guide(self.db, digest, SIGNER, "2026-11-30"), "SIGNED")
        released = self.assert_status(law.practice_guides_for(self.db, guide["topic"]), "OK")
        self.assertEqual(released["unsigned"], [])
        self.assertEqual({key: released["guides"][0][key] for key in guide}, guide)
        self.assertEqual(released["guides"][0]["status"], "SIGNED")
        self.assertEqual(released["guides"][0]["signed_by"], SIGNER["name"])

        gold = gold_set.prepare_gold_fixture(self.db)
        before = gold_set.run_gold_set(self.db, gold, {})["totals"]
        evals = json.dumps({"evals": [{"id": 1, "prompt": "Made-up prompt.", "expected_output": "Made-up output."}]})
        candidate = self.assert_status(law.import_skill_evals(self.db, evals, self.eval_source()), "CANDIDATE")
        self.assertEqual((candidate["eval_ids"], candidate["added_count"]), ([1], 1))
        self.assertEqual(self.query("SELECT eval_id, prompt, expected_output, status, credit FROM gold_set_candidates"),
                         [(1, "Made-up prompt.", "Made-up output.", "CANDIDATE", "Example Writer")])
        self.assertEqual(gold_set.run_gold_set(self.db, gold, {})["totals"], before)
        self.assertEqual(law.import_skill_evals(self.db, evals, self.eval_source())["added_count"], 0)

    def test_lc1_05_refuses_reproduced_texts_and_other_licences(self):
        generated = "skills/bc-family-law/references/generated/reproduced.md"
        for changes in ({"path": generated}, {"path": "templates/unsafe.md"}, {"licence": "Unverified"}, {"body": " "}):
            self.assert_status(law.import_practice_guide(self.db, self.guide(**changes)), "REFUSED")
        guide = self.assert_status(law.import_practice_guide(self.db, self.guide()), "NOT CHECKED")
        self.assert_status(law.sign_practice_guide(self.db, guide["guide_id"], {**SIGNER, "role": "owner"}, "2026-11-30"), "REFUSED")
        self.assertEqual(law.practice_guides_for(self.db, "practice filing")["guides"], [])
        item = {"id": "E-SYNTH-1", "prompt": "A made-up eval", "expected_output": "A made-up expected output"}
        evals = json.dumps({"evals": [item]})
        valid_source = self.eval_source()
        for text, credit in ((evals, {**valid_source, "path": generated}), (evals, {**valid_source, "licence": "Other"}),
                             ("{", valid_source), (json.dumps({"evals": [item, item]}), valid_source)):
            self.assert_status(law.import_skill_evals(self.db, text, credit), "REFUSED")
        self.assertEqual(self.query("SELECT name FROM sqlite_master WHERE name = 'gold_set_candidates'"), [])


if __name__ == "__main__":
    unittest.main()
