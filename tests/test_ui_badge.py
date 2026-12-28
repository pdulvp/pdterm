"""Badge d'un agent arrêté : résultat de son dernier lancement."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pdterm.session import launch_log_dir  # noqa: E402
from pdterm.ui import App  # noqa: E402


class BadgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp})
        env.start()
        self.addCleanup(env.stop)
        self.app = App.__new__(App)
        self.app.sessions = {}
        self.app.selected_ws = "ws"
        agent = {"id": "a1", "name": "agent"}
        self.app._ws = lambda: {"id": "w1"}
        self.app._agents = lambda: [agent]

    def lancement(self, stamp, code=None):
        d = launch_log_dir("w1", "a1")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, stamp + "-1.log")
        open(path, "w").close()
        if code is not None:
            with open(path + ".exit", "w") as f:
                f.write("%d\n" % code)

    def badge(self):
        return self.app._agent_badge("agent")

    def test_jamais_lance(self):
        self.assertEqual(self.badge(), " ")

    def test_le_dernier_lancement_fait_foi(self):
        self.lancement("20260101-010000", 1)
        self.lancement("20260101-020000", 0)
        self.assertEqual(self.badge(), "✓")
        self.lancement("20260101-030000", -15)
        self.assertEqual(self.badge(), "✗")

    def test_code_inconnu(self):
        self.lancement("20260101-010000")
        self.assertEqual(self.badge(), "✗")

    def test_session_terminee(self):
        for code, attendu in ((0, "✓"), (2, "✗")):
            sess = mock.Mock(exit_code=code)
            sess.is_running.return_value = False
            self.app.sessions[("ws", "agent")] = sess
            self.assertEqual(self.badge(), attendu)


if __name__ == "__main__":
    unittest.main()
