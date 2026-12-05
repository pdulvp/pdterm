"""Tests de l'émulateur de terminal (pdterm.vt)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.vt import (BOLD, REVERSE, UNDERLINE, Terminal,  # noqa: E402
                       truecolor_to_256)


class VtTest(unittest.TestCase):
    def term(self, cols=20, rows=6, **kw):
        return Terminal(cols, rows, **kw)

    def text_at(self, t, y):
        """Texte de la ligne y de l'écran courant (hors historique)."""
        return "".join(c[0] for c in t.grid[y]).rstrip()

    # -- texte et déplacements ------------------------------------------------

    def test_plain_text(self):
        t = self.term()
        t.feed(b"hello")
        self.assertEqual(self.text_at(t, 0), "hello")
        self.assertEqual((t.x, t.y), (5, 0))

    def test_lf_cr(self):
        t = self.term()
        t.feed(b"abc\r\ndef")
        self.assertEqual(self.text_at(t, 1), "def")

    def test_cup(self):
        t = self.term()
        t.feed(b"\x1b[3;5HX")
        self.assertEqual(self.text_at(t, 2), "    X")
        self.assertEqual((t.x, t.y), (5, 2))

    def test_cursor_moves(self):
        t = self.term()
        t.feed(b"AB\x1b[2D__")
        self.assertEqual(self.text_at(t, 0), "__")

    def test_wraparound_deferred(self):
        t = self.term(cols=5, rows=3)
        t.feed(b"abcde")          # wrap différé après la 5e colonne
        self.assertEqual((t.x, t.y), (4, 0))
        t.feed(b"f")
        self.assertEqual(self.text_at(t, 0), "abcde")
        self.assertEqual(self.text_at(t, 1), "f")

    def test_scroll_and_scrollback(self):
        t = self.term(cols=10, rows=3)
        for i in range(5):
            t.feed(("ligne%d\r\n" % i).encode())
        self.assertEqual(self.text_at(t, 0), "ligne3")
        self.assertEqual(self.text_at(t, 1), "ligne4")
        self.assertEqual(self.text_at(t, 2), "")
        self.assertEqual(len(t.scrollback), 3)
        self.assertEqual(
            "".join(c[0] for c in t.scrollback[0]).rstrip(), "ligne0")
        lines = t.visible_lines(1)
        # L'interface affiche les dernières lignes de la pile ; en
        # remontant d'une ligne, la première ligne visible est ligne2.
        self.assertEqual(
            "".join(c[0] for c in lines[-3]).rstrip(), "ligne2")

    # -- effacements et éditions ----------------------------------------------

    def test_erase_display(self):
        t = self.term()
        t.feed(b"AAAAAAA\r\nBBBBBBB\r\nCCCCCCC")
        t.feed(b"\x1b[2;1H\x1b[J")
        self.assertEqual(self.text_at(t, 0), "AAAAAAA")
        self.assertEqual(self.text_at(t, 1), "")
        self.assertEqual(self.text_at(t, 2), "")

    def test_erase_line(self):
        t = self.term()
        t.feed(b"hello world")
        t.feed(b"\x1b[1;7H\x1b[K")     # efface de la colonne 7 à la fin
        self.assertEqual("".join(c[0] for c in t.grid[0]), "hello" + " " * 15)

    def test_ich_dch_ech(self):
        t = self.term(cols=10, rows=1)
        t.feed(b"ABCDEF")
        t.feed(b"\x1b[1;1H\x1b[2@")    # insère 2 blancs
        self.assertEqual(self.text_at(t, 0), "  ABCDEF")
        t.feed(b"\x1b[1;1H\x1b[2P")    # les supprime
        self.assertEqual(self.text_at(t, 0), "ABCDEF")
        t.feed(b"\x1b[1;1H\x1b[2X")    # efface 2 caractères sans décaler
        self.assertEqual(self.text_at(t, 0), "  CDEF")

    def test_il_dl(self):
        t = self.term(rows=4)
        t.feed(b"un\r\ndeux\r\ntrois")
        t.feed(b"\x1b[1;1H\x1b[1L")    # insère une ligne en haut
        self.assertEqual(self.text_at(t, 0), "")
        self.assertEqual(self.text_at(t, 1), "un")
        self.assertEqual(self.text_at(t, 2), "deux")
        self.assertEqual(self.text_at(t, 3), "trois")
        t.feed(b"\x1b[1;1H\x1b[1M")    # la supprime
        self.assertEqual(self.text_at(t, 0), "un")

    # -- régions de défilement --------------------------------------------------

    def test_scroll_region(self):
        t = self.term(rows=5)
        t.feed(b"\x1b[2;4r")           # région lignes 2 à 4
        self.assertEqual((t.y, t.x), (0, 0))
        t.feed(b"\x1b[2;1H\n\n\n")     # défilement confiné à la région
        self.assertEqual(self.text_at(t, 1), "")
        self.assertEqual(self.text_at(t, 0), "")

    def test_alternate_screen(self):
        t = self.term()
        t.feed(b"principal")
        t.feed(b"\x1b[?1049h")
        self.assertIsNotNone(t.alt)
        t.feed(b"\x1b[2;1Halternatif")
        self.assertEqual(
            "".join(c[0] for c in t.alt[1]).rstrip(), "alternatif")
        t.feed(b"\x1b[?1049l")
        self.assertIsNone(t.alt)
        self.assertEqual(self.text_at(t, 0), "principal")

    # -- couleurs et attributs ----------------------------------------------------

    def test_sgr_colors(self):
        t = self.term()
        t.feed(b"\x1b[31mR\x1b[0m")
        cell = t.grid[0][0]
        self.assertEqual(cell[1], 1)
        t.feed(b"\x1b[38;5;196mC\x1b[0m")
        self.assertEqual(t.grid[0][1][1], 196)
        t.feed(b"\x1b[38;2;10;20;30mT\x1b[0m")
        self.assertEqual(t.grid[0][2][1], (10, 20, 30))

    def test_sgr_attrs(self):
        t = self.term()
        t.feed(b"\x1b[1;4;7mA\x1b[0mB")
        self.assertEqual(t.grid[0][0][3], BOLD | UNDERLINE | REVERSE)
        self.assertEqual(t.grid[0][1][3], 0)

    def test_sgr_256_semicolon_chain(self):
        t = self.term()
        t.feed(b"\x1b[1;38;5;46;48;5;17mX")
        cell = t.grid[0][0]
        self.assertEqual(cell[3], BOLD)
        self.assertEqual(cell[1], 46)
        self.assertEqual(cell[2], 17)

    def test_truecolor_mapping(self):
        self.assertEqual(truecolor_to_256((255, 255, 255)), 231)
        self.assertEqual(truecolor_to_256((0, 0, 0)), 16)
        self.assertEqual(truecolor_to_256((255, 0, 0)), 196)

    # -- caractères spéciaux ------------------------------------------------------

    def test_wide_char(self):
        t = self.term(cols=10, rows=2)
        t.feed("世界".encode())     # deux caractères larges
        self.assertEqual(t.grid[0][0][0], "世")
        self.assertTrue(t.grid[0][1][4])   # cellule de continuation
        self.assertEqual(t.grid[0][2][0], "界")
        self.assertEqual((t.x, t.y), (4, 0))

    def test_dec_graphics(self):
        t = self.term()
        t.feed(b"\x1b(0qx")            # q → ─, x → │
        self.assertEqual(t.grid[0][0][0], "\u2500")
        self.assertEqual(t.grid[0][1][0], "\u2502")

    def test_tab(self):
        t = self.term()
        t.feed(b"a\tb")
        self.assertEqual(t.grid[0][0][0], "a")
        self.assertEqual(t.grid[0][8][0], "b")

    # -- modes ---------------------------------------------------------------------

    def test_cursor_visibility(self):
        t = self.term()
        t.feed(b"\x1b[?25l")
        self.assertFalse(t.cursor_visible)
        t.feed(b"\x1b[?25h")
        self.assertTrue(t.cursor_visible)

    def test_mouse_and_paste_modes(self):
        t = self.term()
        t.feed(b"\x1b[?1000;1006h\x1b[?2004h")
        self.assertEqual(t.mouse_modes, {1000, 1006})
        self.assertTrue(t.bracketed_paste)
        self.assertEqual(t.paste("x"), b"\x1b[200~x\x1b[201~")
        t.feed(b"\x1b[?1000l\x1b[?2004l")
        self.assertEqual(t.mouse_modes, {1006})   # 1006 reste actif
        self.assertFalse(t.bracketed_paste)
        self.assertEqual(t.paste("x"), b"x")

    def test_app_cursor_keys(self):
        t = self.term()
        t.feed(b"\x1b[?1h")
        self.assertEqual(t.cursor_key("\x1b[A", "\x1bOA"), b"\x1bOA")
        t.feed(b"\x1b[?1l")
        self.assertEqual(t.cursor_key("\x1b[A", "\x1bOA"), b"\x1b[A")

    # -- réponses aux requêtes -------------------------------------------------------

    def test_dsr_and_da(self):
        replies = []
        t = self.term(reply=replies.append)
        t.feed(b"\x1b[3;7H")
        t.feed(b"\x1b[6n")
        self.assertEqual(replies[-1], b"\x1b[3;7R")
        t.feed(b"\x1b[5n")
        self.assertEqual(replies[-1], b"\x1b[0n")
        t.feed(b"\x1b[c")
        self.assertEqual(replies[-1], b"\x1b[?1;2c")
        t.feed(b"\x1b[>c")
        self.assertEqual(replies[-1], b"\x1b[>0;95;0c")

    def test_osc_title_and_color_query(self):
        titles = []
        replies = []
        t = self.term(reply=replies.append, title_cb=titles.append)
        t.feed(b"\x1b]2;mon titre\x07")
        self.assertEqual(t.title, "mon titre")
        self.assertEqual(titles, ["mon titre"])
        t.feed(b"\x1b]11;?\x1b\\")
        self.assertEqual(replies[-1], b"\x1b]11;rgb:0000/0000/0000\x1b\\")

    # -- utf-8 incrémental -------------------------------------------------------------

    def test_incremental_utf8(self):
        t = self.term()
        data = "é".encode()          # 2 octets
        t.feed(data[:1])
        t.feed(data[1:])
        self.assertEqual(t.grid[0][0][0], "é")

    def test_resize(self):
        t = self.term(cols=20, rows=4)
        t.feed(b"abc")
        t.resize(10, 3)
        self.assertEqual((t.cols, t.rows), (10, 3))
        self.assertEqual(self.text_at(t, 0), "abc")
        t.feed(b"\x1b[3;10H")
        self.assertEqual((t.x, t.y), (9, 2))

    def test_resize_wider_and_taller_then_erase(self):
        """Écran plus large ET plus haut : lignes ajoutées à la bonne
        largeur, l'effacement plein écran du redraw (CSI 2J) ne doit pas
        lever d'IndexError."""
        t = self.term(cols=20, rows=4)
        t.feed(b"abc")
        t.resize(30, 8)
        for row in t.grid:
            self.assertEqual(len(row), 30)
        t.feed(b"\x1b[2J")          # ne doit pas lever
        self.assertEqual(self.text_at(t, 0), "")

    def test_cell_beyond_short_scrollback_row(self):
        """Historique à l'ancienne largeur : cellule au-delà = vide."""
        t = self.term(cols=10, rows=3)
        for _ in range(6):          # fait défiler, remplit l'historique
            t.feed(b"line\r\n")
        self.assertTrue(t.scrollback)
        t.resize(20, 3)
        # x=15 : au-delà des anciennes lignes d'historique (10 cols).
        self.assertEqual(t.cell(15, 0), (" ", None, None, 0, False))


if __name__ == "__main__":
    unittest.main()
