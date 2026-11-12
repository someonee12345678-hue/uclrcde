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


if __name__ == "__main__":
    unittest.main()
