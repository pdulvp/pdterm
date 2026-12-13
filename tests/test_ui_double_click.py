"""Double clic sur un agent du panneau de gauche : il démarre."""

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
from pdterm.ui import App, DOUBLE_CLICK_DELAY  # noqa: E402


class TestDoubleClicAgent(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.store.add_agent("ws1", "a2", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.started = []
        self.app._start_agent = lambda agent=None: self.started.append(
            agent["name"])
        self.app._fit_displayed = lambda: None
        self.rect = (0, 0, 20, 10)

    def click(self, row, bstate):
        self.app._click_list(self.rect, ["a1", "a2"], 2, 2 * row + 2, "ag",
                             0, bstate)

    def test_double_clic_ncurses(self):
        self.click(0, curses.BUTTON1_CLICKED)
        self.assertEqual(self.started, [])
        self.click(0, curses.BUTTON1_DOUBLE_CLICKED)
        self.assertEqual(self.started, ["a1"])

    def test_deux_pressions_rapides(self):
        self.click(1, curses.BUTTON1_PRESSED)
        self.click(1, curses.BUTTON1_RELEASED)
        self.click(1, curses.BUTTON1_PRESSED)
        self.assertEqual(self.started, ["a2"])

    def test_clic_simple_ne_demarre_pas(self):
        self.click(0, curses.BUTTON1_PRESSED)
        self.click(0, curses.BUTTON1_RELEASED)
        self.assertEqual(self.started, [])
        self.assertEqual(self.app.selected_agent, "a1")

    def test_focus_reste_sur_le_panneau_agents(self):
        self.click(0, curses.BUTTON1_PRESSED)
        self.click(0, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.focus, "agents")
        self.click(0, curses.BUTTON1_PRESSED)      # double clic
        self.click(0, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.focus, "terminal")

    def test_agents_differents(self):
        self.click(0, curses.BUTTON1_CLICKED)
        self.click(1, curses.BUTTON1_CLICKED)
        self.assertEqual(self.started, [])

    def test_clics_trop_espaces(self):
        app = self.app
        self.assertFalse(app._agent_double_click(
            "a1", curses.BUTTON1_CLICKED, now=10.0))
        self.assertFalse(app._agent_double_click(
            "a1", curses.BUTTON1_CLICKED, now=10.0 + DOUBLE_CLICK_DELAY
            + 0.1))
        self.assertTrue(app._agent_double_click(
            "a1", curses.BUTTON1_CLICKED, now=10.6))

    def test_triple_clic_un_seul_demarrage(self):
        self.click(0, curses.BUTTON1_CLICKED)
        self.click(0, curses.BUTTON1_DOUBLE_CLICKED)
        self.click(0, curses.BUTTON1_CLICKED)
        self.assertEqual(self.started, ["a1"])


if __name__ == "__main__":
    unittest.main()
