"""Synthetic offline tests for Batch LS-I (BC court AI-rule cards).

Made-up data only. No network. Run from code/ with python3 test_uclrcde_courts.py.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_courts as courts

MATTER = "MATTER-SYNTH-0001"


class UclrcdeBatchLSITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: COURT = CARDS -> shield")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_lsi_")
        self.db = Path(self.temp.name) / "state" / "synthetic.db"
        core.init_uclrcde_db_and_register_matter(self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Provincial Court", "APPLICANT")

    def tearDown(self):
        self.temp.cleanup()

    def rows(self, sql):
        conn = core.open_uclrcde_db(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def lock(self, citation="2099 BCCA 9999"):
        core.ingest_and_lock_legal_source_document(
            self.db, MATTER, f"A2AJ:{citation}", f"Roe v. Doe (made-up), {citation}", "Synthetic law passage.", "PUBLIC_LAW"
        )

    def test_lsi01_loads_two_verified_cards(self):
        shown = courts.load_verified_bc_court_ai_cards(self.db)
        self.assertEqual([c["id"] for c in shown], ["bc_provincial", "civil_resolution_tribunal"])
        self.assertTrue(all(c["verified"] == "VERIFIED" and c["checked_date"] == "2026-11-05" for c in shown))
        self.assertEqual(len(shown[0]["points"]), 8)
        self.assertEqual(len(shown[1]["points"]), 4)
        self.assertEqual(self.rows("SELECT id, verified FROM bc_court_ai_cards ORDER BY id"),
                         [("bc_provincial", "VERIFIED"), ("civil_resolution_tribunal", "VERIFIED")])
        self.assertEqual(courts.load_verified_bc_court_ai_cards(self.db), shown)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM bc_court_ai_audit WHERE action = 'CARD LOADED'"), [(2,)])
        self.assertEqual(self.rows("SELECT matter_id FROM matters"), [(MATTER,)])

    def test_lsi01_hold_item_never_loaded(self):
        courts.load_verified_bc_court_ai_cards(self.db)
        stored = [r[0] for r in self.rows("SELECT id FROM bc_court_ai_cards")]
        for name in courts.UNVERIFIED_COURT_ITEMS_ON_HOLD:
            self.assertNotIn(name, stored)
        self.assertEqual(len(courts.UNVERIFIED_COURT_ITEMS_ON_HOLD), 4)
        self.assertTrue(all(c["verified"] == "VERIFIED" for c in courts.VERIFIED_BC_COURT_AI_CARDS))
        with self.assertRaises(ValueError):
            courts.load_verified_bc_court_ai_cards("  ")
        conn = core.open_uclrcde_db(self.db)
        try:
            conn.execute("UPDATE bc_court_ai_cards SET verified = 'NOT CHECKED' WHERE id = 'civil_resolution_tribunal'")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual([c["id"] for c in courts.load_verified_bc_court_ai_cards(self.db)], ["bc_provincial"])

    def test_lsi02_display_source_returns_numbered_points(self):
        courts.load_verified_bc_court_ai_cards(self.db)
        card = courts.display_source(self.db, "bc_provincial")
        self.assertEqual(len(card["points"]), 8)
        self.assertTrue(card["points"][0].startswith("1. Check your material"))
        self.assertTrue(card["points"][7].startswith("8. You may want to remove personal details"))
        self.assertEqual(card["source_url"], "https://provincialcourt.bc.ca/news-notices-policies-and-practice-directions/enews/07-07-2026")
        self.assertEqual((card["verified"], card["checked_date"]), ("VERIFIED", "2026-11-05"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM bc_court_ai_audit WHERE action = 'REFUSED'"), [(0,)])

    def test_lsi02_display_source_refuses_unverified(self):
        courts.load_verified_bc_court_ai_cards(self.db)
        self.assertEqual(courts.display_source(self.db, "gerber"), {"status": "IGNORED", "card_id": "gerber"})
        self.assertEqual(courts.display_source(self.db, None), {"status": "IGNORED", "card_id": None})
        self.assertEqual(self.rows("SELECT note FROM bc_court_ai_audit WHERE action = 'REFUSED'"),
                         [("NOT A VERIFIED CARD",), ("NOT A VERIFIED CARD",)])

    def test_lsi03_pinpoint_ok(self):
        text = "See 2099 BCCA 9999 at para 12 and 2098 SCC 17, s. 4 for the rule."
        self.assertEqual(courts.check_pinpoint_reminder(self.db, text), {"status": "PINPOINT OK"})
        self.assertEqual(courts.check_pinpoint_reminder(self.db, "No citations here."), {"status": "PINPOINT OK"})

    def test_lsi03_reminder_lists_missing_pinpoint(self):
        text = "See 2099 BCCA 9999 at para 12 and also 2098 SCC 17 for the general idea."
        self.assertEqual(courts.check_pinpoint_reminder(self.db, text),
                         {"status": "REMINDER", "missing_pinpoints": ["2098 SCC 17"]})
        with self.assertRaises(ValueError):
            courts.check_pinpoint_reminder(self.db, None)

    def test_lsi04_note_has_eight_verified_points(self):
        out = courts.plain_ai_note(self.db)
        self.assertEqual(out["status"], "OK")
        self.assertEqual(out["points"], list(courts.VERIFIED_BC_COURT_AI_CARDS[0]["points"]))
        self.assertEqual(len(out["points"]), 8)
        self.assertTrue(out["note"].startswith("Check AI before you use it"))
        self.assertTrue(out["note"].endswith("Never submit anything without reading it."))
        self.assertIn("Look up any law or judgment it cites and read it yourself.", out["note"])

    def test_lsi04_note_excludes_not_checked_items(self):
        note = courts.plain_ai_note(self.db)["note"]
        for text in ("Gerber", "Zhang", "8.3(9)", "Registrar", "NOT CHECKED", "Civil Resolution Tribunal"):
            self.assertNotIn(text, note)
        conn = core.open_uclrcde_db(self.db)
        try:
            conn.execute("UPDATE bc_court_ai_cards SET points_json = '[\"changed\"]' WHERE id = 'bc_provincial'")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(courts.plain_ai_note(self.db), {"status": "IGNORED", "card_id": "bc_provincial"})

    def test_lsi05_unknown_citation_flagged(self):
        out = courts.check_fake_material_guard(self.db, "Evidence relies on 2098 SCC 17 for the point.")
        self.assertFalse(out["proceed"])
        self.assertEqual(out["flagged"], [{"citation": "2098 SCC 17", "status": "NOT_IN_LIBRARY"}])
        self.assertEqual(out["not_checked"], [])
        self.assertEqual(self.rows("SELECT action, note FROM bc_court_ai_audit"), [("POSSIBLE FAKE", "2098 SCC 17 NOT_IN_LIBRARY")])
        with self.assertRaises(ValueError):
            courts.check_fake_material_guard(self.db, 5)

    def test_lsi05_verified_citation_passes(self):
        self.lock()
        out = courts.check_fake_material_guard(self.db, "Evidence relies on 2099 BCCA 9999 at para 3.")
        self.assertEqual(out, {"proceed": True, "flagged": [], "not_checked": []})
        self.assertEqual(self.rows("SELECT COUNT(*) FROM sqlite_master WHERE name = 'bc_court_ai_audit'"), [(0,)])

    def test_lsi05_hold_authority_marked_not_checked(self):
        out = courts.check_fake_material_guard(self.db, "Argument cites Zhang v. Chen, 2024 BCSC 285 and Gerber.")
        self.assertFalse(out["proceed"])
        self.assertEqual(out["flagged"], [])
        self.assertEqual([i["item"] for i in out["not_checked"]], ["gerber", "zhang_chen"])
        self.assertTrue(all(i["label"].endswith("NOT CHECKED") for i in out["not_checked"]))
        self.assertEqual(self.rows("SELECT action, note FROM bc_court_ai_audit"),
                         [("NOT CHECKED", "gerber"), ("NOT CHECKED", "zhang_chen")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
