import json
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urljoin
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
import uclrcde_job as job


class UclrcdePhoneTests(unittest.TestCase):
    def test_3b_clean_install_opens_the_workspace_not_a_key_form(self):
        """A clean install has no saved key, and must still open on the legal workspace.

        The root address used to redirect to keys.html whenever the source registry reported
        first_run, so every fresh device opened on a key form. Owner, 17 Dec 2026: a clean
        install "starts with just software". The keyless parts of the workspace are the product,
        so source setup is a link from it, never a gate in front of it.
        """
        with tempfile.TemporaryDirectory() as folder:
            runner = SimpleNamespace(home=Path(folder))
            with patch.dict("os.environ", HOME=folder), tempfile.TemporaryFile(dir=folder) as lock:
                message = job.launch(runner, ROOT / "code/uclrcde_start.py", lock)
            child = runner.legal_child
            self.addCleanup(child.wait, 5)
            self.addCleanup(child.terminate)
            with urlopen(message.split()[-1], timeout=2) as response:
                page = response.read().decode()
            self.assertIn("UCLRCDE legal workspace", page)
            self.assertIn(job.NOTICE, page)
            self.assertNotIn("Your sources and free keys", page)
            self.assertIn('href="/keys.html"', page)

    def test_4_busy_port(self):
        try:
            busy = socket.socket()
        except PermissionError:
            self.skipTest("Loopback sockets are disabled")
        with busy, tempfile.TemporaryDirectory() as folder:
            busy.bind(("127.0.0.1", 8530))
            busy.listen()
            runner = SimpleNamespace(home=Path(folder))
            with patch.dict("os.environ", HOME=folder), tempfile.TemporaryFile(dir=folder) as lock:
                message = job.launch(runner, ROOT / "code/uclrcde_start.py", lock)
            child = runner.legal_child
            self.addCleanup(child.wait, 5)
            self.addCleanup(child.terminate)
            address = message.split()[-1]
            self.assertNotIn(":8530/", address)
            with urlopen(address, timeout=2) as response:
                self.assertIn(job.NOTICE, response.read().decode())
            child.terminate()
            child.wait(5)

    @patch.object(job, "eligible", return_value=True)
    def test_1_sync_errors(self, eligible):
        with tempfile.TemporaryDirectory() as folder:
            runner = SimpleNamespace(home=Path(folder), repos_dir=Path(folder), sync_repo=Mock(side_effect=OSError))
            self.assertEqual(job.check(runner), "Clone failed.")
            (Path(folder) / "uclrcde/.git").mkdir(parents=True)
            self.assertEqual(job.check(runner), "Pull failed.")

    def test_3_publish_actual_address_once(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = SimpleNamespace(home=Path(folder), _gh=Mock(), _gh_json=Mock(return_value=[]))
            def start(*args, stdout, **kwargs):
                stdout.write(b"Open in Chrome: http://127.0.0.1:9172/\n")
                stdout.flush()
                return Mock(poll=Mock(return_value=None))

            with patch.object(job.subprocess, "Popen", start), tempfile.TemporaryFile(dir=folder) as lock:
                message = job.launch(runner, "script", lock)
            job.publish(runner, message)
            job.publish(runner, message)
            runner._gh.assert_called_once()
            self.assertIn("http://127.0.0.1:9172/", runner._gh.call_args.args[0][-1])

    def test_5_practice(self):
        page = (ROOT / "ui/index.html").read_text()
        self.assertIn(job.NOTICE, page)
        self.assertIn("No real case files.", page)

    @patch.object(job.subprocess, "check_output")
    def test_1_power_and_wifi(self, read):
        charging = b'{"status":"CHARGING","plugged":"PLUGGED_AC"}'
        read.side_effect = [charging, b'{"supplicant_state":"COMPLETED"}',
                            charging, b'{"supplicant_state":"DISCONNECTED"}',
                            b'{"status":"DISCHARGING","plugged":"UNPLUGGED"}']
        self.assertTrue(job.eligible())
        self.assertFalse(job.eligible())
        self.assertFalse(job.eligible())

    def test_3_process_exit(self):
        runner = SimpleNamespace(repos_dir=ROOT, legal_child=Mock())
        runner.legal_child.poll.return_value = 1
        self.assertIn("Process stopped", job.check(runner))
        self.assertIsNone(runner.legal_child)

    def test_2_manifest(self):
        manifest = json.loads((ROOT / "ui/manifest.webmanifest").read_text())
        base = "http://127.0.0.1:9876/manifest.webmanifest"
        start = urljoin(base, manifest["start_url"])
        self.assertEqual(start, "http://127.0.0.1:9876/")
        self.assertTrue(start.startswith(urljoin(base, manifest["scope"])))


if __name__ == "__main__":
    unittest.main()
