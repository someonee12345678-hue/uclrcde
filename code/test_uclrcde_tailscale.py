"""Synthetic offline tests for B22 Tailscale link script (apccs #593).

Made-up data only. Runs phone/tailscale_link.sh with a fake HOME, a fake
tailscale-cli that only logs its arguments, and a real temporary database
for the script's self test. No network, no real Tailscale.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import uclrcde_core as core
import uclrcde_mcp as mcp

CODE_DIR = Path(__file__).resolve().parent
SCRIPT = CODE_DIR.parent / "phone" / "tailscale_link.sh"
MATTER = "MATTER-SYNTH-0001"


class UclrcdeB22TailscaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print("Canary check: TAILSCALE_B22 = SERVE_FIRST -> gavel")

    def setUp(self):
        if not SCRIPT.exists():
            raise unittest.SkipTest("phone/ scripts are not present in this copy (clean-copy proof)")
        self.temp = tempfile.TemporaryDirectory(prefix="uclrcde_ts_")
        root = Path(self.temp.name)
        self.home = root / "home"
        self.data = root / "data"
        self.fakebin = root / "bin"
        for folder in (self.home, self.data, self.fakebin):
            folder.mkdir(parents=True)
        self.log = root / "tailscale-calls.log"
        fake = self.fakebin / "tailscale-cli"
        fake.write_text(f'#!/bin/sh\necho "$@" >> "{self.log}"\n')
        fake.chmod(0o755)
        self.db = self.data / "uclrcde.sqlite3"
        core.init_uclrcde_db_and_register_matter(
            self.db, MATTER, "Jane Roe v. John Doe (made-up)", "BC", "Supreme Court", "APPLICANT")

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, *args, dry=False):
        env = {**os.environ,
               "HOME": str(self.home),
               "PATH": f"{self.fakebin}:{os.environ['PATH']}",
               "UCLRCDE_DATA_DIR": str(self.data),
               "UCLRCDE_CODE_DIR": str(CODE_DIR),
               "UCLRCDE_DB": str(self.db)}
        if dry:
            env["UCLRCDE_DRY_RUN"] = "1"
        return subprocess.run(["bash", str(SCRIPT), *args], env=env,
                              capture_output=True, text=True, timeout=60)

    def calls(self):
        return self.log.read_text() if self.log.exists() else ""

    def make_token(self, mode=0o600):
        token_path = self.data / "mcp_token.txt"
        token_path.write_text(mcp.create_mcp_token(self.db) + "\n")
        os.chmod(token_path, mode)
        return token_path

    def test_refuses_without_auth(self):
        result = self.run_script("start")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("REFUSED", result.stdout)
        self.assertEqual(self.calls(), "")

    def test_refuses_with_loose_token_permissions(self):
        self.make_token(mode=0o644)
        result = self.run_script("start")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("REFUSED", result.stdout)
        self.assertEqual(self.calls(), "")

    def test_start_serves_only_the_mcp_port_by_default(self):
        self.make_token()
        result = self.run_script("start")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.calls()
        self.assertIn("serve --bg 8765", calls)
        self.assertNotIn("funnel", calls)
        self.assertNotIn("8530", calls)  # the workspace page port is never exposed

    def test_funnel_only_when_asked_and_only_the_mcp_port(self):
        self.make_token()
        result = self.run_script("start", "--funnel")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.calls()
        self.assertIn("funnel --bg 8765", calls)
        self.assertNotIn("8530", calls)

    def test_selftest_alone_passes_with_auth_on(self):
        self.make_token()
        result = self.run_script("selftest")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("selftest OK", result.stdout)

    def test_stop_removes_serve_and_funnel(self):
        result = self.run_script("stop")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.calls()
        self.assertIn("serve reset", calls)
        self.assertIn("funnel reset", calls)

    def test_dry_run_prints_and_calls_nothing(self):
        self.make_token()
        result = self.run_script("start", "--funnel", dry=True)
        self.assertIn("DRY-RUN", result.stdout)
        self.assertEqual(self.calls(), "")

    def test_boot_on_writes_serve_only_boot_script(self):
        result = self.run_script("boot-on")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        boot = self.home / ".termux" / "boot" / "uclrcde-tailscale.sh"
        self.assertTrue(boot.exists())
        text = boot.read_text()
        self.assertIn("start", text)
        self.assertNotIn("--funnel", text)
        self.run_script("boot-off")
        self.assertFalse(boot.exists())


if __name__ == "__main__":
    unittest.main()
