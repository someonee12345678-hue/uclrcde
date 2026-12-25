"""Tests for the library seed and its loader (B26 job 1a, apccs #606).

Run standalone from the code/ folder:  python3 test_uclrcde_directory.py
"""
import copy
import os
import unittest

import uclrcde_directory as directory


class UclrcdeDirectoryTests(unittest.TestCase):

    def setUp(self):
        self.entries = directory.load_library_seed()

    def test_seed_loads_with_101_entries(self):
        self.assertEqual(len(self.entries), 101)

    def test_json_seed_file_matches_data_module(self):
        if not os.path.exists(directory.SEED_PATH):
            self.skipTest(
                "uclrcde_library_seed.json is not in this copy (the SR-4 "
                "clean copy carries Python files only); the data module "
                "is the working copy there")
        from_file = directory.load_library_seed(directory.SEED_PATH)
        self.assertEqual(from_file, self.entries)

    def test_every_entry_has_owner_address_kind_date_status(self):
        for e in self.entries:
            for field in ("owner", "url", "kind", "checked", "status"):
                self.assertTrue(str(e.get(field, "")).strip(),
                                "%s missing %s" % (e.get("id"), field))

    def test_every_entry_says_what_it_does_not_cover(self):
        for e in self.entries:
            self.assertTrue(str(e.get("not_covers", "")).strip(), e["id"])

    def test_ids_are_unique(self):
        ids = [e["id"] for e in self.entries]
        self.assertEqual(len(ids), len(set(ids)))

    def test_coverage_counts(self):
        cov = directory.library_coverage(self.entries)
        self.assertEqual(cov["entries"],
                         cov["ok"] + cov["refused"] + cov["failed"])
        self.assertEqual(cov["ok"], 91)
        self.assertEqual(cov["refused"], 4)
        self.assertEqual(cov["failed"], 6)

    def test_coverage_line(self):
        line = directory.coverage_line(self.entries)
        self.assertIn("101 entries", line)
        self.assertIn("not everything", line)

    def test_refused_entries_are_the_four_that_refused(self):
        refused = {e["id"] for e in
                   directory.entries_by_status(self.entries, "REFUSED")}
        self.assertEqual(refused,
                         {"pbo-scc", "canlii-man", "lslap-man", "canlii-ai"})

    def test_complete_made_up_entry_validates(self):
        good = {
            "id": "made-up-1", "name": "Made-Up Helper",
            "owner": "Made-Up Org", "url": "https://example.com/made-up",
            "kind": "PEOPLE", "checked": "2026-12-25", "status": "OK",
        }
        self.assertEqual(directory.validate_library_entry(good), [])

    def test_made_up_entry_missing_a_required_field_is_refused(self):
        good = {
            "id": "made-up-1", "name": "Made-Up Helper",
            "owner": "Made-Up Org", "url": "https://example.com/made-up",
            "kind": "PEOPLE", "checked": "2026-12-25", "status": "OK",
        }
        for field in ("owner", "checked", "url"):
            bad = copy.deepcopy(good)
            bad[field] = ""
            problems = directory.validate_library_entry(bad)
            self.assertTrue(any(field in p for p in problems),
                            "no %s should be refused" % field)

    def test_made_up_entry_with_unknown_status_is_refused(self):
        bad = {
            "id": "made-up-1", "name": "Made-Up Helper",
            "owner": "Made-Up Org", "url": "https://example.com/made-up",
            "kind": "PEOPLE", "checked": "2026-12-25", "status": "MAYBE",
        }
        self.assertNotEqual(directory.validate_library_entry(bad), [])


if __name__ == "__main__":
    unittest.main()
