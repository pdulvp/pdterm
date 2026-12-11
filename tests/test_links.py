"""Liens du terminal : OSC 8, adresses et chemins fichier:ligne."""

import curses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm import vt  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import (App, _link_in_text, _open_command,  # noqa: E402
                       _row_text)


def feed(emu, text):
    emu.feed(text.encode())


class TestOsc8(unittest.TestCase):
    def setUp(self):
        self.emu = vt.Terminal(40, 5)

    def lien(self, x, y=0):
        return self.emu.link_of(self.emu.grid[y][x])

    def test_lien_et_fin_de_lien(self):
        feed(self.emu, "a\x1b]8;;https://ex.org/p\x1b\\lien\x1b]8;;\x1b\\ b")
        self.assertIsNone(self.lien(0))
        self.assertEqual(self.lien(1), "https://ex.org/p")
        self.assertEqual(self.lien(4), "https://ex.org/p")
        self.assertIsNone(self.lien(5))

    def test_terminateur_bel_et_parametres(self):
        feed(self.emu, "\x1b]8;id=7;https://a.b/\x07x\x1b]8;;\x07y")
        self.assertEqual(self.lien(0), "https://a.b/")
        self.assertIsNone(self.lien(1))

    def test_sgr_conserve_le_lien(self):
        feed(self.emu, "\x1b]8;;https://a.b/\x1b\\\x1b[1mx\x1b[0my")
        self.assertEqual(self.lien(0), "https://a.b/")
        self.assertEqual(self.lien(1), "https://a.b/")
        self.assertFalse(self.emu.grid[0][1][3] & vt.BOLD)

    def test_deux_liens_distincts(self):
        feed(self.emu, "\x1b]8;;http://un\x1b\\a\x1b]8;;http://deux\x1b\\b")
        self.assertEqual((self.lien(0), self.lien(1)),
                         ("http://un", "http://deux"))

    def test_caractere_large_et_reinitialisation(self):
        feed(self.emu, "\x1b]8;;http://w\x1b\\中\x1b]8;;\x1b\\")
        self.assertEqual(self.lien(0), "http://w")
        self.assertEqual(self.lien(1), "http://w")
        feed(self.emu, "\x1b]8;;http://x\x1b\\\x1bcz")
        self.assertIsNone(self.lien(0))


class TestDetection(unittest.TestCase):
    def setUp(self):
        self.fichiers = {"src/main.py": "/w/src/main.py",
                         "README.md": "/w/README.md"}
        self.resolve = lambda n: self.fichiers.get(n)

    def trouve(self, texte, mot):
        return _link_in_text(texte, texte.index(mot) + 1, self.resolve)

    def test_url(self):
        t = "voir (https://exemple.org/a?b=1&c=2). fin"
        self.assertEqual(self.trouve(t, "exemple"),
                         ("url", "https://exemple.org/a?b=1&c=2"))
        self.assertIsNone(_link_in_text(t, 0, self.resolve))
        self.assertIsNone(_link_in_text(t, len(t) - 1, self.resolve))

    def test_chemin_ligne_colonne(self):
        t = "error: src/main.py:12:5: boom"
        self.assertEqual(self.trouve(t, "main"),
                         ("file", "/w/src/main.py", 12, 5))
        t = "  File README.md:3"
        self.assertEqual(self.trouve(t, "README"),
                         ("file", "/w/README.md", 3, None))
        self.assertEqual(self.trouve("lire README.md", "README"),
                         ("file", "/w/README.md", None, None))

    def test_fichier_inexistant_ignore(self):
        self.assertIsNone(self.trouve("voir absent.py:1", "absent"))

    def test_row_text_caractere_large(self):
        emu = vt.Terminal(10, 2)
        feed(emu, "中ab")
        self.assertEqual(_row_text(emu.grid[0], 10)[:4], "中 ab")


class TestCommande(unittest.TestCase):
    def test_modele_editeur(self):
        self.assertEqual(
            _open_command("/w/a b.py", 12, 5, "code -g {file}:{line}:{column}"),
            ["code", "-g", "/w/a b.py:12:5"])
        self.assertEqual(_open_command("/w/x", None, None, "vim"),
                         ["vim", "/w/x"])

    def test_ouvreur_systeme(self):
        cmd = _open_command("/w/x", 3, None, "")
        self.assertEqual(cmd[-1], "/w/x")


class Ecran:
    def getmaxyx(self):
        return (40, 120)


class TestCtrlClic(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        open(os.path.join(self.dir, "main.py"), "w").close()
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
        self.opened = []
        self.app._open_target = lambda t: self.opened.append(t) or True
        with self.sess.view() as emu:
            feed(emu, "\x1b[2J\x1b[Hcode main.py:7 et "
                      "\x1b]8;;https://a.b/c\x1b\\ici\x1b]8;;\x1b\\ "
                      "http://x.y/z\r\n")
        lay = self.app._layout()
        self.ty, self.tx = lay["term"][0], lay["term"][1]
        self.app._view_start = len(self.sess.emulator.scrollback)

    def tearDown(self):
        self.sess.kill()

    def souris(self, col, bstate):
        original = curses.getmouse
        curses.getmouse = lambda: (0, self.tx + col, self.ty + 1, 0, bstate)
        try:
            self.app._handle_mouse()
        finally:
            curses.getmouse = original

    def test_ctrl_clic_ouvre(self):
        ctrl = curses.BUTTON_CTRL
        self.souris(7, curses.BUTTON1_CLICKED | ctrl)
        self.assertEqual(self.opened[-1][:1], ("file",))
        self.assertEqual(self.opened[-1][1:],
                         (os.path.join(self.dir, "main.py"), 7, None))
        self.souris(19, curses.BUTTON1_RELEASED | ctrl)
        self.assertEqual(self.opened[-1], ("url", "https://a.b/c"))
        self.souris(26, curses.BUTTON1_CLICKED | ctrl)
        self.assertEqual(self.opened[-1], ("url", "http://x.y/z"))

    def test_sans_ctrl_ou_sans_lien_rien(self):
        self.souris(7, curses.BUTTON1_CLICKED)
        self.souris(1, curses.BUTTON1_CLICKED | curses.BUTTON_CTRL)
        self.souris(7, curses.BUTTON1_PRESSED | curses.BUTTON_CTRL)
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main()
