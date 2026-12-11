"""Titre de fenêtre (OSC 0/2) de l'agent, affiché à côté de son nom."""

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
from pdterm.ui import App, _clean_title  # noqa: E402


class Ecran:
    def __init__(self):
        self.calls = []

    def erase(self):
        pass

    def getmaxyx(self):
        return (30, 100)

    def addstr(self, y, x, t, a=0):
        self.calls.append((y, x, str(t), a))

    def refresh(self):
        pass


class TestTitre(unittest.TestCase):
    def test_nettoyage(self):
        self.assertEqual(_clean_title("  a\x1b[0m\tb \n c ", "x"), "a [0m b c")
        self.assertEqual(_clean_title("claude", "claude"), "")
        self.assertEqual(_clean_title("", "claude"), "")
        self.assertEqual(_clean_title(None, "claude"), "")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "cat")
        self.store.add_agent("ws1", "a2", "cat")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.app.focus = "terminal"
        ws = self.store.get("ws1")
        self.app._spawn_session(ws, ws["agents"][0])
        self.sess = self.app.sessions[("ws1", "a1")]

    def tearDown(self):
        self.sess.kill()

    def textes(self):
        self.app.stdscr.calls = []
        self.app._draw()
        return [c[2] for c in self.app.stdscr.calls]

    def test_titre_dans_la_liste_et_le_terminal(self):
        with self.sess.view() as emu:
            emu.feed(b"\x1b]2;Refactor du parseur\x07")
        self.assertEqual(self.app._agent_title("a1"), "Refactor du parseur")
        textes = self.textes()
        # Panneau étroit : titre tronqué avec « … ».
        self.assertTrue(any("a1 Refactor du" in t and t.rstrip().endswith(
            "\u2026") for t in textes))
        self.assertTrue(any("TERMINAL" in t and "Refactor du parseur" in t
                            for t in textes))

    def test_sans_titre_ou_agent_arrete(self):
        self.assertEqual(self.app._agent_title("a1"), "")
        self.assertEqual(self.app._agent_title("a2"), "")
        with self.sess.view() as emu:
            emu.feed(b"\x1b]0;travail\x07")
        self.sess.kill()
        import time
        for _ in range(100):
            if not self.sess.is_running():
                break
            time.sleep(0.02)
        self.assertEqual(self.app._agent_title("a1"), "")


if __name__ == "__main__":
    unittest.main()
