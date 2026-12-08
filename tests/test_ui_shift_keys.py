"""Touches avec Maj traduites par curses : transmises à l'agent."""

import curses
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402
from pdterm.vt import Terminal  # noqa: E402


class Agent:
    def __init__(self):
        self.emu = Terminal(80, 24)
        self.sent = b""

    def view(self):
        return nullcontext(self.emu)

    def write(self, data):
        self.sent += data

    def is_running(self):
        return True


class TestTouchesMaj(unittest.TestCase):

    def test_sequences_xterm(self):
        tmp = tempfile.mkdtemp()
        app = App(None, Store(os.path.join(tmp, "config.json")))
        cases = (("KEY_SR", b"A"), ("KEY_SF", b"B"), ("KEY_SRIGHT", b"C"),
                 ("KEY_SLEFT", b"D"), ("KEY_SHOME", b"H"),
                 ("KEY_SEND", b"F"))
        for name, final in cases:
            with self.subTest(name):
                agent = Agent()
                app._current_session = lambda: agent
                app._terminal_key(getattr(curses, name))
                self.assertEqual(agent.sent, b"\x1b[1;2" + final)


if __name__ == "__main__":
    unittest.main()
