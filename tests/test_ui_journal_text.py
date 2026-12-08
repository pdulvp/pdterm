"""Texte du journal : un caractère par colonne pour la sélection."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

from pdterm.ui import _columns, _strip_ansi  # noqa: E402


class TestTexteJournal(unittest.TestCase):

    def test_tabulations_developpees_par_ligne(self):
        self.assertEqual(_strip_ansi("a\tb\r\nabc\td"),
                         "a       b\nabc     d")

    def test_controles_et_jeux_de_caracteres_retires(self):
        self.assertEqual(_strip_ansi("\x1b(Bun\x07 deux\x08\x0f\x1b[0m"),
                         "un deux")

    def test_largeur_en_colonnes(self):
        self.assertEqual(_columns("ab"), 2)
        self.assertEqual(_columns("日本"), 4)
        self.assertEqual(_columns("é"), 1)


if __name__ == "__main__":
    unittest.main()
