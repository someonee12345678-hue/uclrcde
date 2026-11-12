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


if __name__ == "__main__":
    unittest.main()
