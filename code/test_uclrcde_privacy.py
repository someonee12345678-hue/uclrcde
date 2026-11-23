"""Synthetic offline tests for the personal-information check and release review (Batch SL-2).

Made-up people, matters and texts only, in temporary folders. No network. The SIN
in the tests is built at run time from pieces. Run from code/ with
python3 test_uclrcde_privacy.py.

Inputs: none. Outputs: test results. Errors: a failing test exits non-zero.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_privacy as privacy

MATTER = "MATTER-SYNTH-0001"
AT = "2026-11-23T10:00:00-08:00"
LATER = "2026-11-23T11:00:00-08:00"
CLEAN_TEXT = "Please explain the made-up Example Act in plain words."


def _with_check_digit(first_eight: str) -> str:
    """Add a Luhn check digit to eight digits. Inputs: eight digits. Outputs: nine digits. Errors: none."""
    for digit in "0123456789":
        if privacy._luhn_ok(first_eight + digit):
            return first_eight + digit
    raise AssertionError("no check digit found")


def _sin_text() -> str:
    """A made-up SIN written ddd ddd ddd. Inputs: none. Outputs: text. Errors: none."""
    nine = _with_check_digit("12345678")
    return f"{nine[:3]} {nine[3:6]} {nine[6:]}"


def _big_text() -> str:
    """A made-up text holding one of each kind. Inputs: none. Outputs: text. Errors: none."""
    return (
        "Jane Roe, born 1980-03-04, lives at 12 Example Street, V9Z 9Z9. "
        "Call 604-555-0100 or write to person@example.com. SIN " + _sin_text() + "."
    )


def _settings(**changes) -> dict:
    """Made-up settings with Jane Roe as a name. Inputs: setting changes. Outputs: the loaded settings. Errors: none."""
    data = {"names": ["Jane Roe"]}
    data.update(changes)
    return privacy.load_privacy_settings(json.dumps(data))


def _walk(value) -> list:
    """Every text and number inside a value. Inputs: a value. Outputs: a list of strings. Errors: none."""
    if isinstance(value, dict):
        return [item for pair in value.items() for part in pair for item in _walk(part)]
    if isinstance(value, (list, tuple)):
        return [item for part in value for item in _walk(part)]
    return [str(value)]


class UclrcdeBatchSL2Tests(unittest.TestCase):
    """Tests for instructions SL-2-01 to SL-2-05."""

    @classmethod
    def setUpClass(cls) -> None:
        """Print the batch canary line once. Inputs: none. Outputs: none. Errors: none."""
        print("Canary check: RELEASE = REVIEWED -> doorkeeper")

    def setUp(self) -> None:
        """Make a temporary database with one made-up matter. Inputs: none. Outputs: none. Errors: none."""
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_sl2_")
        self.db = str(Path(self.temp.name) / "state" / "synthetic.db")
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Made-up matter", "BC", "Small Claims", "APPLICANT")

    def tearDown(self) -> None:
        """Remove the temporary folder. Inputs: none. Outputs: none. Errors: none."""
        self.temp.cleanup()

    def _request(self, text: str, settings: dict | None = None) -> dict:
        """Record a made-up release request. Inputs: a text. Outputs: the result. Errors: none."""
        outbound = {"what": "AI hand-off packet", "destination": "ChatGPT, copied by hand", "text": text}
        return privacy.record_release_request(self.db, MATTER, outbound, settings or _settings(), AT)

    def _decide(self, request_id: int, text: str, decision: str = "RELEASE", accept: bool = False) -> dict:
        """Decide a made-up request. Inputs: the id, the text, a decision and the acceptance. Outputs: the result. Errors: none."""
        review = {"decision": decision, "reviewed_by": "Jane Roe", "accept_findings": accept, "at": LATER}
        return privacy.decide_release(self.db, request_id, review, text)

    def test_sl2_01_reads_names_and_defaults(self) -> None:
        """Settings read with defaults filled. Inputs: none. Outputs: none. Errors: none."""
        loaded = _settings()
        self.assertEqual(loaded["kinds"], list(privacy.PV_KINDS))
        self.assertEqual(len(loaded["kinds"]), 7)
        self.assertEqual(loaded["max_chars"], 200000)
        self.assertEqual(loaded["defaults_used"], ["kinds", "max_chars", "terms"])
        mixed = privacy.load_privacy_settings(json.dumps({
            "names": ["zed Roe", "Jane Roe"], "terms": ["Birch Lane Works"], "kinds": ["PHONE", "EMAIL"], "max_chars": 50,
        }))
        self.assertEqual(mixed["names"], ["Jane Roe", "zed Roe"])
        self.assertEqual(mixed["kinds"], ["EMAIL", "PHONE"])
        self.assertEqual(mixed["defaults_used"], [])

    def test_sl2_01_refuses_bad_settings(self) -> None:
        """Bad settings are refused with PV_BAD_SETTINGS. Inputs: none. Outputs: none. Errors: none."""
        bad = [
            '{"names": ["J"]}', '{"kinds": ["NAME"]}', '{"names": ["Jane Roe", "jane roe"]}',
            '{"name": ["Jane Roe"]}', '{"max_chars": true}', '{"max_chars": 0}', '{"max_chars": 2000001}',
            '{"names": ["Jane 7"]}', '{"kinds": ["EMAIL", "EMAIL"]}', '{"terms": "street"}', "not json", "[]",
        ]
        for text in bad:
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "^PV_BAD_SETTINGS"):
                    privacy.load_privacy_settings(text)
        with self.assertRaisesRegex(ValueError, "^PV_BAD_SETTINGS"):
            privacy.load_privacy_settings(b"{}")

    def test_sl2_02_finds_each_kind(self) -> None:
        """Every built-in kind is found and nothing is echoed. Inputs: none. Outputs: none. Errors: none."""
        result = privacy.find_personal_information(_big_text(), _settings())
        self.assertEqual(
            result["counts"],
            {"NAME": 1, "EMAIL": 1, "PHONE": 1, "POSTAL_CODE": 1, "SIN": 1, "CARD": 0, "BIRTH_DATE": 1, "STREET_ADDRESS": 1},
        )
        self.assertFalse(result["clean"])
        self.assertEqual([item["start"] for item in result["findings"]], sorted(item["start"] for item in result["findings"]))
        everything = " | ".join(_walk(result))
        self.assertNotIn("person@example.com", everything)
        self.assertNotIn(_sin_text(), everything)
        self.assertNotIn("".join(_sin_text().split()), everything)
        email = next(item for item in result["findings"] if item["kind"] == "EMAIL")
        self.assertEqual(email["preview"], "pe… (18 chars)")
        clean = privacy.find_personal_information(CLEAN_TEXT, _settings())
        self.assertTrue(clean["clean"])

    def test_sl2_02_refuses_bad_text_and_skips_bad_numbers(self) -> None:
        """Bad numbers are skipped and bad text is refused. Inputs: none. Outputs: none. Errors: none."""
        nine = _with_check_digit("12345678")
        broken = nine[:-1] + str((int(nine[-1]) + 1) % 10)
        spaced = f"{broken[:3]} {broken[3:6]} {broken[6:]}"
        result = privacy.find_personal_information(f"Number {spaced} here.", _settings())
        self.assertEqual(result["counts"]["SIN"], 0)
        self.assertTrue(result["clean"])
        small = privacy.load_privacy_settings('{"max_chars": 10}')
        with self.assertRaisesRegex(ValueError, "^PV_BAD_TEXT"):
            privacy.find_personal_information("x" * 11, small)
        self.assertTrue(privacy.find_personal_information("x" * 10, small)["clean"])
        with self.assertRaisesRegex(ValueError, "^PV_BAD_TEXT"):
            privacy.find_personal_information(b"bytes", _settings())
        with self.assertRaisesRegex(ValueError, "^PV_BAD_SETTINGS"):
            privacy.find_personal_information(CLEAN_TEXT, {"names": []})

    def test_sl2_03_redacts_all_but_the_kept_kinds(self) -> None:
        """A redacted copy keeps only the chosen kinds and is proven clean. Inputs: none. Outputs: none. Errors: none."""
        source = _big_text()
        built = privacy.build_redacted_copy(source, _settings(), ["NAME"])
        self.assertIn("Jane Roe", built["text"])
        self.assertEqual(built["text"].count("[REDACTED]"), 6)
        self.assertEqual(built["kept"], {"NAME": 1})
        self.assertEqual(sum(built["replaced"].values()), 6)
        self.assertNotIn("person@example.com", built["text"])
        again = privacy.find_personal_information(built["text"], _settings())
        self.assertEqual({item["kind"] for item in again["findings"]}, {"NAME"})
        self.assertNotEqual(built["text_sha256"], built["source_sha256"])
        self.assertEqual(built["source_sha256"], privacy._sha(source))
        self.assertEqual(source, _big_text())

    def test_sl2_03_refuses_bad_kinds(self) -> None:
        """Bad keep lists are refused with PV_BAD_KINDS. Inputs: none. Outputs: none. Errors: none."""
        for keep in (["NAMES"], ["EMAIL", "EMAIL"], "EMAIL", [7]):
            with self.subTest(keep=keep):
                with self.assertRaisesRegex(ValueError, "^PV_BAD_KINDS"):
                    privacy.build_redacted_copy(_big_text(), _settings(), keep)
        with self.assertRaisesRegex(ValueError, "^PV_BAD_TEXT"):
            privacy.build_redacted_copy(b"bytes", _settings(), [])

    def test_sl2_04_records_a_request_without_the_text(self) -> None:
        """A request keeps the text's hash and counts, never the text. Inputs: none. Outputs: none. Errors: none."""
        made = self._request(_big_text())
        self.assertEqual(made["status"], "NEEDS_REVIEW")
        self.assertFalse(made["clean"])
        self.assertTrue(made["line"].startswith("Before this leaves: 1 name, 1 email address, "))
        self.assertIn("were found. A person must look at it first.", made["line"])
        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute("SELECT * FROM pv_release_requests").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        for value in rows[0]:
            self.assertNotIn("person@example.com", str(value))
            self.assertNotIn("Example Street", str(value))
        self.assertEqual(rows[0][4], made["text_sha256"])
        clean = self._request(CLEAN_TEXT)
        self.assertEqual(clean["line"], "Before this leaves: nothing personal was found by the rules. A person must still look at it first.")
        self.assertEqual(clean["status"], "NEEDS_REVIEW")
        one = self._request("Write to person@example.com", _settings())
        self.assertEqual(one["line"], "Before this leaves: 1 email address was found. A person must look at it first.")
        two = self._request("Mail a@example.com and b@example.com and call 604-555-0100", _settings())
        self.assertEqual(two["line"], "Before this leaves: 2 email addresses and 1 phone number were found. A person must look at it first.")

    def test_sl2_04_refuses_unknown_matters_and_bad_shapes(self) -> None:
        """Unknown matters, shapes and times are refused. Inputs: none. Outputs: none. Errors: none."""
        outbound = {"what": "Lawyer brief", "destination": "A lawyer", "text": CLEAN_TEXT}
        with self.assertRaisesRegex(ValueError, "^PV_UNKNOWN_MATTER"):
            privacy.record_release_request(self.db, "MATTER-SYNTH-9999", outbound, _settings(), AT)
        with self.assertRaisesRegex(ValueError, "^PV_BAD_RELEASE"):
            privacy.record_release_request(self.db, MATTER, {"what": "Lawyer brief", "text": CLEAN_TEXT}, _settings(), AT)
        with self.assertRaisesRegex(ValueError, "^PV_BAD_RELEASE"):
            privacy.record_release_request(self.db, MATTER, dict(outbound, what=""), _settings(), AT)
        with self.assertRaisesRegex(ValueError, "^PV_BAD_TIME"):
            privacy.record_release_request(self.db, MATTER, outbound, _settings(), "2026-11-23T10:00")
        with self.assertRaisesRegex(ValueError, "^PV_BAD_TEXT"):
            privacy.record_release_request(self.db, MATTER, dict(outbound, text=b"bytes"), _settings(), AT)
        with self.assertRaisesRegex(ValueError, "^PV_BAD_SETTINGS"):
            privacy.record_release_request(self.db, MATTER, outbound, {}, AT)
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pv_release_requests").fetchone()[0], 0)
        finally:
            conn.close()

    def test_sl2_05_allows_only_the_reviewed_text(self) -> None:
        """Only the reviewed, unchanged and accepted text is allowed. Inputs: none. Outputs: none. Errors: none."""
        first = self._request(CLEAN_TEXT)
        allowed = self._decide(first["request_id"], CLEAN_TEXT)
        self.assertTrue(allowed["allowed"])
        self.assertIsNone(allowed["reason"])
        self.assertEqual(allowed["reviewed_by"], "Jane Roe")
        second = self._request(CLEAN_TEXT)
        changed = self._decide(second["request_id"], CLEAN_TEXT + "!")
        self.assertFalse(changed["allowed"])
        self.assertEqual(changed["reason"], "the text changed after the request; make a new request")
        third = self._request(_big_text())
        refused = self._decide(third["request_id"], _big_text())
        self.assertFalse(refused["allowed"])
        self.assertEqual(refused["reason"], "personal information was found and Jane Roe did not accept it")
        fourth = self._request(_big_text())
        self.assertTrue(self._decide(fourth["request_id"], _big_text(), accept=True)["allowed"])
        fifth = self._request(CLEAN_TEXT)
        held = self._decide(fifth["request_id"], CLEAN_TEXT, decision="HOLD", accept=True)
        self.assertEqual((held["allowed"], held["reason"]), (False, "held by Jane Roe"))
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pv_release_decisions").fetchone()[0], 5)
        finally:
            conn.close()

    def test_sl2_05_refuses_second_and_unknown_decisions(self) -> None:
        """A request is decided once, and bad reviews are refused. Inputs: none. Outputs: none. Errors: none."""
        first = self._request(CLEAN_TEXT)
        self._decide(first["request_id"], CLEAN_TEXT)
        with self.assertRaisesRegex(ValueError, "^PV_ALREADY_DECIDED"):
            self._decide(first["request_id"], CLEAN_TEXT)
        with self.assertRaisesRegex(ValueError, "^PV_UNKNOWN_REQUEST"):
            self._decide(999, CLEAN_TEXT)
        second = self._request(CLEAN_TEXT)
        good = {"decision": "RELEASE", "reviewed_by": "Jane Roe", "accept_findings": False, "at": LATER}
        for review in (
            dict(good, decision="SEND"), dict(good, at="2026-11-23T09:00:00-08:00"), dict(good, at="2026-11-23T11:00"),
            dict(good, accept_findings="yes"), dict(good, reviewed_by=""), {"decision": "RELEASE"},
        ):
            with self.subTest(review=review):
                with self.assertRaisesRegex(ValueError, "^PV_BAD_REVIEW"):
                    privacy.decide_release(self.db, second["request_id"], review, CLEAN_TEXT)
        with self.assertRaisesRegex(ValueError, "^PV_BAD_TEXT"):
            privacy.decide_release(self.db, second["request_id"], good, b"bytes")
        self.assertTrue(privacy.decide_release(self.db, second["request_id"], good, CLEAN_TEXT)["allowed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
