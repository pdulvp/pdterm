"""Compatibilité de l'émulateur avec les TUI modernes (opencode, vim…).

Requêtes de capacités (DECRQM, XTVERSION, DECXCPR), couleurs étendues,
REP, sortie synchronisée (2026) et suivi du focus (1004).
"""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm import vt  # noqa: E402


def term(cols=20, rows=5):
    out = []
    t = vt.Terminal(cols, rows, reply=out.append)
    return t, out


def feed(t, text):
    t.feed(text.encode())


class TestRequetes(unittest.TestCase):
    def test_decrqm(self):
        t, out = term()
        feed(t, "\x1b[?25$p\x1b[?2004$p\x1b[?2026$p\x1b[?2027$p"
                "\x1b[?1016$p\x1b[?1004$p")
        self.assertEqual(out, [b"\x1b[?25;1$y", b"\x1b[?2004;2$y",
                               b"\x1b[?2026;2$y", b"\x1b[?2027;0$y",
                               b"\x1b[?1016;0$y", b"\x1b[?1004;2$y"])

    def test_decrqm_suit_les_modes(self):
        t, out = term()
        feed(t, "\x1b[?2004h\x1b[?1004h\x1b[?1006h\x1b[?25l")
        feed(t, "\x1b[?2004$p\x1b[?1004$p\x1b[?1006$p\x1b[?25$p")
        self.assertEqual(out, [b"\x1b[?2004;1$y", b"\x1b[?1004;1$y",
                               b"\x1b[?1006;1$y", b"\x1b[?25;2$y"])

    def test_decrqm_ansi_inconnu(self):
        t, out = term()
        feed(t, "\x1b[4$p")
        self.assertEqual(out, [b"\x1b[4;0$y"])

    def test_xtversion(self):
        t, out = term()
        feed(t, "\x1b[>0q")
        self.assertEqual(out, [b"\x1bP>|pdterm\x1b\\"])

    def test_clavier_kitty_non_declare(self):
        t, out = term()
        feed(t, "\x1b[?u")
        self.assertEqual(out, [])

    def test_dsr(self):
        t, out = term()
        feed(t, "\x1b[3;4H\x1b[6n\x1b[?6n\x1b[5n\x1b[?15n")
        self.assertEqual(out, [b"\x1b[3;4R", b"\x1b[?3;4R", b"\x1b[0n",
                               b"\x1b[?13n"])

    def test_dsr_origine(self):
        t, out = term()
        feed(t, "\x1b[2;4r\x1b[?6h\x1b[2;3H\x1b[6n")
        self.assertEqual(out, [b"\x1b[2;3R"])

    def test_da(self):
        t, out = term()
        feed(t, "\x1b[c\x1b[>c")
        self.assertEqual(out, [b"\x1b[?1;2c", b"\x1b[>0;95;0c"])


class TestSgrEtREP(unittest.TestCase):
    def test_couleur_de_soulignement_consommee(self):
        t, out = term()
        feed(t, "\x1b[58;2;1;2;3mx\x1b[58:2::10:20:30my\x1b[58;5;9mz")
        for i in range(3):
            ch, fg, bg, attrs, _ = t.grid[0][i]
            self.assertEqual((fg, bg, attrs), (None, None, 0))
        feed(t, "\x1b[4:3;58;2;1;2;3;1mw")
        self.assertEqual(t.grid[0][3][3], vt.UNDERLINE | vt.BOLD)

    def test_couleur_avec_espace_colorimetrique(self):
        t, out = term()
        feed(t, "\x1b[38:2:0:255:128:64mx\x1b[48:2::1:2:3my\x1b[38:2:9:8:7mz")
        self.assertEqual(t.grid[0][0][1], (255, 128, 64))
        self.assertEqual(t.grid[0][1][2], (1, 2, 3))
        self.assertEqual(t.grid[0][2][1], (9, 8, 7))

    def test_styles_de_soulignement(self):
        t, out = term()
        feed(t, "\x1b[4:3mx\x1b[4:0my\x1b[4mz\x1b[24mw")
        self.assertTrue(t.grid[0][0][3] & vt.UNDERLINE)
        self.assertFalse(t.grid[0][1][3] & vt.UNDERLINE)
        self.assertTrue(t.grid[0][2][3] & vt.UNDERLINE)
        self.assertFalse(t.grid[0][3][3] & vt.UNDERLINE)

    def test_rep(self):
        t, out = term()
        feed(t, "a\x1b[3b\x1b[2;1H\x1b[5b")
        self.assertEqual("".join(c[0] for c in t.grid[0][:5]), "aaaa ")
        self.assertEqual("".join(c[0] for c in t.grid[1][:6]), "aaaaa ")
        feed(t, "\x1b[2J\x1b[H中\x1b[1b")
        self.assertEqual(t.grid[0][2][0], "中")


class TestSynchronise(unittest.TestCase):
    def lignes(self, t):
        return ["".join(c[0] for c in row).rstrip()
                for row in t.visible_lines()]

    def test_ecran_fige_pendant_le_bloc(self):
        t, out = term()
        feed(t, "avant")
        feed(t, "\x1b[?2026h\x1b[2J\x1b[Hmilieu")
        self.assertTrue(t.syncing)
        self.assertEqual(self.lignes(t)[0], "avant")
        feed(t, "\x1b[?2026l")
        self.assertFalse(t.syncing)
        self.assertEqual(self.lignes(t)[0], "milieu")

    def test_expiration(self):
        t, out = term()
        feed(t, "avant\x1b[?2026h\x1b[2J\x1b[Hmilieu")
        original = vt.time.monotonic
        vt.time.monotonic = lambda: original() + vt.SYNC_TIMEOUT + 1
        try:
            self.assertFalse(t.syncing)
            self.assertEqual(self.lignes(t)[0], "milieu")
        finally:
            vt.time.monotonic = original

    def test_historique_fige(self):
        t, out = term(10, 3)
        feed(t, "l1\r\nl2\r\nl3")
        feed(t, "\x1b[?2026h\r\nl4\r\nl5")
        vu = self.lignes(t)
        self.assertEqual(vu[-3:], ["l1", "l2", "l3"][-3:])
        feed(t, "\x1b[?2026l")
        self.assertEqual(self.lignes(t)[-3:], ["l3", "l4", "l5"])


if __name__ == "__main__":
    unittest.main()
