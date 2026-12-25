"""Le script pdterm-notify : un curl vers le serveur de notifications."""

import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.notify import NotificationHub, start_notify_server  # noqa: E402

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "pdterm-notify")


@unittest.skipUnless(shutil.which("curl") and shutil.which("bash"),
                     "curl et bash requis")
class TestScript(unittest.TestCase):
    def setUp(self):
        self.hub = NotificationHub()
        self.server, port = start_notify_server(self.hub, port=47920)
        self.addCleanup(self.server.shutdown)
        self.env = dict(os.environ, PDTERM_AGENT_ID="ag1",
                        PDTERM_NOTIFY_URL="http://localhost:%d/" % port)

    def run_script(self, *args, env=None):
        return subprocess.run([SCRIPT, *args], env=env or self.env,
                              capture_output=True, text=True)

    def test_envoi(self):
        r = self.run_script("warning", "Disque à 90 % & plus")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([(s, m) for _, s, m in self.hub.for_agent("ag1")],
                         [("WARNING", "Disque à 90 % & plus")])

    def test_statut_seul(self):
        self.assertEqual(self.run_script("OK").returncode, 0)
        self.assertEqual(self.hub.for_agent("ag1")[0][1:], ("OK", ""))

    def test_hors_agent(self):
        env = {"PATH": os.environ["PATH"]}
        r = self.run_script("OK", env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("agent pdterm", r.stderr)

    def test_sans_argument(self):
        self.assertEqual(self.run_script().returncode, 2)

    def test_serveur_injoignable(self):
        env = dict(self.env, PDTERM_NOTIFY_URL="http://localhost:1/")
        self.assertNotEqual(self.run_script("OK", env=env).returncode, 0)


if __name__ == "__main__":
    unittest.main()
