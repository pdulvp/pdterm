"""Touches Maj et de fonction traduites par curses : vers l'agent."""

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

    def test_touches_de_fonction(self):
        tmp = tempfile.mkdtemp()
        app = App(None, Store(os.path.join(tmp, "config.json")))
        attendu = (b"OP", b"OQ", b"OR", b"OS", b"[15~", b"[17~", b"[18~",
                   b"[19~", b"[20~", b"[21~", b"[23~", b"[24~")
        for n, suite in enumerate(attendu, 1):
            with self.subTest("F%d" % n):
                agent = Agent()
                app._current_session = lambda: agent
                app._terminal_key(curses.KEY_F0 + n)
                self.assertEqual(agent.sent, b"\x1b" + suite)

    def test_sequence_inconnue_transmise(self):
        tmp = tempfile.mkdtemp()
        app = App(None, Store(os.path.join(tmp, "config.json")))
        for suite in ("\x1b[27u", "\x1b\x1b", "\x1bb", "\x03", "é"):
            with self.subTest(suite=repr(suite)):
                agent = Agent()
                app._current_session = lambda: agent
                app._terminal_key(suite)
                self.assertEqual(agent.sent, suite.encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
