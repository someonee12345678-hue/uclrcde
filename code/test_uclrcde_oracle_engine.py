"""Synthetic offline tests for the Oracle engine (Batch O1: the unit packet).

Made-up data only, in a temporary database. No network. Run from code/ with
python3 test_uclrcde_oracle_engine.py.
"""

from __future__ import annotations

import ast
import hashlib
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_oracle_engine as engine

MATTER = "MATTER-SYNTH-0001"
DOC_ID = "DOC-SYNTH-1"
DOC_TEXT = (
    "1. I am Jane Roe and I rented the made-up unit.\n"
    "I paid the made-up deposit.\n"
    "\n"
    "   \n"
    "2. John Doe kept the made-up deposit.\n"
    "\n"
    "3. I asked for it back in writing.\n"
)
QUESTION = "Was the made-up deposit returned on time?"


def law_unit(weight: int = 95, text: str = "The made-up landlord must return the deposit within 15 days.") -> dict:
    """Make a LAW tier-1 unit for tests.

    Inputs: weight and text.
    Outputs: a unit dict.
    Errors: none.
    """
    return engine.make_unit("LAW", 1, weight, "RULE-SYNTH-1 s 1", text)


def fact_unit(weight: int = 70, text: str = "I asked for the deposit back in writing.") -> dict:
    """Make a FACT tier-2 unit for tests.

    Inputs: weight and text.
    Outputs: a unit dict.
    Errors: none.
    """
    return engine.make_unit("FACT", 2, weight, "DOC-SYNTH-1 para 3", text)


class UclrcdeBatchO1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ORACLE = UNITS -> ladder")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_o1_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, DOC_ID, "Made-up affidavit", DOC_TEXT, "OWN_CASE"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_o1_00_instructions_have_the_corrected_titles(self):
        text = engine.ORACLE_INSTRUCTIONS
        self.assertIn("## 2. Controlling Authority & Facts (Tier 1 & Tier 2) State", text)
        self.assertIn("## 3. Subordinate Context (Tier 3) State", text)
        self.assertTrue(text.startswith("ROLE & BOUNDARY You are a stateless"))
        self.assertTrue(text.endswith("=== END OF ANALYSIS ==="))

    def test_o1_01_makes_law_and_fact_units(self):
        text = "  The made-up   party must file.  \n"
        law = engine.make_unit("LAW", 3, 10, "Guide p 1", text)
        self.assertEqual(law["verbatim_text"], text)
        self.assertEqual(law["in_force"], "NOT CHECKED")
        self.assertEqual(law["first6"], "The made-up party must file.")
        fact = engine.make_unit("FACT", 2, 89, "DOC-SYNTH-1 para 1", "One two three four five six seven eight", "now")
        self.assertEqual(fact["in_force"], "now")
        self.assertEqual(fact["first6"], "One two three four five six")
        self.assertEqual(engine.make_unit("FACT", 3, 59, "Note 1", "A note.")["in_force"], "not a rule")
        self.assertEqual(sorted(fact), sorted(["ladder", "tier", "weight", "source_ref", "in_force", "verbatim_text", "first6"]))

    def test_o1_01_refuses_fact_unit_at_tier_1(self):
        cases = [
            (("FACT", 1, 95, "R", "text"), "O1_BAD_TIER"),
            (("LAW", 2, 70, "R", "text"), "O1_BAD_TIER"),
            (("SIDE", 1, 95, "R", "text"), "O1_BAD_LADDER"),
            (("LAW", 1, 89, "R", "text"), "O1_BAD_WEIGHT"),
            (("LAW", 3, 60, "R", "text"), "O1_BAD_WEIGHT"),
            (("LAW", 1, True, "R", "text"), "O1_BAD_WEIGHT"),
            (("LAW", 1, 95, "  ", "text"), "O1_BAD_REF"),
            (("LAW", 1, 95, "R", "   "), "O1_BAD_TEXT"),
            (("LAW", 1, 95, "R", "a [UNIT] b"), "O1_BAD_TEXT"),
            (("LAW", 1, 95, "R", "a [/UNIT] b"), "O1_BAD_TEXT"),
            (("LAW", 1, 95, "R", "a\n=== END OF ANALYSIS ===\n"), "O1_BAD_TEXT"),
        ]
        for args, code in cases:
            with self.subTest(args=args):
                with self.assertRaises(ValueError) as caught:
                    engine.make_unit(*args)
                self.assertTrue(str(caught.exception).startswith(code), str(caught.exception))

    def test_o1_02_paragraphs_become_units(self):
        units = engine.units_from_locked_document(self.db, DOC_ID, "FACT", 2, 80)
        self.assertEqual([u["source_ref"] for u in units], [f"{DOC_ID} para 1", f"{DOC_ID} para 2", f"{DOC_ID} para 3"])
        self.assertEqual(units[0]["verbatim_text"], "1. I am Jane Roe and I rented the made-up unit.\nI paid the made-up deposit.")
        self.assertEqual(units[2]["verbatim_text"], "3. I asked for it back in writing.")
        chosen = engine.units_from_locked_document(self.db, DOC_ID, "FACT", 2, 80, [3, 1, 3])
        self.assertEqual([u["source_ref"] for u in chosen], [f"{DOC_ID} para 1", f"{DOC_ID} para 3"])

    def test_o1_02_refuses_unknown_paragraph(self):
        for bad in ([4], [0], ["1"], [1.5]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    engine.units_from_locked_document(self.db, DOC_ID, "FACT", 2, 80, bad)
                self.assertTrue(str(caught.exception).startswith("O1_BAD_PARAGRAPH"))
        with self.assertRaises(ValueError) as caught:
            engine.units_from_locked_document(self.db, "NO-SUCH-DOC", "FACT", 2, 80)
        self.assertTrue(str(caught.exception).startswith("O1_NOT_LOCKED"))
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute("UPDATE source_documents SET raw_text = ? WHERE doc_id = ?", (DOC_TEXT + "Changed.\n", DOC_ID))
        finally:
            conn.close()
        with self.assertRaises(ValueError) as caught:
            engine.units_from_locked_document(self.db, DOC_ID, "FACT", 2, 80)
        self.assertTrue(str(caught.exception).startswith("O1_NOT_LOCKED"))

    def test_o1_03_statute_does_not_outrank_sworn_fact(self):
        units = [fact_unit(80), law_unit(91), fact_unit(88), law_unit(99), engine.make_unit("LAW", 3, 40, "Guide", "A guide line."), law_unit(99, "Another rule text.")]
        ranked = engine.rank_units(units)
        self.assertEqual(ranked["LAW"], [3, 5, 1, 4])
        self.assertEqual(ranked["FACT"], [2, 0])
        self.assertEqual(ranked["ties"], [[3, 5]])
        self.assertEqual(set(ranked["LAW"]) & set(ranked["FACT"]), set())

    def test_o1_03_refuses_bad_unit(self):
        for bad in ([law_unit(), {"ladder": "LAW"}], [law_unit(), "text"], "not a list", [{**law_unit(), "tier": 2}]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    engine.rank_units(bad)
                self.assertTrue(str(caught.exception).startswith("O1_BAD_UNITS"))

    def test_o1_04_packet_count_and_order(self):
        packet = engine.build_unit_packet([fact_unit(), law_unit(91), law_unit(99, "Second rule.")], QUESTION)
        self.assertEqual(packet["status"], "READY")
        self.assertEqual(packet["expected_unit_count"], 3)
        self.assertEqual([u["id"] for u in packet["units"]], ["U-001", "U-002", "U-003"])
        self.assertEqual([u["ladder"] for u in packet["units"]], ["LAW", "LAW", "FACT"])
        self.assertEqual([u["weight"] for u in packet["units"]], [99, 91, 70])
        text = packet["packet_text"]
        self.assertTrue(text.startswith(engine.ORACLE_INSTRUCTIONS + "\n\nCONTEXT PACKET\nEXPECTED_UNIT_COUNT: 3\n"))
        self.assertIn('USER_HYPOTHESIS_QUERY (Tier 4, Weight 0): "' + QUESTION + '"\n[UNIT]\nID: U-001\nLADDER: LAW\nTIER: 1\nWEIGHT: 99\n', text)
        self.assertEqual(text.count("\n[UNIT]\n"), 3)
        self.assertTrue(text.endswith("quote exact words only."))
        self.assertEqual(packet["packet_sha256"], hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertEqual(packet["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_o1_04_refuses_prediction_question(self):
        with self.assertRaises(ValueError) as caught:
            engine.build_unit_packet([law_unit()], "Will I win my case?")
        self.assertTrue(str(caught.exception).startswith("O1_PREDICTION_REFUSED"))
        for units, question, code in (
            ([], QUESTION, "O1_NO_UNITS"),
            ([law_unit()], "   ", "O1_BAD_QUESTION"),
            ([law_unit()], "line one\nline two", "O1_BAD_QUESTION"),
            ([law_unit()], None, "O1_BAD_QUESTION"),
            (["bad"], QUESTION, "O1_BAD_UNITS"),
        ):
            with self.subTest(code=code):
                with self.assertRaises(ValueError) as caught:
                    engine.build_unit_packet(units, question)
                self.assertTrue(str(caught.exception).startswith(code))

    def test_o1_05_round_trip_of_built_packet(self):
        multi = fact_unit(75, 'She said "yes".\nThen she left.')
        built = engine.build_unit_packet([law_unit(), multi, engine.make_unit("LAW", 3, 20, "Guide p 2", "A guide line.")], QUESTION)
        read = engine.parse_unit_packet(built["packet_text"])
        self.assertEqual(read["status"], "OK")
        self.assertEqual(read["problems"], [])
        self.assertEqual(read["expected_unit_count"], 3)
        self.assertEqual(read["question"], QUESTION)
        self.assertEqual(read["units"], built["units"])
        self.assertEqual(read["units"][2]["verbatim_text"], 'She said "yes".\nThen she left.')

    def test_o1_05_cut_off_unit_is_named(self):
        built = engine.build_unit_packet([law_unit(), fact_unit(), fact_unit(65, "A third made-up line.")], QUESTION)
        text = built["packet_text"]
        cut = text[: text.index("ID: U-003") + len("ID: U-003\nLADDER: FACT\nTIER: 2\nWEIGHT: 65")]
        read = engine.parse_unit_packet(cut)
        self.assertEqual(read["status"], "BROKEN")
        self.assertEqual([u["id"] for u in read["units"]], ["U-001", "U-002"])
        self.assertEqual([p["id"] for p in read["problems"]], ["U-003"])
        gone = text[: text.index("[UNIT]\nID: U-003")]
        read = engine.parse_unit_packet(gone)
        self.assertEqual(read["status"], "BROKEN")
        self.assertEqual(read["problems"], [{"id": "U-003", "problem": "the block is missing"}])
        no_end = text.replace("\n[/UNIT]\n" + "[UNIT]\nID: U-002", "\n[UNIT]\nID: U-002", 1)
        read = engine.parse_unit_packet(no_end)
        self.assertEqual(read["status"], "BROKEN")
        self.assertEqual([p["id"] for p in read["problems"]], ["U-001"])
        with self.assertRaises(ValueError) as caught:
            engine.parse_unit_packet("[UNIT]\nID: U-001\n[/UNIT]")
        self.assertTrue(str(caught.exception).startswith("O1_BAD_PACKET"))
        with self.assertRaises(ValueError) as caught:
            engine.parse_unit_packet(None)
        self.assertTrue(str(caught.exception).startswith("O1_BAD_PACKET"))

    def test_o1_hygiene_no_forbidden_calls_or_names(self):
        source = Path(engine.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertFalse(node.name.startswith(("export", "write_", "save", "persist", "serialize", "to_")), node.name)
                self.assertNotEqual(node.name, "dump")
                self.assertIsNotNone(node.returns, node.name)
                self.assertTrue(all(a.annotation is not None for a in node.args.args), node.name)
                doc = ast.get_docstring(node) or ""
                for label in ("Inputs:", "Outputs:", "Errors:"):
                    self.assertIn(label, doc, node.name)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, {"eval", "exec", "open"})
        self.assertNotIn("import apccs", source)


import uclrcde_sources as sources


class UclrcdeBatchO2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ORACLE = IN_FORCE -> calendar")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_o2_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        self.old_text = "Section 1. A made-up tenant has 10 days to answer.\n"
        self.new_text = "Section 1. A made-up tenant has 15 days to answer.\n"
        for doc_id, text in (("RULE-OLD", self.old_text), ("RULE-NEW", self.new_text)):
            core.ingest_and_lock_legal_source_document(self.db, MATTER, doc_id, "Made-up rule", text, "PUBLIC_LAW")
        sources.record_law_section_dates(
            self.db, "RULE-OLD", "s 1", "2020-01-01", "2025-05-31", "https://example.com/old", "Jane Roe"
        )
        sources.record_law_section_dates(
            self.db, "RULE-NEW", "s 1", "2025-06-01", None, "https://example.com/new", "Jane Roe"
        )

    def tearDown(self):
        self.temp.cleanup()

    def register_both(self, basis: str = "TIME_OF_NEED") -> None:
        """Register the old and new versions of one made-up rule.

        Inputs: basis, the date basis for both.
        Outputs: None.
        Errors: none.
        """
        engine.register_rule_version(self.db, "RULE-X", "RULE-OLD", "s 1", "v1", basis, "Jane Roe")
        engine.register_rule_version(self.db, "RULE-X", "RULE-NEW", "s 1", "v2", basis, "Jane Roe")

    def assert_refused(self, code: str, call) -> None:
        """Check that a call raises ValueError starting with a code.

        Inputs: code, call (a function with no arguments).
        Outputs: None.
        Errors: fails the test when the refusal is wrong.
        """
        with self.assertRaises(ValueError) as caught:
            call()
        self.assertTrue(str(caught.exception).startswith(code), str(caught.exception))

    def test_o2_01_registers_two_versions(self):
        first = engine.register_rule_version(self.db, "RULE-X", "RULE-OLD", "s 1", "v1", "TIME_OF_NEED", "Jane Roe")
        self.assertEqual(
            sorted(first),
            sorted(["rule_id", "doc_id", "section_ref", "version_label", "date_basis", "entered_by", "entered_at"]),
        )
        self.assertTrue(first["entered_at"].endswith("+00:00"))
        second = engine.register_rule_version(self.db, "RULE-X", "RULE-NEW", "s 1", "v2", "TIME_OF_NEED", "Jane Roe")
        self.assertEqual(second["version_label"], "v2")
        conn = core.open_uclrcde_db(self.db)
        try:
            rows = conn.execute("SELECT version_label FROM rule_versions WHERE rule_id = 'RULE-X' ORDER BY rowid").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("v1",), ("v2",)])

    def test_o2_01_refuses_version_without_dates(self):
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "RULE-UNDATED", "Made-up rule", "Section 9.\n", "PUBLIC_LAW")
        self.assert_refused("O2_DATES_NOT_RECORDED", lambda: engine.register_rule_version(
            self.db, "RULE-Y", "RULE-UNDATED", "s 9", "v1", "TIME_OF_NEED", "Jane Roe"))
        self.assert_refused("O2_DATES_NOT_RECORDED", lambda: engine.register_rule_version(
            self.db, "RULE-Y", "RULE-OLD", "s 99", "v1", "TIME_OF_NEED", "Jane Roe"))
        self.assert_refused("O2_BAD_BASIS", lambda: engine.register_rule_version(
            self.db, "RULE-Y", "RULE-OLD", "s 1", "v1", "WHENEVER", "Jane Roe"))
        self.assert_refused("O2_BAD_FIELD", lambda: engine.register_rule_version(
            self.db, "RULE-Y", "RULE-OLD", "s 1", "  ", "TIME_OF_NEED", "Jane Roe"))
        engine.register_rule_version(self.db, "RULE-Y", "RULE-OLD", "s 1", "v1", "TIME_OF_NEED", "Jane Roe")
        self.assert_refused("O2_DUPLICATE", lambda: engine.register_rule_version(
            self.db, "RULE-Y", "RULE-NEW", "s 1", "v1", "TIME_OF_NEED", "Jane Roe"))
        self.assert_refused("O2_BASIS_MISMATCH", lambda: engine.register_rule_version(
            self.db, "RULE-Y", "RULE-NEW", "s 1", "v2", "TIME_OF_APPLICATION", "Jane Roe"))

    def test_o2_02_basis_picks_the_right_date(self):
        self.assertEqual(engine.pick_key_date("TIME_OF_NEED", "2025-05-30", "2025-06-02"), "2025-05-30")
        self.assertEqual(engine.pick_key_date("TIME_OF_APPLICATION", "2025-05-30", "2025-06-02"), "2025-06-02")
        self.assertEqual(engine.pick_key_date("TIME_OF_NEED", "2025-05-30", None), "2025-05-30")

    def test_o2_02_refuses_missing_needed_date(self):
        self.assert_refused("O2_DATE_MISSING", lambda: engine.pick_key_date("TIME_OF_NEED", None, "2025-06-02"))
        self.assert_refused("O2_DATE_MISSING", lambda: engine.pick_key_date("TIME_OF_APPLICATION", "2025-06-02", None))
        for bad in ("2025-02-30", "June 2, 2025", "2025-6-2", "20250602", 20250602):
            with self.subTest(bad=bad):
                self.assert_refused("O2_BAD_DATE", lambda: engine.pick_key_date("TIME_OF_NEED", bad, None))
        self.assert_refused("O2_BAD_BASIS", lambda: engine.pick_key_date("SOMETIME", "2025-06-02", "2025-06-02"))

    def test_o2_03_old_and_new_version_by_date(self):
        self.register_both()
        old = engine.pick_rule_version(self.db, "RULE-X", "2025-05-30", None)
        self.assertEqual(old["status"], "PICKED")
        self.assertEqual((old["doc_id"], old["version_label"]), ("RULE-OLD", "v1"))
        self.assertEqual((old["in_force_from"], old["in_force_to"], old["source_url"]), ("2020-01-01", "2025-05-31", "https://example.com/old"))
        new = engine.pick_rule_version(self.db, "RULE-X", "2025-06-02", None)
        self.assertEqual((new["status"], new["doc_id"], new["in_force_to"]), ("PICKED", "RULE-NEW", None))
        self.assertEqual([v["status"] for v in new["versions"]], ["NO_LONGER_IN_FORCE", "IN_FORCE"])
        gap = engine.pick_rule_version(self.db, "RULE-X", "2019-01-01", None)
        self.assertEqual(gap["status"], "NO_VERSION_IN_FORCE")
        self.assertEqual([v["status"] for v in gap["versions"]], ["NOT_YET_IN_FORCE", "NOT_YET_IN_FORCE"])

    def test_o2_03_unknown_rule(self):
        self.assert_refused("O2_UNKNOWN_RULE", lambda: engine.pick_rule_version(self.db, "RULE-NONE", "2025-06-02", None))
        self.register_both("TIME_OF_APPLICATION")
        self.assert_refused("O2_DATE_MISSING", lambda: engine.pick_rule_version(self.db, "RULE-X", "2025-06-02", None))
        self.assertEqual(engine.pick_rule_version(self.db, "RULE-X", None, "2025-06-02")["version_label"], "v2")

    def test_o2_03_overlap_and_unchecked_statuses(self):
        self.register_both()
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "RULE-LATE", "Made-up rule", "Section 1. Late.\n", "PUBLIC_LAW")
        sources.record_law_section_dates(self.db, "RULE-LATE", "s 1", "2025-06-01", None, "https://example.com/late", "Jane Roe")
        engine.register_rule_version(self.db, "RULE-X", "RULE-LATE", "s 1", "v3", "TIME_OF_NEED", "Jane Roe")
        self.assertEqual(engine.pick_rule_version(self.db, "RULE-X", "2025-06-02", None)["status"], "AMBIGUOUS")
        core.ingest_and_lock_legal_source_document(self.db, MATTER, "RULE-UNDATED", "Made-up rule", "Section 1. None.\n", "PUBLIC_LAW")
        conn = core.open_uclrcde_db(self.db)
        try:
            with conn:
                conn.execute(
                    "INSERT INTO rule_versions VALUES ('RULE-Z', 'RULE-UNDATED', 's 1', 'v1', 'TIME_OF_NEED', 'Jane Roe', '2099-01-01T00:00:00+00:00')"
                )
        finally:
            conn.close()
        self.assertEqual(engine.pick_rule_version(self.db, "RULE-Z", "2025-06-02", None)["status"], "NOT_CHECKED")

    def test_o2_04_units_carry_in_force_dates(self):
        self.register_both()
        got = engine.law_units_for_date(self.db, [{"rule_id": "RULE-X", "tier": 1, "weight": 95}], "2025-05-30", None)
        self.assertEqual(got["not_in_packet"], [])
        unit = got["units"][0]
        self.assertEqual(unit["verbatim_text"], self.old_text)
        self.assertEqual(unit["source_ref"], "RULE-OLD s 1")
        self.assertEqual(unit["in_force"], "2020-01-01 to 2025-05-31 (key date 2025-05-30, TIME_OF_NEED)")
        self.assertEqual(unit["ladder"], "LAW")
        self.assertEqual(got["receipts"][0]["version_label"], "v1")
        later = engine.law_units_for_date(self.db, [{"rule_id": "RULE-X", "tier": 1, "weight": 95}], "2025-06-02", None)
        self.assertEqual(later["units"][0]["in_force"], "2025-06-01 to open (key date 2025-06-02, TIME_OF_NEED)")
        self.assertEqual(later["units"][0]["verbatim_text"], self.new_text)

    def test_o2_04_unpicked_rule_is_listed_not_dropped(self):
        self.register_both()
        rules = [{"rule_id": "RULE-X", "tier": 1, "weight": 95}]
        got = engine.law_units_for_date(self.db, rules, "2019-01-01", None)
        self.assertEqual(got["units"], [])
        self.assertEqual([item["rule_id"] for item in got["not_in_packet"]], ["RULE-X"])
        self.assertEqual(got["not_in_packet"][0]["status"], "NO_VERSION_IN_FORCE")
        for bad in ([], "x", [{"rule_id": "RULE-X"}], ["RULE-X"]):
            with self.subTest(bad=bad):
                self.assert_refused("O2_BAD_RULES", lambda: engine.law_units_for_date(self.db, bad, "2025-06-02", None))
        self.assert_refused("O1_BAD_WEIGHT", lambda: engine.law_units_for_date(
            self.db, [{"rule_id": "RULE-X", "tier": 1, "weight": 50}], "2025-06-02", None))

    def test_o2_05_quoted_dates_pass(self):
        packet = 'IN_FORCE: 2025-06-01 to open\nVERBATIM_TEXT: "Section 1. Within 15 days after June 2, 2025 the tenant answers."'
        reply = (
            'The rule says "Within 15 days after June 2, 2025 the tenant answers." [U-001, RULE-NEW s 1, 1, 95]. '
            "It was in force from 2025-06-01."
        )
        self.assertEqual(engine.check_reply_dates(reply, packet), {"status": "PASS", "flags": []})

    def test_o2_05_counted_deadline_is_flagged(self):
        packet = "The made-up tenant has 15 days to answer. Notice was given on 2025-06-02."
        reply = (
            "The tenant must answer within 15 days of service. The deadline is 2025-06-17. "
            "Notice came on 2 June 2025 and also on June 3, 2025."
        )
        got = engine.check_reply_dates(reply, packet)
        self.assertEqual(got["status"], "FLAGGED")
        self.assertEqual(
            got["flags"],
            [
                {"kind": "DATE_NOT_IN_PACKET", "text": "2025-06-17"},
                {"kind": "DATE_NOT_IN_PACKET", "text": "2 June 2025"},
                {"kind": "DATE_NOT_IN_PACKET", "text": "June 3, 2025"},
                {"kind": "COUNTED_DATE", "text": "The tenant must answer within 15 days of service."},
            ],
        )
        self.assert_refused("O2_BAD_TEXT", lambda: engine.check_reply_dates(None, packet))
        self.assert_refused("O2_BAD_TEXT", lambda: engine.check_reply_dates("reply", 5))

    def test_o2_hygiene_new_code_keeps_the_rules(self):
        source = Path(engine.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                self.assertFalse(node.name.startswith(("export", "write_", "save", "persist", "serialize", "to_")), node.name)
                self.assertIsNotNone(node.returns, node.name)
                self.assertTrue(all(a.annotation is not None for a in node.args.args), node.name)
                for label in ("Inputs:", "Outputs:", "Errors:"):
                    self.assertIn(label, ast.get_docstring(node) or "", node.name)
        self.assertNotIn("DELETE FROM rule_versions", source.upper().replace("  ", " "))
        self.assertNotIn("UPDATE RULE_VERSIONS", source.upper())



class UclrcdeBatchO3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ORACLE = REPLY -> sieve")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_o3_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        self.packet = engine.build_unit_packet(
            [
                law_unit(95),
                engine.make_unit("LAW", 1, 92, "RULE-SYNTH-2 s 4", "The made-up tenant may only pay by cheque."),
                fact_unit(70),
            ],
            QUESTION,
        )
        self.units = self.packet["units"]
        self.law_a, self.law_b, self.fact = self.units

    def tearDown(self):
        self.temp.cleanup()

    def cite(self, unit: dict) -> str:
        """Write the citation bracket for a unit.

        Inputs: unit, a numbered unit.
        Outputs: text such as [U-001, RULE-SYNTH-1 s 1, 1, 95].
        Errors: none.
        """
        return f"[{unit['id']}, {unit['source_ref']}, {unit['tier']}, {unit['weight']}]"

    def good_reply(self, extra: str = "") -> str:
        """Write a reply that follows every rule of the blueprint.

        Inputs: extra, text added after the end line.
        Outputs: the reply text.
        Errors: none.
        """
        acks = "\n".join(
            f'ACK {u["id"]} :: Tier={u["tier"]} :: Weight={u["weight"]} :: First6="{u["first6"]}"' for u in self.units
        )
        return (
            "## 1. Manifest Receipt\n"
            f"{acks}\n"
            "## 2. Controlling Authority & Facts (Tier 1 & Tier 2)\n"
            f'The rule says "{self.law_a["verbatim_text"]}" {self.cite(self.law_a)}.\n'
            f'The record says "{self.fact["verbatim_text"]}" {self.cite(self.fact)}.\n'
            "## 3. Subordinate Context (Tier 3)\n"
            "None applicable.\n"
            "## 4. Conflicts & Missing Proof\n"
            f"[CONFLICT: {self.law_a['id']} vs {self.law_b['id']}]\n"
            "[CHECK: missing from packet]\n"
            "## 5. Hypothesis Test Result\n"
            f'The record shows "{self.fact["verbatim_text"]}" {self.cite(self.fact)}.\n'
            "=== END OF ANALYSIS ===\n" + extra
        )

    def cut_packet(self) -> str:
        """Cut the packet text off in the middle of the last unit.

        Inputs: none.
        Outputs: the shortened packet text.
        Errors: none.
        """
        text = self.packet["packet_text"]
        return text[: text.index("[UNIT]\nID: U-003") + len("[UNIT]\nID: U-003\nLADD")]

    def assert_refused(self, code: str, call) -> None:
        """Check that a call raises ValueError starting with a code.

        Inputs: code, call (a function with no arguments).
        Outputs: None.
        Errors: assertion failure.
        """
        with self.assertRaises(ValueError) as caught:
            call()
        self.assertTrue(str(caught.exception).startswith(code), str(caught.exception))

    def reason_codes(self, result: dict) -> list:
        """List the reason codes of a result.

        Inputs: result, a checker result.
        Outputs: list of reason codes in order.
        Errors: none.
        """
        return [reason["reason"] for reason in result["reasons"]]

    def test_o3_01_cut_packet_demands_stop_and_names_id(self):
        cut = self.cut_packet()
        stopped = engine.check_stop_reply("STOP\n1. U-003", cut)
        self.assertEqual(stopped, {"status": "STOP_CONFIRMED", "reasons": [], "ids": ["U-003"]})
        missing = engine.check_stop_reply(self.good_reply(), cut)
        self.assertEqual(missing["status"], "REJECTED")
        self.assertEqual(missing["reasons"], [{"reason": "MISSING_STOP", "id": "U-003"}])
        self.assertEqual(missing["ids"], ["U-003"])
        late = engine.check_stop_reply("Please note\nSTOP", cut)
        self.assertEqual(late["status"], "REJECTED")
        self.assertEqual(engine.check_stop_reply(self.good_reply(), self.packet["packet_text"])["status"], "CONTINUE")

    def test_o3_01_stop_on_whole_packet_is_rejected(self):
        got = engine.check_stop_reply("STOP\n1. U-001", self.packet["packet_text"])
        self.assertEqual(got["status"], "REJECTED")
        self.assertEqual(got["reasons"], [{"reason": "STOP_WITHOUT_CAUSE", "id": None}])
        self.assertEqual(got["ids"], [])
        self.assertEqual(engine.check_stop_reply("STOP now", self.packet["packet_text"])["status"], "CONTINUE")
        self.assert_refused("O3_BAD_TEXT", lambda: engine.check_stop_reply(None, self.packet["packet_text"]))
        self.assert_refused("O3_BAD_TEXT", lambda: engine.check_stop_reply("STOP", 5))
        self.assert_refused("O3_BAD_TEXT", lambda: engine.check_stop_reply("STOP", "no packet here"))

    def test_o3_02_exact_receipt_passes(self):
        self.assertEqual(engine.check_manifest_receipt(self.good_reply(), self.units), {"status": "PASS", "reasons": []})
        self.assertEqual(self.reason_codes(engine.check_manifest_receipt(self.good_reply().replace("\n", "\r\n"), self.units)), [])

    def test_o3_02_wrong_count_or_first_six_rejected(self):
        good = self.good_reply()
        first_ack = f'ACK U-001 :: Tier=1 :: Weight=95 :: First6="{self.law_a["first6"]}"\n'
        self.assertIn(first_ack, good)
        cases = [
            (good.replace(first_ack, ""), ["COUNT_MISMATCH"]),
            (good.replace(self.law_a["first6"], "The made-up landlord should return"), ["FIRST6_MISMATCH"]),
            (good.replace("ACK U-003 :: Tier=2", "ACK U-003 :: Tier=1"), ["TIER_MISMATCH"]),
            (good.replace("ACK U-003 :: Tier=2 :: Weight=70", "ACK U-003 :: Tier=2 :: Weight=71"), ["WEIGHT_MISMATCH"]),
            (good.replace("ACK U-003", "ACK U-009"), ["UNKNOWN_ID"]),
            (good.replace("ACK U-003", "ACK U-001"), ["DUPLICATE_ACK"]),
            (good.replace("## 1. Manifest Receipt", "Here is my receipt\n## 1. Manifest Receipt"), ["MISSING_HEADER"]),
            (good.replace(first_ack, first_ack.replace(" :: ", " - ")), ["UNKNOWN_ID"]),
        ]
        for reply, codes in cases:
            with self.subTest(codes=codes):
                got = engine.check_manifest_receipt(reply, self.units)
                self.assertEqual(got["status"], "REJECTED")
                self.assertEqual(self.reason_codes(got), codes)
        self.assertEqual(
            engine.check_manifest_receipt(good.replace(first_ack, ""), self.units)["reasons"],
            [{"reason": "COUNT_MISMATCH", "id": None}],
        )
        late = engine.check_manifest_receipt(good.replace("=== END OF ANALYSIS ===", "=== END OF ANALYSIS ===\n" + first_ack * 2), self.units)
        self.assertEqual(late["status"], "PASS")
        self.assert_refused("O3_BAD_TEXT", lambda: engine.check_manifest_receipt(None, self.units))
        self.assert_refused("O3_BAD_UNITS", lambda: engine.check_manifest_receipt(good, []))
        self.assert_refused("O3_BAD_UNITS", lambda: engine.check_manifest_receipt(good, [{"id": "U-001"}]))

    def test_o3_03_exact_quotes_pass(self):
        got = engine.check_reply_quotes(self.good_reply(), self.units)
        self.assertEqual(got, {"status": "PASS", "reasons": []})
        checked = self.good_reply().replace(
            "None applicable.", "A point the packet cannot answer [CHECK: missing from packet]"
        )
        self.assertEqual(engine.check_reply_quotes(checked, self.units)["status"], "PASS")
        multi = self.good_reply().replace(
            f'The rule says "{self.law_a["verbatim_text"]}"',
            'The rule says "The made-up landlord must return the deposit' + "\n" + 'within 15 days."',
        )
        self.assertEqual(self.reason_codes(engine.check_reply_quotes(multi, self.units)), [])

    def test_o3_03_only_changed_to_forbidden_is_rejected(self):
        good = self.good_reply()
        bad = good.replace(
            "## 3. Subordinate Context (Tier 3)\nNone applicable.",
            "## 3. Subordinate Context (Tier 3)\n"
            f'The tenant "may forbidden pay by cheque." {self.cite(self.law_b)}.',
        )
        got = engine.check_reply_quotes(bad, self.units)
        self.assertEqual(got["status"], "REJECTED")
        self.assertEqual(got["reasons"], [{"reason": "QUOTE_NOT_EXACT", "id": "U-002"}])
        wrong_fields = good.replace(self.cite(self.fact) + ".\n## 3.", "[U-003, DOC-SYNTH-1 para 3, 2, 99].\n## 3.")
        self.assertEqual(engine.check_reply_quotes(wrong_fields, self.units)["reasons"], [{"reason": "CITE_MISMATCH", "id": "U-003"}])
        unknown = good.replace(self.cite(self.fact) + ".\n## 3.", "[U-077, DOC-SYNTH-1 para 3, 2, 70].\n## 3.")
        self.assertEqual(engine.check_reply_quotes(unknown, self.units)["reasons"], [{"reason": "CITE_MISMATCH", "id": "U-077"}])
        short = good.replace(self.cite(self.fact) + ".\n## 3.", "[U-003].\n## 3.")
        self.assertEqual(engine.check_reply_quotes(short, self.units)["reasons"], [{"reason": "CITE_MISMATCH", "id": None}])
        no_quote = good.replace("None applicable.", "Tenants usually win these cases.")
        self.assertEqual(engine.check_reply_quotes(no_quote, self.units)["reasons"], [{"reason": "NO_QUOTE", "text": "Tenants usually win these cases."}])
        self.assertEqual(
            engine.check_reply_quotes(good.replace("## 5. Hypothesis Test Result\n", "## 5. Hypothesis Test Result\n" + f'He said "made up words" {self.cite(self.fact)}.\n'), self.units)["reasons"],
            [{"reason": "QUOTE_NOT_EXACT", "id": "U-003"}],
        )
        self.assert_refused("O3_BAD_TEXT", lambda: engine.check_reply_quotes(5, self.units))
        self.assert_refused("O3_BAD_UNITS", lambda: engine.check_reply_quotes(good, "units"))

    def test_o3_04_markers_and_sections_pass(self):
        got = engine.check_reply_markers(self.good_reply(), self.units, self.packet["packet_text"])
        self.assertEqual(got, {"status": "PASS", "reasons": []})
        self.assertEqual(
            engine.check_reply_markers(self.good_reply("SELF-CHECK: I predict they will win. [CHECK: x]"), self.units, self.packet["packet_text"])["status"],
            "PASS",
        )

    def test_o3_04_cross_ladder_conflict_rejected(self):
        packet_text = self.packet["packet_text"]
        good = self.good_reply()
        marker = f"[CONFLICT: {self.law_a['id']} vs {self.law_b['id']}]"
        cases = [
            (good.replace(marker, f"[CONFLICT: U-001 vs {self.fact['id']}]"), ["CROSS_LADDER_CONFLICT"]),
            (good.replace(marker, "[CONFLICT: U-001 vs U-001]"), ["BAD_CONFLICT"]),
            (good.replace(marker, "[CONFLICT: U-001 vs U-088]"), ["BAD_CONFLICT"]),
            (good.replace(marker, "[CONFLICT: ID_A vs ID_B]"), ["BAD_CONFLICT"]),
            (good.replace("[CHECK: missing from packet]", "[CHECK: not sure]"), ["BAD_CHECK_MARKER"]),
            (good.replace("=== END OF ANALYSIS ===\n", ""), ["MISSING_END_LINE"]),
            (good.replace("## 3. Subordinate Context (Tier 3)\n", ""), ["MISSING_SECTION"]),
            (good.replace("## 5. Hypothesis Test Result", "## 5. Verdict"), ["MISSING_SECTION"]),
            (good.replace("None applicable.", "The odds are good for the tenant."), ["PREDICTION"]),
            (good.replace("None applicable.", "Pay by 2025-07-01."), ["DATE_NOT_IN_PACKET"]),
            (good.replace("None applicable.", "Pay 30 days after service."), ["COUNTED_DATE"]),
        ]
        for reply, codes in cases:
            with self.subTest(codes=codes, reply=reply[-60:]):
                got = engine.check_reply_markers(reply, self.units, packet_text)
                self.assertEqual(got["status"], "REJECTED")
                self.assertEqual(self.reason_codes(got), codes)
        head4, head5 = "## 4. Conflicts & Missing Proof\n", "## 5. Hypothesis Test Result\n"
        swapped = good.replace(head4, "@@").replace(head5, head4).replace("@@", head5)
        self.assertEqual(self.reason_codes(engine.check_reply_markers(swapped, self.units, packet_text)), ["SECTION_ORDER"])
        twice = good.replace("=== END OF ANALYSIS ===", head5 + "=== END OF ANALYSIS ===")
        self.assertEqual(self.reason_codes(engine.check_reply_markers(twice, self.units, packet_text)), ["SECTION_ORDER"])
        self.assert_refused("O3_BAD_TEXT", lambda: engine.check_reply_markers(good, self.units, None))
        self.assert_refused("O3_BAD_UNITS", lambda: engine.check_reply_markers(good, None, packet_text))

    def test_o3_05_good_reply_accepted_and_logged(self):
        reply = self.good_reply("SELF-CHECK: all fine. 15 days after service.")
        got = engine.check_oracle_reply(self.db, self.packet, reply)
        self.assertEqual(got["status"], "ACCEPTED")
        self.assertEqual(got["reasons"], [])
        self.assertEqual(got["notice"], core.LEGAL_INFORMATION_NOTICE)
        bad = reply.replace("None applicable.", "Tenants usually win these cases.").replace(
            self.law_a["verbatim_text"], "The made-up landlord should return the deposit."
        )
        rejected = engine.check_oracle_reply(self.db, self.packet, bad)
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertIn({"reason": "QUOTE_NOT_EXACT", "id": "U-001", "check": "O3-03"}, rejected["reasons"])
        stopped = engine.check_oracle_reply(self.db, self.cut_packet_dict(), "STOP\n1. U-003")
        self.assertEqual(stopped["status"], "STOP_CONFIRMED")
        conn = core.open_uclrcde_db(self.db)
        try:
            rows = conn.execute(
                "SELECT packet_sha256, reply_sha256, status, reasons_json, checked_at FROM oracle_reply_checks ORDER BY rowid"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([row[2] for row in rows], ["ACCEPTED", "REJECTED", "STOP_CONFIRMED"])
        self.assertEqual(rows[0][0], self.packet["packet_sha256"])
        self.assertEqual(rows[0][1], hashlib.sha256(reply.encode("utf-8")).hexdigest())
        self.assertEqual(rows[0][3], "[]")
        self.assertTrue(rows[0][4].endswith("+00:00"))
        stored = " ".join(str(value) for row in rows for value in row)
        self.assertNotIn("made-up landlord", stored)
        self.assertNotIn("Tenants", stored)
        self.assertIn("QUOTE_NOT_EXACT", rows[1][3])

    def cut_packet_dict(self) -> dict:
        """Make a packet dict whose text was cut short but whose fingerprint matches.

        Inputs: none.
        Outputs: a packet dict like the O1-04 result.
        Errors: none.
        """
        cut = self.cut_packet()
        return {"packet_text": cut, "packet_sha256": hashlib.sha256(cut.encode("utf-8")).hexdigest(), "units": self.units}

    def test_o3_05_tampered_packet_refused(self):
        reply = self.good_reply()
        tampered = dict(self.packet, packet_text=self.packet["packet_text"].replace("U-003", "U-004"))
        self.assert_refused("O3_BAD_PACKET", lambda: engine.check_oracle_reply(self.db, tampered, reply))
        self.assert_refused("O3_BAD_PACKET", lambda: engine.check_oracle_reply(self.db, "packet", reply))
        self.assert_refused("O3_BAD_PACKET", lambda: engine.check_oracle_reply(self.db, {"packet_text": 5}, reply))
        self.assert_refused("O3_BAD_PACKET", lambda: engine.check_oracle_reply(self.db, dict(self.packet, units=[]), reply))
        edited_units = [dict(self.units[0], first6="Made up words only here ok")] + self.units[1:]
        self.assert_refused("O3_BAD_PACKET", lambda: engine.check_oracle_reply(self.db, dict(self.packet, units=edited_units), reply))
        self.assert_refused("O3_BAD_TEXT", lambda: engine.check_oracle_reply(self.db, self.packet, None))
        self.assertFalse(self.db.exists())

    def test_o3_hygiene_new_code_keeps_the_rules(self):
        source = Path(engine.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                self.assertFalse(node.name.startswith(("export", "write_", "save", "persist", "serialize", "to_")), node.name)
                self.assertIsNotNone(node.returns, node.name)
                self.assertTrue(all(a.annotation is not None for a in node.args.args), node.name)
                for label in ("Inputs:", "Outputs:", "Errors:"):
                    self.assertIn(label, ast.get_docstring(node) or "", node.name)
        self.assertNotIn("DELETE FROM ORACLE_REPLY_CHECKS", source.upper())
        self.assertNotIn("UPDATE ORACLE_REPLY_CHECKS", source.upper())
        for number, title in enumerate(engine._SECTION_TITLES, start=1):
            self.assertIn(f"## {number}. {title} ", engine.ORACLE_INSTRUCTIONS)


class UclrcdeBatchO4Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ORACLE = INTAKE -> clipboard")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_o4_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        core.init_uclrcde_db_and_register_matter(
            self.db, "MATTER-SYNTH-0002", "Other made-up matter", "BC", "Supreme Court", "APPLICANT"
        )
        core.ingest_and_lock_legal_source_document(self.db, MATTER, DOC_ID, "Made-up affidavit", DOC_TEXT, "OWN_CASE")
        core.ingest_and_lock_legal_source_document(
            self.db, "MATTER-SYNTH-0002", "DOC-OTHER", "Other made-up paper", "1. Another made-up line.\n", "OWN_CASE"
        )
        self.intake = engine.start_fact_intake(self.db, MATTER, ["What happened first?", "Who was there?"])["intake_id"]

    def tearDown(self):
        self.temp.cleanup()

    def fact(self, text: str, date: str = "", certainty: str = "unknown", parties: list | None = None, ref: str = "") -> dict:
        """Make a fact dict for tests.

        Inputs: text, date, certainty, parties and source ref.
        Outputs: a fact dict as O4-02 wants it.
        Errors: none.
        """
        return {
            "text": text,
            "event_date": date,
            "date_certainty": certainty,
            "source_ref": ref,
            "parties": ["applicant"] if parties is None else parties,
        }

    def assert_refused(self, code: str, call) -> None:
        """Check that a call raises ValueError starting with a code.

        Inputs: code, call (a function with no arguments).
        Outputs: None.
        Errors: assertion failure.
        """
        with self.assertRaises(ValueError) as caught:
            call()
        self.assertTrue(str(caught.exception).startswith(code), str(caught.exception))

    def rows(self, sql: str) -> list:
        """Read rows from the test database.

        Inputs: sql, a SELECT statement.
        Outputs: the rows.
        Errors: none.
        """
        conn = core.open_uclrcde_db(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def test_o4_01_starts_with_questions_and_closing_line(self):
        started = engine.start_fact_intake(self.db, MATTER, ["Question one?", "Question two?"])
        self.assertEqual(started["questions"], ["Question one?", "Question two?"])
        self.assertEqual(started["round"], 1)
        self.assertEqual(started["closing_line"], "Is that all, or is there more?")
        self.assertNotEqual(started["intake_id"], self.intake)
        stored = self.rows(f"SELECT position, question FROM intake_questions WHERE intake_id = {started['intake_id']} ORDER BY position")
        self.assertEqual(stored, [(1, "Question one?"), (2, "Question two?")])
        session = self.rows(f"SELECT case_id, started_at FROM intake_sessions WHERE intake_id = {started['intake_id']}")
        self.assertEqual(session[0][0], MATTER)
        self.assertTrue(session[0][1].endswith("+00:00"))

    def test_o4_01_refuses_unknown_case(self):
        self.assert_refused("O4_UNKNOWN_CASE", lambda: engine.start_fact_intake(self.db, "MATTER-NOPE", ["Question?"]))
        for bad in ([], ["Fine?", "   "], [5], "Question?", None):
            with self.subTest(bad=bad):
                self.assert_refused("O4_NO_QUESTIONS", lambda: engine.start_fact_intake(self.db, MATTER, bad))

    def test_o4_02_adds_fact_and_returns_flags(self):
        first = engine.add_intake_fact(self.db, self.intake, self.fact("I gave the made-up deposit.", "2025-01-05", "exact", ["applicant"], f"{DOC_ID} para 1"))
        self.assertEqual(first["flags"], [])
        second = engine.add_intake_fact(self.db, self.intake, self.fact("I gave the made-up deposit."))
        self.assertEqual(second["flags"], [{"kind": "REPEAT", "other_fact_id": first["fact_id"]}])
        stored = self.rows(f"SELECT round, text, event_date, date_certainty, source_ref, parties_json FROM intake_facts WHERE fact_id = {first['fact_id']}")
        self.assertEqual(stored, [(1, "I gave the made-up deposit.", "2025-01-05", "exact", f"{DOC_ID} para 1", '["applicant"]')])
        engine.end_intake_round(self.db, self.intake, "maybe")
        third = engine.add_intake_fact(self.db, self.intake, self.fact("A different made-up note."))
        self.assertEqual(self.rows(f"SELECT round FROM intake_facts WHERE fact_id = {third['fact_id']}"), [(2,)])

    def test_o4_02_refuses_fact_after_close(self):
        engine.end_intake_round(self.db, self.intake, "That's all.")
        self.assert_refused("O4_INTAKE_CLOSED", lambda: engine.add_intake_fact(self.db, self.intake, self.fact("Late made-up fact.")))
        self.assert_refused("O4_UNKNOWN_INTAKE", lambda: engine.add_intake_fact(self.db, 999, self.fact("Made-up fact.")))
        self.assert_refused("O4_UNKNOWN_INTAKE", lambda: engine.add_intake_fact(self.db, "1", self.fact("Made-up fact.")))
        other = engine.start_fact_intake(self.db, MATTER, ["Question?"])["intake_id"]
        bad_facts = [
            self.fact("   "),
            self.fact("Made-up fact.", "2025-13-01", "exact"),
            self.fact("Made-up fact.", "01/02/2025", "exact"),
            self.fact("Made-up fact.", "", "sure"),
            self.fact("Made-up fact.", parties=["Jane Roe"]),
            self.fact("Made-up fact.", parties="applicant"),
            self.fact("Made-up fact.", ref="DOC-NOPE para 1"),
            self.fact("Made-up fact.", ref="DOC-OTHER para 1"),
            self.fact("Made-up fact.", ref=DOC_ID),
            {"text": "Made-up fact."},
            "not a dict",
        ]
        for bad in bad_facts:
            with self.subTest(bad=bad):
                self.assert_refused("O4_BAD_FACT", lambda: engine.add_intake_fact(self.db, other, bad))
        self.assertEqual(self.rows(f"SELECT COUNT(*) FROM intake_facts WHERE intake_id = {other}"), [(0,)])
        engine.add_intake_fact(self.db, other, self.fact("Made-up fact.", parties=["applicant", "respondent"]))

    def test_o4_03_flags_contradiction_with_first_fact_not_only_last(self):
        first = engine.add_intake_fact(self.db, self.intake, self.fact("The landlord returned the deposit."))["fact_id"]
        middle = engine.add_intake_fact(self.db, self.intake, self.fact("We met on a rainy afternoon in a made-up park."))["fact_id"]
        last = engine.add_intake_fact(self.db, self.intake, self.fact("Winter came early that made-up year."))["fact_id"]
        newest = engine.add_intake_fact(self.db, self.intake, self.fact("The landlord never returned the deposit."))
        self.assertEqual(newest["flags"], [{"kind": "POSSIBLE_CONTRADICTION", "other_fact_id": first}])
        result = engine.compare_fact_with_earlier(self.db, self.intake, newest["fact_id"])
        self.assertEqual(result["compared_with"], [first, middle, last])
        self.assertEqual(result["flags"], newest["flags"])
        self.assertEqual(result["fact_id"], newest["fact_id"])
        self.assertEqual(engine.compare_fact_with_earlier(self.db, self.intake, first)["compared_with"], [])
        both_negative = engine.add_intake_fact(self.db, self.intake, self.fact("The landlord did not return the deposit."))
        kinds = {(f["kind"], f["other_fact_id"]) for f in both_negative["flags"]}
        self.assertIn(("POSSIBLE_CONTRADICTION", first), kinds)
        self.assertNotIn(("POSSIBLE_CONTRADICTION", newest["fact_id"]), kinds)

    def test_o4_03_same_date_different_account_and_ratio(self):
        a = engine.add_intake_fact(self.db, self.intake, self.fact("I stayed home all day with the made-up cat.", "2025-02-02", "exact", ["applicant"]))["fact_id"]
        b = engine.add_intake_fact(self.db, self.intake, self.fact("Rain fell on the harbour.", "2025-02-02", "exact", ["applicant", "respondent"]))
        self.assertEqual(b["flags"], [{"kind": "SAME_DATE_DIFFERENT_ACCOUNT", "other_fact_id": a}])
        c = engine.add_intake_fact(self.db, self.intake, self.fact("Rain fell on the harbour again.", "2025-02-02", "exact", ["witness"]))
        self.assertEqual([f for f in c["flags"] if f["other_fact_id"] == a], [])
        d = engine.add_intake_fact(self.db, self.intake, self.fact("Zebras crossed the made-up road.", "2025-02-02", "approximate", ["applicant"]))
        self.assertEqual(d["flags"], [])
        loose = engine.compare_fact_with_earlier(self.db, self.intake, c["fact_id"], 0.5)
        self.assertEqual(loose["flags"][-1]["kind"], "REPEAT")

    def test_o4_03_refuses_bad_ratio(self):
        fact_id = engine.add_intake_fact(self.db, self.intake, self.fact("A made-up fact."))["fact_id"]
        for bad in (0.49, 1.01, "0.9", None, True):
            with self.subTest(bad=bad):
                self.assert_refused("O4_BAD_RATIO", lambda: engine.compare_fact_with_earlier(self.db, self.intake, fact_id, bad))
        self.assert_refused("O4_UNKNOWN_FACT", lambda: engine.compare_fact_with_earlier(self.db, self.intake, 9999))
        other = engine.start_fact_intake(self.db, MATTER, ["Question?"])["intake_id"]
        self.assert_refused("O4_UNKNOWN_FACT", lambda: engine.compare_fact_with_earlier(self.db, other, fact_id))
        self.assertEqual(engine.compare_fact_with_earlier(self.db, self.intake, fact_id, 0.5)["flags"], [])
        self.assertEqual(engine.compare_fact_with_earlier(self.db, self.intake, fact_id, 1.0)["flags"], [])

    def test_o4_04_thats_all_closes_intake(self):
        for number, answer in enumerate(["that's all", "  That is ALL. ", "Nothing more", "no more.", "That’s all"]):
            with self.subTest(answer=answer):
                intake = engine.start_fact_intake(self.db, MATTER, ["Question?"])["intake_id"]
                self.assertEqual(engine.end_intake_round(self.db, intake, answer), {"status": "CLOSED"})
                self.assertEqual(self.rows(f"SELECT COUNT(*) FROM intake_closures WHERE intake_id = {intake}"), [(1,)])
                self.assert_refused("O4_INTAKE_CLOSED", lambda: engine.end_intake_round(self.db, intake, "that's all"))

    def test_o4_04_other_answer_keeps_it_open(self):
        first = engine.end_intake_round(self.db, self.intake, "maybe")
        self.assertEqual(first, {"status": "OPEN", "round": 2, "closing_line": "Is that all, or is there more?"})
        second = engine.end_intake_round(self.db, self.intake, "that's all, thanks")
        self.assertEqual(second["status"], "OPEN")
        self.assertEqual(second["round"], 3)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM intake_closures"), [(0,)])
        self.assertEqual(
            self.rows(f"SELECT round FROM intake_round_ends WHERE intake_id = {self.intake} ORDER BY round"), [(1,), (2,)]
        )
        self.assert_refused("O4_BAD_ANSWER", lambda: engine.end_intake_round(self.db, self.intake, None))
        self.assert_refused("O4_UNKNOWN_INTAKE", lambda: engine.end_intake_round(self.db, 999, "that's all"))

    def test_o4_05_closed_intake_gives_tier_3_fact_units(self):
        first = engine.add_intake_fact(self.db, self.intake, self.fact("  The landlord returned the deposit.  "))["fact_id"]
        second = engine.add_intake_fact(self.db, self.intake, self.fact("The landlord never returned the deposit."))["fact_id"]
        engine.end_intake_round(self.db, self.intake, "that's all")
        ready = engine.facts_ready_for_analysis(self.db, self.intake)
        self.assertEqual([u["source_ref"] for u in ready["units"]], [f"intake {self.intake} fact {first}", f"intake {self.intake} fact {second}"])
        self.assertTrue(all(u["ladder"] == "FACT" and u["tier"] == 3 and u["weight"] == 30 for u in ready["units"]))
        self.assertEqual(ready["units"][0]["verbatim_text"], "  The landlord returned the deposit.  ")
        self.assertEqual(ready["open_flags"], [{"fact_id": second, "kind": "POSSIBLE_CONTRADICTION", "other_fact_id": first}])
        self.assertEqual(engine.facts_ready_for_analysis(self.db, self.intake, 59)["units"][0]["weight"], 59)
        self.assertEqual(len(self.rows("SELECT * FROM intake_facts")), 2)

    def test_o4_05_open_intake_refused(self):
        engine.add_intake_fact(self.db, self.intake, self.fact("A made-up fact."))
        self.assert_refused("O4_INTAKE_OPEN", lambda: engine.facts_ready_for_analysis(self.db, self.intake))
        engine.end_intake_round(self.db, self.intake, "maybe")
        self.assert_refused("O4_INTAKE_OPEN", lambda: engine.facts_ready_for_analysis(self.db, self.intake))
        self.assert_refused("O4_UNKNOWN_INTAKE", lambda: engine.facts_ready_for_analysis(self.db, 999))
        engine.end_intake_round(self.db, self.intake, "no more")
        self.assert_refused("O1_BAD_WEIGHT", lambda: engine.facts_ready_for_analysis(self.db, self.intake, 60))

    def test_o4_hygiene_new_intake_code_keeps_the_rules(self):
        source = Path(engine.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and ("intake" in node.name or "fact" in node.name):
                self.assertFalse(node.name.startswith(("export", "write_", "save", "persist", "serialize", "to_")), node.name)
                self.assertIsNotNone(node.returns, node.name)
                for label in ("Inputs:", "Outputs:", "Errors:"):
                    self.assertIn(label, ast.get_docstring(node) or "", node.name)
        self.assertNotIn("DELETE FROM INTAKE_", source.upper())
        self.assertNotIn("UPDATE INTAKE_", source.upper())


import uclrcde_evidence as evidence  # noqa: E402

HIERARCHY_JSON = (
    '{"source_url": "https://example.com/made-up-ladder", "entered_by": "Jane Roe", '
    '"higher": {"BCSC": ["BCCA"], "BCCA": ["SCC"]}}'
)


class UclrcdeBatchO5Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ORACLE = CASE_LAW -> sentinel")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_o5_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        self.docs = {
            "A2AJ:2020 BCCA 11": "1. A made-up tenant may keep a made-up pet.\n\n2. A made-up landlord may not refuse.\n",
            "A2AJ:2019 BCSC 22": "1. A made-up deposit is returned in 15 days.\n",
            "A2AJ:2021 SCC 5": "1. The made-up court says the 2020 BCCA 11 rule is overruled.\n",
            "A2AJ:2022 BCSC 9": "1. The made-up trial court says the 2019 BCSC 22 rule is overruled.\n",
            "A2AJ:no citation here": "1. A made-up note.\n",
        }
        for doc_id, text in self.docs.items():
            core.ingest_and_lock_legal_source_document(self.db, MATTER, doc_id, "Made-up case", text, "PUBLIC_LAW")
        self.hierarchy = engine.load_court_hierarchy(HIERARCHY_JSON)

    def tearDown(self):
        self.temp.cleanup()

    def link(self, from_doc: str, to_ref: str, quote: str, link_type: str = "overrules") -> None:
        """Record one made-up overruling link.

        Inputs: from_doc, to_ref, quote, link_type.
        Outputs: None.
        Errors: none.
        """
        evidence.create_evidence_map_link(
            self.db,
            {"matter_id": MATTER, "from_doc_id": from_doc, "to_ref": to_ref, "link_type": link_type,
             "pinpoint": "para 1", "basis_quote": quote},
        )

    def assert_refused(self, code: str, call) -> None:
        """Check that a call raises ValueError starting with a code.

        Inputs: code, call (a function with no arguments).
        Outputs: None.
        Errors: fails the test when the refusal is wrong.
        """
        with self.assertRaises(ValueError) as caught:
            call()
        self.assertTrue(str(caught.exception).startswith(code), str(caught.exception))

    def rows(self, sql: str) -> list:
        """Run a read query on the test database.

        Inputs: sql, a SELECT statement.
        Outputs: the rows.
        Errors: none.
        """
        conn = core.open_uclrcde_db(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def test_o5_01_chains_give_all_higher_courts(self):
        self.assertEqual(self.hierarchy["higher_all"]["BCSC"], ["BCCA", "SCC"])
        self.assertEqual(self.hierarchy["higher_all"]["BCCA"], ["SCC"])
        self.assertEqual(self.hierarchy["higher_all"]["SCC"], [])
        self.assertEqual(self.hierarchy["entered_by"], "Jane Roe")
        self.assertEqual(self.hierarchy["source_url"], "https://example.com/made-up-ladder")

    def test_o5_01_refuses_cycle(self):
        cycle = '{"source_url": "https://example.com/x", "entered_by": "Jane Roe", "higher": {"BCSC": ["BCCA"], "BCCA": ["BCSC"]}}'
        self.assert_refused("O5_CYCLE", lambda: engine.load_court_hierarchy(cycle))
        self.assert_refused("O5_BAD_HIERARCHY", lambda: engine.load_court_hierarchy("{not json"))
        self.assert_refused("O5_BAD_HIERARCHY", lambda: engine.load_court_hierarchy('{"entered_by": "Jane Roe", "higher": {}}'))
        self.assert_refused("O5_BAD_HIERARCHY", lambda: engine.load_court_hierarchy(HIERARCHY_JSON.replace("https", "http")))
        self.assert_refused("O5_UNKNOWN_COURT", lambda: engine.load_court_hierarchy(HIERARCHY_JSON.replace("SCC", "ZZZZ")))

    def test_o5_02_locked_case_is_found(self):
        found = engine.find_case_in_library(self.db, "2020 BCCA 11")
        self.assertEqual(found["status"], "FOUND")
        self.assertEqual((found["normalized"], found["court"], found["year"], found["number"]), ("2020 BCCA 11", "BCCA", 2020, 11))
        self.assertEqual(found["citation"], "2020 BCCA 11")

    def test_o5_02_case_not_in_library_is_not_found(self):
        self.assertEqual(engine.find_case_in_library(self.db, "2018 BCCA 99")["status"], "NOT_IN_LIBRARY")
        self.assertEqual(engine.find_case_in_library(self.db, "2020 ZZZZ 11")["status"], "MALFORMED")
        self.assertEqual(engine.find_case_in_library(self.db, "no citation")["status"], "MALFORMED")
        self.assert_refused("O5_BAD_CITATION", lambda: engine.find_case_in_library(self.db, "   "))
        self.assert_refused("O5_BAD_CITATION", lambda: engine.find_case_in_library(self.db, "2020 BCCA 11 and 2019 BCSC 22"))

    def test_o5_03_overruled_by_higher_court(self):
        self.link("A2AJ:2021 SCC 5", "2020 BCCA 11", "2020 BCCA 11 rule is overruled")
        result = engine.check_case_not_overruled(self.db, MATTER, "2020 BCCA 11", self.hierarchy)
        self.assertEqual(result["status"], "OVERRULED")
        self.assertEqual(result["overruling"], [{"from_doc_id": "A2AJ:2021 SCC 5", "court": "SCC", "link_type": "overrules"}])
        self.assertEqual(result["higher_courts_checked"], ["SCC"])
        clean = engine.check_case_not_overruled(self.db, MATTER, "2019 BCSC 22", self.hierarchy)
        self.assertEqual(clean["status"], "NO_OVERRULING_RECORDED")
        self.assertEqual(clean["overruling"], [])

    def test_o5_03_unreadable_court_needs_person(self):
        self.link("A2AJ:no citation here", "2020 BCCA 11", "A made-up note")
        result = engine.check_case_not_overruled(self.db, MATTER, "2020 BCCA 11", self.hierarchy)
        self.assertEqual(result["status"], "NEEDS_PERSON")
        self.assertIsNone(result["overruling"][0]["court"])
        self.link("A2AJ:2022 BCSC 9", "2019 BCSC 22", "2019 BCSC 22 rule is overruled", "reverses")
        lower = engine.check_case_not_overruled(self.db, MATTER, "2020 BCCA 11", self.hierarchy)
        self.assertEqual(lower["status"], "NEEDS_PERSON")
        same_court = engine.check_case_not_overruled(self.db, MATTER, "2019 BCSC 22", self.hierarchy)
        self.assertEqual(same_court["status"], "NEEDS_PERSON")
        self.assert_refused("O5_UNKNOWN_MATTER", lambda: engine.check_case_not_overruled(self.db, "NOPE", "2020 BCCA 11", self.hierarchy))
        self.assert_refused("O5_BAD_HIERARCHY", lambda: engine.check_case_not_overruled(self.db, MATTER, "2020 BCCA 11", {"higher_all": {}}))

    def test_o5_04_receipt_has_number_and_date(self):
        found = engine.find_case_in_library(self.db, "2020 BCCA 11")
        checked = engine.check_case_not_overruled(self.db, MATTER, "2020 BCCA 11", self.hierarchy)
        first = engine.record_case_law_receipt(self.db, found, checked, "Jane Roe", "2026-11-13")
        second = engine.record_case_law_receipt(self.db, found, checked, "Jane Roe", "2026-11-14")
        self.assertEqual((first["receipt_id"], second["receipt_id"]), (1, 2))
        self.assertEqual((first["library_status"], first["overruled_status"]), ("FOUND", "NO_OVERRULING_RECORDED"))
        self.assertEqual(first["checked_on"], "2026-11-13")
        self.assertEqual(first["court"], "BCCA")
        self.assertEqual(self.rows("SELECT citation, checked_by, higher_courts_json FROM case_law_receipts WHERE receipt_id = 1"),
                         [("2020 BCCA 11", "Jane Roe", '["SCC"]')])

    def test_o5_04_refuses_mismatched_citations(self):
        found = engine.find_case_in_library(self.db, "2020 BCCA 11")
        other = engine.check_case_not_overruled(self.db, MATTER, "2019 BCSC 22", self.hierarchy)
        self.assert_refused("O5_BAD_RESULT", lambda: engine.record_case_law_receipt(self.db, found, other, "Jane Roe", "2026-11-13"))
        self.assert_refused("O5_BAD_RESULT", lambda: engine.record_case_law_receipt(self.db, {}, other, "Jane Roe", "2026-11-13"))
        checked = engine.check_case_not_overruled(self.db, MATTER, "2020 BCCA 11", self.hierarchy)
        self.assert_refused("O5_BAD_DATE", lambda: engine.record_case_law_receipt(self.db, found, checked, "Jane Roe", "2026-02-30"))
        self.assert_refused("O5_BAD_DATE", lambda: engine.record_case_law_receipt(self.db, found, checked, "Jane Roe", "13/11/2026"))
        self.assert_refused("O5_BAD_FIELD", lambda: engine.record_case_law_receipt(self.db, found, checked, "  ", "2026-11-13"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM case_law_receipts") if self.rows("SELECT name FROM sqlite_master WHERE name = 'case_law_receipts'") else [(0,)], [(0,)])

    def test_o5_05_only_checked_cases_become_units(self):
        cases = [
            {"citation": "2020 BCCA 11", "doc_id": "A2AJ:2020 BCCA 11", "paragraphs": [1, 2], "weight": 95},
            {"citation": "2019 BCSC 22", "doc_id": "A2AJ:2019 BCSC 22", "paragraphs": [1], "weight": 40},
        ]
        result = engine.admit_case_law_units(self.db, MATTER, cases, self.hierarchy, "BCSC", "Jane Roe", "2026-11-13")
        self.assertEqual(result["admitted"], ["2020 BCCA 11", "2019 BCSC 22"])
        self.assertEqual(result["kept_out"], [])
        self.assertEqual([(u["tier"], u["weight"], u["ladder"]) for u in result["units"]], [(1, 95, "LAW"), (1, 95, "LAW"), (3, 40, "LAW")])
        self.assertEqual(result["units"][0]["source_ref"], "A2AJ:2020 BCCA 11 para 1")
        self.assertEqual(len(result["receipts"]), 2)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM case_law_receipts"), [(2,)])
        engine.build_unit_packet(result["units"], QUESTION)

    def test_o5_05_overruled_and_missing_cases_kept_out(self):
        self.link("A2AJ:2021 SCC 5", "2020 BCCA 11", "2020 BCCA 11 rule is overruled")
        cases = [
            {"citation": "2020 BCCA 11", "doc_id": "A2AJ:2020 BCCA 11", "paragraphs": [1], "weight": 95},
            {"citation": "2018 BCCA 99", "doc_id": "A2AJ:2018 BCCA 99", "paragraphs": [1], "weight": 95},
            {"citation": "2019 BCSC 22", "doc_id": "A2AJ:2019 BCSC 22", "paragraphs": [1], "weight": 40},
        ]
        result = engine.admit_case_law_units(self.db, MATTER, cases, self.hierarchy, "BCCA", "Jane Roe", "2026-11-13")
        self.assertEqual(result["admitted"], ["2019 BCSC 22"])
        self.assertEqual(result["kept_out"], [
            {"citation": "2020 BCCA 11", "reason": "OVERRULED"},
            {"citation": "2018 BCCA 99", "reason": "NOT_IN_LIBRARY"},
        ])
        self.assertEqual([u["tier"] for u in result["units"]], [3])
        self.assertEqual(len(result["receipts"]), 3)
        self.assert_refused("O5_BAD_CASES", lambda: engine.admit_case_law_units(self.db, MATTER, [], self.hierarchy, "BCSC", "Jane Roe", "2026-11-13"))
        self.assert_refused("O5_BAD_CASES", lambda: engine.admit_case_law_units(self.db, MATTER, [{"citation": "2020 BCCA 11"}], self.hierarchy, "BCSC", "Jane Roe", "2026-11-13"))
        self.assert_refused("O5_UNKNOWN_COURT", lambda: engine.admit_case_law_units(self.db, MATTER, cases, self.hierarchy, "ZZZZ", "Jane Roe", "2026-11-13"))


class UclrcdeBatchO6Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: ORACLE = FRESH -> courier")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_o6_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT"
        )
        self.law = [law_unit(95), engine.make_unit("LAW", 1, 92, "RULE-SYNTH-2 s 4", "The made-up tenant may only pay by cheque.")]
        self.case = [engine.make_unit("LAW", 3, 40, "A2AJ:2019 BCSC 22 para 1", "A made-up deposit is returned in 15 days.")]
        self.facts = [fact_unit(70)]

    def tearDown(self):
        self.temp.cleanup()

    def assert_refused(self, code: str, call) -> None:
        """Check that a call raises ValueError starting with a code.

        Inputs: code, call (a function with no arguments).
        Outputs: None.
        Errors: assertion failure.
        """
        with self.assertRaises(ValueError) as caught:
            call()
        self.assertTrue(str(caught.exception).startswith(code), str(caught.exception))

    def rows(self, sql: str) -> list:
        """Run a read query on the test database.

        Inputs: sql, a SELECT statement.
        Outputs: the rows.
        Errors: none.
        """
        conn = core.open_uclrcde_db(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def new_run(self, with_facts: bool = True, question: str = QUESTION) -> dict:
        """Start a run for the made-up matter.

        Inputs: with_facts, whether the packet holds a FACT unit; question.
        Outputs: the new_question_packet result.
        Errors: none.
        """
        return engine.new_question_packet(
            self.db, MATTER, question, self.law, self.facts if with_facts else [], self.case
        )

    def reply_for(self, packet: dict) -> str:
        """Write a reply that follows every rule, quoting the first LAW unit.

        Inputs: packet, a packet dict.
        Outputs: the reply text.
        Errors: none.
        """
        units = packet["units"]
        first = units[0]
        cite = f"[{first['id']}, {first['source_ref']}, {first['tier']}, {first['weight']}]"
        acks = "\n".join(
            f'ACK {u["id"]} :: Tier={u["tier"]} :: Weight={u["weight"]} :: First6="{u["first6"]}"' for u in units
        )
        return (
            "## 1. Manifest Receipt\n"
            f"{acks}\n"
            "## 2. Controlling Authority & Facts (Tier 1 & Tier 2)\n"
            f'The rule says "{first["verbatim_text"]}" {cite}.\n'
            "## 3. Subordinate Context (Tier 3)\n"
            "None applicable.\n"
            "## 4. Conflicts & Missing Proof\n"
            "[CHECK: missing from packet]\n"
            "## 5. Hypothesis Test Result\n"
            f'The rule says "{first["verbatim_text"]}" {cite}.\n'
            "=== END OF ANALYSIS ==="
        )

    def test_o6_01_defaults_to_no_ai(self):
        self.assertEqual(
            engine.load_oracle_runner_settings("{}"),
            {"route": "no_ai", "local_model_is_on_device": False, "sends_off_device": False},
        )
        local = engine.load_oracle_runner_settings('{"route": "local_model", "local_model_is_on_device": true}')
        self.assertEqual(local["route"], "local_model")
        self.assertFalse(local["sends_off_device"])
        paste = engine.load_oracle_runner_settings('{"route": "own_account_paste"}')
        self.assertTrue(paste["sends_off_device"])

    def test_o6_01_refuses_off_device_local_model(self):
        self.assert_refused("O6_LOCAL_NOT_ON_DEVICE", lambda: engine.load_oracle_runner_settings('{"route": "local_model"}'))
        self.assert_refused(
            "O6_LOCAL_NOT_ON_DEVICE",
            lambda: engine.load_oracle_runner_settings('{"route": "local_model", "local_model_is_on_device": false}'),
        )
        for bad in ("not json", "[]", '{"route": "some_company"}', '{"model": "x"}', '{"local_model_is_on_device": "yes"}', '{"route": 5}', None):
            self.assert_refused("O6_BAD_SETTINGS", lambda bad=bad: engine.load_oracle_runner_settings(bad))

    def test_o6_02_each_question_gets_its_own_packet(self):
        first = self.new_run()
        self.assertEqual(engine.accept_reply_for_run(self.db, first["run_id"], self.reply_for(first["packet"]))["status"], "ACCEPTED")
        second = self.new_run(question="Was the made-up notice given?")
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertEqual(first["packet"]["packet_text"].count("[UNIT]\nID: "), 4)
        fresh = engine.build_unit_packet(self.law + self.case + self.facts, "Was the made-up notice given?")
        self.assertEqual(second["packet"]["packet_text"], fresh["packet_text"])
        self.assertNotIn("None applicable.", second["packet"]["packet_text"].split("CONTEXT PACKET")[1])
        self.assertNotIn("ACK U-", second["packet"]["packet_text"].split("CONTEXT PACKET")[1])
        self.assertIn("Was the made-up notice given?", second["packet"]["packet_text"])
        rows = self.rows("SELECT run_id, case_id, packet_sha256, has_fact_units FROM oracle_runs ORDER BY run_id")
        self.assertEqual(rows[0], (first["run_id"], MATTER, first["packet"]["packet_sha256"], 1))
        self.assertEqual(len(rows), 2)
        law_only = self.new_run(with_facts=False)
        self.assertEqual(self.rows(f"SELECT has_fact_units FROM oracle_runs WHERE run_id = {law_only['run_id']}"), [(0,)])

    def test_o6_02_refuses_unknown_case(self):
        self.assert_refused(
            "O6_UNKNOWN_CASE",
            lambda: engine.new_question_packet(self.db, "MATTER-SYNTH-9999", QUESTION, self.law, [], []),
        )
        self.assertEqual(self.rows("SELECT COUNT(*) FROM sqlite_master WHERE name = 'oracle_runs'"), [(0,)])
        self.assert_refused("O1_NO_UNITS", lambda: engine.new_question_packet(self.db, MATTER, QUESTION, [], [], []))
        self.assert_refused("O1_BAD_QUESTION", lambda: engine.new_question_packet(self.db, MATTER, " ", self.law, [], []))
        self.assert_refused("O1_BAD_UNITS", lambda: engine.new_question_packet(self.db, MATTER, QUESTION, None, [], []))

    def test_o6_03_no_ai_and_stub_local_model(self):
        run = self.new_run()
        no_ai = engine.run_packet_by_role(self.db, run["run_id"], engine.load_oracle_runner_settings("{}"))
        self.assertEqual(no_ai, {"status": "PACKET_ONLY", "packet_text": run["packet"]["packet_text"]})
        local = engine.load_oracle_runner_settings('{"route": "local_model", "local_model_is_on_device": true}')
        seen: list = []

        def stub(text: str) -> str:
            seen.append(text)
            return "STUB REPLY"

        got = engine.run_packet_by_role(self.db, run["run_id"], local, local_model_fn=stub)
        self.assertEqual(got, {"status": "REPLY_READY", "reply_text": "STUB REPLY"})
        self.assertEqual(seen, [run["packet"]["packet_text"]])
        law_only = self.new_run(with_facts=False)
        paste = engine.load_oracle_runner_settings('{"route": "own_account_paste"}')
        self.assertEqual(engine.run_packet_by_role(self.db, law_only["run_id"], paste), {"status": "NEEDS_APPROVAL"})
        self.assertEqual(
            engine.run_packet_by_role(self.db, law_only["run_id"], paste, approved_by_person=True),
            {"status": "PASTE_READY", "packet_text": law_only["packet"]["packet_text"]},
        )

    def test_o6_03_case_packet_never_offered_for_paste(self):
        run = self.new_run()
        paste = engine.load_oracle_runner_settings('{"route": "own_account_paste"}')
        for approved in (False, True):
            got = engine.run_packet_by_role(self.db, run["run_id"], paste, approved_by_person=approved)
            self.assertEqual(got, {"status": "CASE_FILE_STAYS"})
        self.assert_refused("O6_UNKNOWN_RUN", lambda: engine.run_packet_by_role(self.db, 999, paste))
        self.assert_refused("O6_UNKNOWN_RUN", lambda: engine.run_packet_by_role(self.db, "1", paste))
        local = engine.load_oracle_runner_settings('{"route": "local_model", "local_model_is_on_device": true}')
        self.assert_refused("O6_NO_MODEL_FN", lambda: engine.run_packet_by_role(self.db, run["run_id"], local))
        self.assert_refused("O6_BAD_SETTINGS", lambda: engine.run_packet_by_role(self.db, run["run_id"], {"route": "x"}))
        self.assert_refused("O6_BAD_SETTINGS", lambda: engine.run_packet_by_role(self.db, run["run_id"], None))
        off_device = {"route": "local_model", "local_model_is_on_device": False, "sends_off_device": False}
        self.assert_refused("O6_BAD_SETTINGS", lambda: engine.run_packet_by_role(self.db, run["run_id"], off_device, local_model_fn=str))
        source = Path(engine.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        runner = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "run_packet_by_role")
        names = {n.id for n in ast.walk(runner) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(runner) if isinstance(n, ast.Attribute)}
        self.assertFalse(names & {"socket", "urllib", "http", "requests", "urlopen"})

    def test_o6_04_reply_checked_and_run_closed(self):
        run = self.new_run()
        reply = self.reply_for(run["packet"])
        got = engine.accept_reply_for_run(self.db, run["run_id"], reply)
        self.assertEqual(got["status"], "ACCEPTED")
        self.assertEqual(got["run_id"], run["run_id"])
        self.assertEqual(got["reasons"], [])
        stored = self.rows("SELECT run_id, reply_sha256, status, reasons_json FROM oracle_run_replies")
        self.assertEqual(stored, [(run["run_id"], hashlib.sha256(reply.encode("utf-8")).hexdigest(), "ACCEPTED", "[]")])
        bad_run = self.new_run()
        bad = engine.accept_reply_for_run(self.db, bad_run["run_id"], "just some words")
        self.assertEqual(bad["status"], "REJECTED")
        self.assertTrue(bad["reasons"])
        self.assertNotIn("just some words", str(self.rows("SELECT * FROM oracle_run_replies")))

    def test_o6_04_second_reply_refused(self):
        run = self.new_run()
        engine.accept_reply_for_run(self.db, run["run_id"], self.reply_for(run["packet"]))
        self.assert_refused("O6_RUN_CLOSED", lambda: engine.accept_reply_for_run(self.db, run["run_id"], "another reply"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM oracle_run_replies"), [(1,)])
        self.assert_refused("O6_UNKNOWN_RUN", lambda: engine.accept_reply_for_run(self.db, 999, "reply"))
        self.assert_refused("O6_BAD_TEXT", lambda: engine.accept_reply_for_run(self.db, run["run_id"], None))

    RULE_RECEIPT = {
        "rule_id": "RULE-SYNTH-1", "version_label": "v1", "in_force_from": "2020-01-01",
        "in_force_to": None, "key_date": "2026-01-01", "status": "PICKED",
    }
    CASE_RECEIPTS = [
        {"citation": "2019 BCSC 22", "checked_on": "2026-11-13", "library_status": "FOUND", "overruled_status": "NO_OVERRULING_RECORDED"},
        {"citation": "2020 BCCA 11", "checked_on": "2026-11-13", "library_status": "FOUND", "overruled_status": "OVERRULED"},
    ]

    def test_o6_05_receipt_lists_units_rules_and_gaps(self):
        run = self.new_run()
        reply = self.reply_for(run["packet"])
        engine.accept_reply_for_run(self.db, run["run_id"], reply)
        got = engine.build_answer_receipt(self.db, run["run_id"], [self.RULE_RECEIPT], self.CASE_RECEIPTS, reply)
        self.assertEqual(got["status"], "ACCEPTED")
        self.assertEqual(got["units_used"], ["U-001"])
        self.assertEqual(got["rules"], [{
            "rule_id": "RULE-SYNTH-1", "version_label": "v1", "in_force_from": "2020-01-01",
            "in_force_to": None, "key_date": "2026-01-01",
        }])
        self.assertEqual(got["case_law"], [{"citation": "2019 BCSC 22", "checked_on": "2026-11-13"}])
        self.assertEqual(got["gaps"], ["[CHECK: missing from packet]"])
        self.assertEqual(got["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assert_refused("O6_NO_REPLY", lambda: engine.build_answer_receipt(self.db, self.new_run()["run_id"], [], [], reply))
        self.assert_refused("O6_REPLY_MISMATCH", lambda: engine.build_answer_receipt(self.db, run["run_id"], [], [], reply + " "))
        self.assert_refused("O6_REPLY_MISMATCH", lambda: engine.build_answer_receipt(self.db, run["run_id"], [], []))
        self.assert_refused("O6_UNKNOWN_RUN", lambda: engine.build_answer_receipt(self.db, 999, [], []))
        self.assert_refused("O6_BAD_RECEIPTS", lambda: engine.build_answer_receipt(self.db, run["run_id"], [{"rule_id": "x"}], [], reply))

    def test_o6_05_packet_only_receipt_without_a_reply(self):
        run = self.new_run()
        got = engine.build_answer_receipt(self.db, run["run_id"], [self.RULE_RECEIPT], self.CASE_RECEIPTS)
        self.assertEqual(got["status"], "PACKET_ONLY")
        self.assertEqual(got["units_used"], ["U-001", "U-002", "U-003", "U-004"])
        self.assertEqual(got["gaps"], [])
        self.assertEqual(len(got["rules"]), 1)
        self.assertEqual(len(got["case_law"]), 1)

    def test_o6_05_rejected_reply_never_shown(self):
        run = self.new_run()
        reply = "## 1. Manifest Receipt\nThe made-up secret words are here."
        checked = engine.accept_reply_for_run(self.db, run["run_id"], reply)
        self.assertEqual(checked["status"], "REJECTED")
        got = engine.build_answer_receipt(self.db, run["run_id"], [self.RULE_RECEIPT], self.CASE_RECEIPTS, reply)
        self.assertEqual(set(got), {"status", "reasons", "notice"})
        self.assertEqual(got["status"], "REJECTED")
        self.assertTrue(got["reasons"])
        self.assertNotIn("secret words", str(got))


if __name__ == "__main__":
    unittest.main()
