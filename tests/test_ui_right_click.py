"""Clic droit sur un agent : historique affiché même s'il tourne."""

import curses
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class Ecran:
    def __init__(self):
        self.calls = []

    def erase(self):
        pass

    def getmaxyx(self):
        return (40, 120)

    def addstr(self, y, x, text, attr=0):
        self.calls.append((y, x, str(text), attr))

    def refresh(self):
        pass


class TestClicDroitAgent(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "cat")
        self.store.add_agent("ws1", "a2", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        ws = self.store.get("ws1")
        self.assertTrue(self.app._spawn_session(ws, ws["agents"][0]))
        self.sess = self.app.sessions[("ws1", "a1")]
        self.app.selected_agent = "a1"
        self.app.focus = "terminal"
        self.ay = self.app._layout()["ag"][0]

    def tearDown(self):
        self.sess.kill()

    def souris(self, x, y, bstate):
        original = curses.getmouse
        curses.getmouse = lambda: (0, x, y, 0, bstate)
        try:
            self.app._handle_mouse()
        finally:
            curses.getmouse = original

    def test_clic_droit_affiche_l_historique(self):
        self.assertFalse(self.app._journal_view_visible())
        self.souris(3, self.ay + 2, curses.BUTTON3_PRESSED)
        self.souris(3, self.ay + 2, curses.BUTTON3_RELEASED)
        self.assertTrue(self.sess.is_running())
        self.assertEqual(self.app.selected_agent, "a1")
        self.assertTrue(self.app._journal_view_visible())
        self.app.stdscr.calls = []
        self.app._draw()
        texte = " ".join(c[2] for c in self.app.stdscr.calls)
        self.assertIn("LANCEMENTS", texte.upper())

    def test_clic_droit_sur_un_autre_agent(self):
        self.souris(3, self.ay + 4, curses.BUTTON3_CLICKED)
        self.assertEqual(self.app.selected_agent, "a2")
        self.assertTrue(self.app._journal_view_visible())

    def test_la_saisie_ne_part_pas_au_pty(self):
        self.souris(3, self.ay + 2, curses.BUTTON3_CLICKED)
        écrit = []
        self.sess.write = lambda data: écrit.append(data)
        self.app._handle_key("x")
        self.app._handle_key(("paste", "coller"))
        self.assertEqual(écrit, [])
        # Entrée : retour au terminal, sans rien envoyer.
        self.app._handle_key("\r")
        self.assertFalse(self.app._journal_view_visible())
        self.assertEqual(écrit, [])
        self.app._handle_key("y")
        self.assertEqual(écrit, [b"y"])

    def test_echap_et_clic_gauche_ramenent_le_terminal(self):
        self.souris(3, self.ay + 2, curses.BUTTON3_CLICKED)
        self.app._handle_key("\x1b")
        self.assertFalse(self.app._journal_view_visible())
        self.souris(3, self.ay + 2, curses.BUTTON3_CLICKED)
        self.assertTrue(self.app._journal_view_visible())
        self.souris(3, self.ay + 2, curses.BUTTON1_CLICKED)
        self.assertFalse(self.app._journal_view_visible())

    def test_relance_revient_au_terminal(self):
        self.souris(3, self.ay + 2, curses.BUTTON3_CLICKED)
        ws = self.store.get("ws1")
        self.assertTrue(self.app._spawn_session(ws, ws["agents"][0]))
        self.sess = self.app.sessions[("ws1", "a1")]
        self.assertFalse(self.app._journal_view_visible())


if __name__ == "__main__":
    unittest.main()
