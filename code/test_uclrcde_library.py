"""Synthetic offline tests for the legal library pilot (Batch LL-1).

Made-up Acts only (Made-up Example Act), in temporary folders. No network and
no real statute text. Run from code/ with python3 test_uclrcde_library.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import uclrcde_core as core
import uclrcde_library as library
import uclrcde_sources as sources

MATTER = "MATTER-SYNTH-0001"
AT = "2026-11-23T10:00:00-08:00"
URL = "https://example.org/made-up-example-act"
ACT_TEXT = (
    "Made-up Example Act\n"
    "Part 1 — Words used\n"
    "1 In this Act, \"example\" means a made-up thing.\n"
    "2 (1) A person may keep an example.\n"
    "(2) A person who keeps an example must\n"
    "(a) label it, and\n"
    "(b) keep it dry.\n"
    "Part 2 — Other rules\n"
    "3 Nothing in this Act is real.\n"
)
NEWER_TEXT = ACT_TEXT.replace("(b) keep it dry.", "(b) keep it dry and safe.") + "4 Examples may be shared.\n"
NS = {"a": library.AKN_NAMESPACE}


def _identity(version_date: str = "2026-01-01", **more: object) -> dict:
    """A made-up identity. Inputs: a version date and changes. Outputs: an identity dict. Errors: none."""
    data: dict = {
        "series": "sbc", "year": 2099, "chapter": "7", "short_title": "Made-up Example Act",
        "version_date": version_date, "source_url": URL, "licence": "NOT CHECKED",
    }
    data.update(more)
    return data


class UclrcdeBatchLL1Tests(unittest.TestCase):
    """Tests for instructions LL-1-01 to LL-1-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: ACT = ADDRESSED -> librarian")

    def setUp(self) -> None:
        """Make a temporary folder with a made-up library matter. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ll1_")
        self.db = str(Path(self.temp.name) / "library.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up library", "BC", "Legislation", "APPLICANT")

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _lock(self, doc_id: str, text: str) -> None:
        """Lock a made-up Act text. Inputs: a document id and text. Outputs: none. Errors: none."""
        core.ingest_and_lock_legal_source_document(self.db, MATTER, doc_id, "Made-up Example Act", text, "STATUTE")

    def _record(self, doc_id: str = "ACT-A", text: str = ACT_TEXT, version_date: str = "2026-01-01") -> dict:
        """Lock a made-up Act and build its record. Inputs: an id, text and version date. Outputs: the record result. Errors: none."""
        self._lock(doc_id, text)
        return library.build_library_record(self.db, MATTER, doc_id, _identity(version_date), AT)

    def _count(self, sql: str) -> int:
        """Count rows with a plain connection. Inputs: a SELECT COUNT statement. Outputs: the number. Errors: none."""
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql).fetchone()[0]
        finally:
            conn.close()

    def test_ll1_01_builds_the_frbr_addresses(self) -> None:
        """LL-1-01: the three addresses are built. Inputs: none. Outputs: none. Errors: none."""
        result = library.build_work_identity(_identity())
        self.assertEqual(result["work_uri"], "/akn/ca-bc/act/sbc/2099/7")
        self.assertEqual(result["expression_uri"], "/akn/ca-bc/act/sbc/2099/7/eng@2026-01-01")
        self.assertEqual(result["manifestation_uri"], "/akn/ca-bc/act/sbc/2099/7/eng@2026-01-01/!main.xml")
        self.assertEqual(result["country"], "ca-bc")
        self.assertIn("NOT CHECKED against the OASIS text", result["naming_note"])
        self.assertEqual(library.build_work_identity(_identity(series="rsbc", chapter="3.1"))["work_uri"], "/akn/ca-bc/act/rsbc/2099/3.1")

    def test_ll1_01_refuses_bad_identities(self) -> None:
        """LL-1-01: bad identities are refused. Inputs: none. Outputs: none. Errors: none."""
        missing = _identity()
        del missing["licence"]
        extra = _identity(note="x")
        bad = [
            _identity(series="rsa"), _identity(year=1800), _identity(year=True), _identity(chapter="x1"),
            _identity(chapter="12345678901"), _identity(short_title=""), _identity(version_date="2026-02-30"),
            _identity(source_url="http://example.org/made-up"), _identity(licence="  "), missing, extra, "not a dict",
        ]
        for identity in bad:
            with self.assertRaisesRegex(ValueError, "^LL_BAD_IDENTITY"):
                library.build_work_identity(identity)

    def test_ll1_02_splits_a_made_up_act(self) -> None:
        """LL-1-02: the made-up Act is split in order. Inputs: none. Outputs: none. Errors: none."""
        result = library.split_act_provisions(ACT_TEXT)
        self.assertEqual(
            [item["eid"] for item in result["provisions"]],
            ["part_1", "sec_1", "sec_2", "sec_2__subsec_1", "sec_2__subsec_2", "sec_2__subsec_2__para_a", "sec_2__subsec_2__para_b", "part_2", "sec_3"],
        )
        self.assertEqual(result["unplaced_lines"], ["Made-up Example Act"])
        by_eid = {item["eid"]: item for item in result["provisions"]}
        para = by_eid["sec_2__subsec_2__para_a"]
        self.assertEqual(ACT_TEXT[para["start"]:para["end"]], "(a) label it, and\n")
        sub = by_eid["sec_2__subsec_2"]
        self.assertEqual(ACT_TEXT[sub["start"]:sub["end_with_children"]].strip().splitlines()[-1], "(b) keep it dry.")
        self.assertEqual(by_eid["sec_2"]["num"], "2")
        self.assertEqual(by_eid["part_1"]["num"], "Part 1")
        self.assertEqual(result["counts"]["section"], 3)
        self.assertEqual(ACT_TEXT[by_eid["sec_2"]["start"]:by_eid["sec_2"]["end"]], "2 ")

    def test_ll1_02_tells_paragraph_i_from_subparagraph_i_and_refuses_bad_text(self) -> None:
        """LL-1-02: letters and numerals are told apart and bad text is refused. Inputs: none. Outputs: none. Errors: none."""
        letters = "\n".join(f"({chr(code)}) item {chr(code)}" for code in range(ord("a"), ord("i") + 1))
        eids = [item["eid"] for item in library.split_act_provisions("1 Intro words\n" + letters)["provisions"]]
        self.assertIn("sec_1__para_i", eids)
        nested = [item["eid"] for item in library.split_act_provisions("1 Intro words\n(a) first\n(i) one\n(ii) two\n(b) second\n")["provisions"]]
        self.assertIn("sec_1__para_a__subpara_i", nested)
        self.assertIn("sec_1__para_a__subpara_ii", nested)
        self.assertIn("sec_1__para_b", nested)
        decimals = [item["eid"] for item in library.split_act_provisions("3 First\n3.1 Second\n3.10 Third\n3.9 Not a section\n")["provisions"]]
        self.assertEqual(decimals, ["sec_3", "sec_3-1", "sec_3-10"])
        with self.assertRaisesRegex(ValueError, "^LL_BAD_TEXT"):
            library.split_act_provisions("   \n")
        with self.assertRaisesRegex(ValueError, "^LL_BAD_TEXT"):
            library.split_act_provisions(None)  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "^LL_NO_PROVISIONS"):
            library.split_act_provisions("Just some made-up words\nwith no section\n")
        with self.assertRaisesRegex(ValueError, "^LL_REPEATED_EID"):
            library.split_act_provisions("Part 1 — One\n1 Words\nPart 1 — Again\n2 More\n")

    def test_ll1_03_records_a_made_up_act(self) -> None:
        """LL-1-03: a record is built, kept and not added twice. Inputs: none. Outputs: none. Errors: none."""
        result = self._record()
        self.assertEqual(result["provision_count"], 9)
        self.assertEqual(result["public_law_basis"], "NOT CHECKED")
        self.assertFalse(result["already_recorded"])
        root = ET.fromstring(result["xml_text"])
        self.assertEqual(root.tag, "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}akomaNtoso")
        para = root.find(".//a:paragraph[@eId='sec_2__subsec_2__para_a']", NS)
        self.assertEqual(para.find("a:content/a:p", NS).text, "label it, and")
        self.assertEqual(root.find(".//a:part[@eId='part_1']/a:content/a:p", NS).text, "Words used")
        self.assertEqual(root.find(".//a:FRBRExpression/a:FRBRuri", NS).get("value"), "/akn/ca-bc/act/sbc/2099/7/eng@2026-01-01")
        self.assertIsNotNone(root.find(".//a:subsection[@eId='sec_2__subsec_1']", NS))
        again = library.build_library_record(self.db, MATTER, "ACT-A", _identity(), AT)
        self.assertTrue(again["already_recorded"])
        self.assertEqual(again["record_id"], result["record_id"])
        self.assertEqual(again["record_sha256"], result["record_sha256"])
        self.assertEqual(self._count("SELECT COUNT(*) FROM ll_records"), 1)
        self.assertIn("NOT CHECKED", result["licence_note"])

    def test_ll1_03_shows_the_provenance_table_when_there_is_one(self) -> None:
        """LL-1-03: the public-law basis names a provenance table that holds the document. Inputs: none. Outputs: none. Errors: none."""
        self._lock("ACT-A", ACT_TEXT)
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE official_law_provenance (doc_id TEXT)")
        conn.execute("INSERT INTO official_law_provenance (doc_id) VALUES ('ACT-A')")
        conn.commit()
        conn.close()
        result = library.build_library_record(self.db, MATTER, "ACT-A", _identity(), AT)
        self.assertEqual(result["public_law_basis"], "official_law_provenance")

    def test_ll1_03_refuses_unlocked_changed_or_clashing_documents(self) -> None:
        """LL-1-03: unlocked, changed and clashing documents are refused. Inputs: none. Outputs: none. Errors: none."""
        core.init_uclrcde_db_and_register_matter(self.db, "MATTER-SYNTH-0002", "Other made-up matter", "BC", "Legislation", "APPLICANT")
        core.ingest_and_lock_legal_source_document(self.db, "MATTER-SYNTH-0002", "ACT-OTHER", "Other", ACT_TEXT, "STATUTE")
        with self.assertRaisesRegex(ValueError, "^LL_NOT_LOCKED"):
            library.build_library_record(self.db, MATTER, "ACT-OTHER", _identity(), AT)
        with self.assertRaisesRegex(ValueError, "^LL_NOT_LOCKED"):
            library.build_library_record(self.db, MATTER, "ACT-NONE", _identity(), AT)
        self._record("ACT-A")
        self._lock("ACT-B", ACT_TEXT.replace("made-up thing", "made-up item"))
        with self.assertRaisesRegex(ValueError, "^LL_EXPRESSION_EXISTS"):
            library.build_library_record(self.db, MATTER, "ACT-B", _identity(), AT)
        with self.assertRaisesRegex(ValueError, "^LL_BAD_TIME"):
            library.build_library_record(self.db, MATTER, "ACT-B", _identity("2026-02-01"), "2026-11-23T10:00:00")
        with self.assertRaisesRegex(ValueError, "^LL_BAD_IDENTITY"):
            library.build_library_record(self.db, MATTER, "ACT-B", _identity(year=1800), AT)
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE source_documents SET raw_text = raw_text || 'x' WHERE doc_id = 'ACT-B'")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(ValueError, "^LL_ORIGINAL_CHANGED"):
            library.build_library_record(self.db, MATTER, "ACT-B", _identity("2026-02-01"), AT)

    def test_ll1_04_shows_the_words_and_their_dates(self) -> None:
        """LL-1-04: one provision shows its words and dates. Inputs: none. Outputs: none. Errors: none."""
        uri = self._record()["expression_uri"]
        sources.record_law_section_dates(self.db, "ACT-A", "2", "2026-01-01", None, URL, "Jane Roe")
        found = library.look_up_provision(self.db, uri, "sec_2__subsec_2", "2026-03-01")
        self.assertTrue(found["text"].startswith("(2) A person who keeps an example must"))
        self.assertTrue(found["text"].endswith("(b) keep it dry."))
        self.assertTrue(found["quote_check"]["verified"])
        self.assertEqual(found["in_force"]["status"], "IN_FORCE")
        self.assertEqual(found["source"]["doc_id"], "ACT-A")
        self.assertEqual(found["notice"], core.LEGAL_INFORMATION_NOTICE)
        self.assertEqual(library.look_up_provision(self.db, uri, "sec_3", "2026-03-01")["in_force"]["status"], "DATE_NOT_CHECKED")
        self.assertIsNone(library.look_up_provision(self.db, uri, "sec_3", None)["in_force"])
        part = library.look_up_provision(self.db, uri, "part_1", "2026-03-01")
        self.assertIsNone(part["in_force"])
        self.assertEqual(part["in_force_note"], "in-force dates are kept per section")

    def test_ll1_04_refuses_unknown_addresses_and_bad_dates(self) -> None:
        """LL-1-04: unknown addresses, bad dates and a changed original are refused. Inputs: none. Outputs: none. Errors: none."""
        uri = self._record()["expression_uri"]
        with self.assertRaisesRegex(ValueError, "^LL_UNKNOWN_EID"):
            library.look_up_provision(self.db, uri, "sec_9", None)
        with self.assertRaisesRegex(ValueError, "^LL_UNKNOWN_EXPRESSION"):
            library.look_up_provision(self.db, "/akn/ca-bc/act/sbc/2099/8/eng@2026-01-01", "sec_1", None)
        with self.assertRaisesRegex(ValueError, "^LL_BAD_DATE"):
            library.look_up_provision(self.db, uri, "sec_1", "2026-13-01")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE source_documents SET raw_text = raw_text || 'x' WHERE doc_id = 'ACT-A'")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(ValueError, "^LL_ORIGINAL_CHANGED"):
            library.look_up_provision(self.db, uri, "sec_1", None)

    def test_ll1_05_lists_changed_and_added_provisions(self) -> None:
        """LL-1-05: changed and added provisions are listed. Inputs: none. Outputs: none. Errors: none."""
        older = self._record("ACT-A")["expression_uri"]
        newer = self._record("ACT-C", NEWER_TEXT, "2026-06-01")["expression_uri"]
        result = library.compare_expressions(self.db, older, newer)
        self.assertEqual(result["counts"], {"SAME": 8, "CHANGED": 1, "ADDED": 1, "REMOVED": 0})
        self.assertEqual(result["lines"], ["sec_2__subsec_2__para_b: CHANGED", "sec_4: ADDED"])
        self.assertEqual(result["work_uri"], "/akn/ca-bc/act/sbc/2099/7")
        self.assertEqual(result["notice"], core.LEGAL_INFORMATION_NOTICE)

    def test_ll1_05_refuses_wrong_order_and_different_works(self) -> None:
        """LL-1-05: wrong order and different works are refused. Inputs: none. Outputs: none. Errors: none."""
        older = self._record("ACT-A")["expression_uri"]
        newer = self._record("ACT-C", NEWER_TEXT, "2026-06-01")["expression_uri"]
        with self.assertRaisesRegex(ValueError, "^LL_BAD_ORDER"):
            library.compare_expressions(self.db, newer, older)
        self._lock("ACT-D", ACT_TEXT)
        other = library.build_library_record(self.db, MATTER, "ACT-D", _identity("2026-09-01", chapter="8"), AT)["expression_uri"]
        with self.assertRaisesRegex(ValueError, "^LL_DIFFERENT_WORKS"):
            library.compare_expressions(self.db, older, other)
        with self.assertRaisesRegex(ValueError, "^LL_UNKNOWN_EXPRESSION"):
            library.compare_expressions(self.db, older, "/akn/ca-bc/act/sbc/2099/7/eng@2030-01-01")


if __name__ == "__main__":
    unittest.main(verbosity=2)
