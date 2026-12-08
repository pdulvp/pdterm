"""Transmission de la souris à un agent qui en demande le suivi.

Les suites d'événements reproduisent ce que ncurses rapporte : clic
rapide fusionné, mouvement sans bit de bouton, pression absorbée lors
d'un glisser rapide.
"""

import curses
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402
from pdterm.vt import Terminal  # noqa: E402

MOVE = curses.REPORT_MOUSE_POSITION
PRESS = curses.BUTTON1_PRESSED
RELEASE = curses.BUTTON1_RELEASED


class Ecran:
    def getmaxyx(self):
        return (40, 120)


class Agent:
    def __init__(self, modes=(1000, 1002, 1006)):
        self.emu = Terminal(80, 24)
        for mode in modes:
            self.emu.feed(b"\x1b[?%dh" % mode)
        self.sent = b""

    def view(self):
        return nullcontext(self.emu)

    def write(self, data):
        self.sent += data

    def is_running(self):
        return True


@unittest.skipIf(sys.platform == "win32", "comportement ncurses")
class TestSourisAgent(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.app = App(Ecran(), Store(os.path.join(tmp, "config.json")))
        self.agent = Agent()
        self.app._current_session = lambda: self.agent
        self.ty, self.tx, self.tw, self.th = self.app._layout()["term"]

    def event(self, col, row, bstate):
        pos = (0, self.tx + col, self.ty + 1 + row, 0, bstate)
        with mock.patch("curses.getmouse", return_value=pos):
            self.app._handle_mouse()

    def test_clic_rapide(self):
        self.event(4, 4, curses.BUTTON1_CLICKED)
        self.assertEqual(self.agent.sent, b"\x1b[<0;5;5M\x1b[<0;5;5m")

    def test_glisser(self):
        self.event(4, 4, PRESS)
        self.event(7, 4, MOVE)
        self.event(11, 4, RELEASE)
        self.assertEqual(self.agent.sent,
                         b"\x1b[<0;5;5M\x1b[<32;8;5M\x1b[<0;12;5m")
        self.assertIsNone(self.app._mouse_held)

    def test_glisser_bouton_droit(self):
        self.event(4, 4, curses.BUTTON3_PRESSED)
        self.event(7, 4, MOVE)
        self.event(7, 4, curses.BUTTON3_RELEASED)
        self.assertEqual(self.agent.sent,
                         b"\x1b[<2;5;5M\x1b[<34;8;5M\x1b[<2;8;5m")

    def test_pression_absorbee(self):
        self.event(7, 4, MOVE)
        self.event(11, 4, MOVE)
        self.event(11, 4, RELEASE)
        self.assertEqual(
            self.agent.sent,
            b"\x1b[<0;8;5M\x1b[<32;8;5M\x1b[<32;12;5M\x1b[<0;12;5m")

    def test_relachement_hors_zone(self):
        self.event(4, 4, PRESS)
        self.agent.sent = b""
        pos = (0, 0, 39, 0, RELEASE)   # barre d'état, à gauche
        with mock.patch("curses.getmouse", return_value=pos):
            self.app._handle_mouse()
        self.assertEqual(self.agent.sent,
                         b"\x1b[<0;1;%dm" % min(self.th - 1, 24))
        self.assertIsNone(self.app._mouse_held)

    def test_mode_1000_sans_mouvement(self):
        self.agent = Agent(modes=(1000, 1006))
        self.event(4, 4, PRESS)
        self.event(7, 4, MOVE)
        self.event(7, 4, RELEASE)
        self.assertEqual(self.agent.sent, b"\x1b[<0;5;5M\x1b[<0;8;5m")

    def test_mode_1000_pression_absorbee(self):
        self.agent = Agent(modes=(1000, 1006))
        self.event(7, 4, MOVE)
        self.event(11, 4, MOVE)
        self.event(11, 4, RELEASE)
        self.assertEqual(self.agent.sent, b"\x1b[<0;8;5M\x1b[<0;12;5m")

    def test_survol_windows_reserve_au_mode_1003(self):
        cases = (((1000, 1006), b""),
                 ((1000, 1002, 1006), b""),
                 ((1000, 1003, 1006), b"\x1b[<35;8;5M"))
        for modes, attendu in cases:
            with self.subTest(modes=modes):
                self.agent = Agent(modes=modes)
                with mock.patch("sys.platform", "win32"):
                    self.event(7, 4, MOVE)
                self.assertEqual(self.agent.sent, attendu)


if __name__ == "__main__":
    unittest.main()
