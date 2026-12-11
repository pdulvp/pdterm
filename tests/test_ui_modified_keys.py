"""Touches modifiées (Ctrl+Gauche, Alt+Gauche, Ctrl+Suppr…) transmises
au PTY de l'agent, pour que le déplacement par mot fonctionne."""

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
from pdterm.ui import App, _modified_key_sequence  # noqa: E402


class Ecran:
    def getmaxyx(self):
        return (40, 120)


class TestSequences(unittest.TestCase):
    def test_traduction(self):
        cas = {"kLFT5": b"\x1b[1;5D", "kRIT5": b"\x1b[1;5C",
               "kUP5": b"\x1b[1;5A", "kDN5": b"\x1b[1;5B",
               "kHOM5": b"\x1b[1;5H", "kEND5": b"\x1b[1;5F",
               "kLFT3": b"\x1b[1;3D", "kLFT6": b"\x1b[1;6D",
               "kDC5": b"\x1b[3;5~", "kIC5": b"\x1b[2;5~",
               "kPRV5": b"\x1b[5;5~", "kNXT3": b"\x1b[6;3~"}
        for nom, attendu in cas.items():
            self.assertEqual(_modified_key_sequence(nom), attendu, nom)
            self.assertEqual(_modified_key_sequence(nom.encode()), attendu)

    def test_noms_ignores(self):
        for nom in ("kLFT", "kLFT1", "kLFT9", "KEY_F(1)", "", None,
                    "kcub1", "^X"):
            self.assertIsNone(_modified_key_sequence(nom), nom)


class TestTransmission(unittest.TestCase):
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
        self.app.focus = "terminal"
        ws = self.store.get("ws1")
        self.app._spawn_session(ws, ws["agents"][0])
        self.sess = self.app.sessions[("ws1", "a1")]
        self.sent = []
        self.sess.write = lambda data: self.sent.append(data)
        self.noms = {0x221: b"kLFT5", 0x222: b"kRIT5", 0x223: b"kDC5",
                     0x224: b"kxyz"}
        self._keyname = curses.keyname
        def keyname(k):
            if k not in self.noms:
                raise ValueError("invalid key number")
            return self.noms[k]

        curses.keyname = keyname

    def tearDown(self):
        curses.keyname = self._keyname
        self.sess.kill()

    def test_ctrl_gauche_droite_suppr(self):
        for code in (0x221, 0x222, 0x223):
            self.app._terminal_key(code)
        self.assertEqual(self.sent, [b"\x1b[1;5D", b"\x1b[1;5C",
                                     b"\x1b[3;5~"])

    def test_touche_inconnue_ignoree(self):
        self.app._terminal_key(0x224)
        self.app._terminal_key(0x999)       # keyname échoue (ValueError)
        self.assertEqual(self.sent, [])

    def test_touches_usuelles_inchangees(self):
        self.app._terminal_key(curses.KEY_LEFT)
        self.app._terminal_key(curses.KEY_SLEFT)
        self.assertEqual(self.sent, [b"\x1b[D", b"\x1b[1;2D"])


if __name__ == "__main__":
    unittest.main()
