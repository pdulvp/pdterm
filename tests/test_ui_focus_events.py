"""Mode 1004 : CSI I / CSI O selon le focus du terminal d'un agent."""

import curses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class Ecran:
    def getmaxyx(self):
        return (40, 120)


class TestFocus(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "cat")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.app.focus = "agents"
        ws = self.store.get("ws1")
        self.app._spawn_session(ws, ws["agents"][0])
        self.sess = self.app.sessions[("ws1", "a1")]
        self.sent = []
        self.sess.write = lambda data: self.sent.append(data)

    def tearDown(self):
        self.sess.kill()

    def test_rien_sans_le_mode(self):
        self.app._send_focus_events()
        self.app.focus = "terminal"
        self.app._send_focus_events()
        self.assertEqual(self.sent, [])

    def test_changements_de_focus(self):
        with self.sess.view() as emu:
            emu.feed(b"\x1b[?1004h")
        self.app.focus = "terminal"
        self.app._send_focus_events()
        self.assertEqual(self.sent, [])         # il se croit au focus
        self.app.focus = "agents"
        self.app._send_focus_events()
        self.app._send_focus_events()
        self.assertEqual(self.sent, [b"\x1b[O"])
        self.app.focus = "terminal"
        self.app._send_focus_events()
        self.assertEqual(self.sent, [b"\x1b[O", b"\x1b[I"])

    def test_active_sans_le_focus(self):
        with self.sess.view() as emu:
            emu.feed(b"\x1b[?1004h")
        self.app._send_focus_events()           # focus sur les agents
        self.assertEqual(self.sent, [b"\x1b[O"])

    def test_vue_historique_sans_focus(self):
        with self.sess.view() as emu:
            emu.feed(b"\x1b[?1004h")
        self.app.focus = "terminal"
        self.app._send_focus_events()
        self.app.history_forced = ("ws1", "a1")
        self.app._send_focus_events()
        self.assertEqual(self.sent, [b"\x1b[O"])


if __name__ == "__main__":
    unittest.main()
