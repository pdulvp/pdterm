"""Tests de la table des séquences d'échappement de l'interface."""

import curses
import unittest

from pdterm.ui import ESCAPE_KEYS


class TestEscapeKeys(unittest.TestCase):
    def test_forme_normale_et_application(self):
        """Chaque flèche existe en mode normal (\E[A) et application (\EOA)."""
        couples = [
            ("A", curses.KEY_UP),
            ("B", curses.KEY_DOWN),
            ("C", curses.KEY_RIGHT),
            ("D", curses.KEY_LEFT),
        ]
        for lettre, code in couples:
            self.assertEqual(ESCAPE_KEYS["\x1b[" + lettre], code)
            self.assertEqual(ESCAPE_KEYS["\x1bO" + lettre], code)

    def test_maj_tab_et_touches_diverses(self):
        self.assertEqual(ESCAPE_KEYS["\x1b[Z"], curses.KEY_BTAB)
        self.assertEqual(ESCAPE_KEYS["\x1b[H"], curses.KEY_HOME)
        self.assertEqual(ESCAPE_KEYS["\x1b[F"], curses.KEY_END)
        self.assertEqual(ESCAPE_KEYS["\x1b[3~"], curses.KEY_DC)
        self.assertEqual(ESCAPE_KEYS["\x1b[5~"], curses.KEY_PPAGE)
        self.assertEqual(ESCAPE_KEYS["\x1b[6~"], curses.KEY_NPAGE)

    def test_sequence_inconnue_absente(self):
        """Une séquence inconnue ne doit pas être traduite (transmise au PTY)."""
        self.assertNotIn("\x1b[99~", ESCAPE_KEYS)
        self.assertNotIn("\x1bX", ESCAPE_KEYS)


if __name__ == "__main__":
    unittest.main()
