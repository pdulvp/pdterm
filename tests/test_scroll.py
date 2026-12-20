"""Scroller : position de défilement bornée d'une liste."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.scroll import Scroller, content_width  # noqa: E402


class TestScrollerDepuisLeHaut(unittest.TestCase):
    def test_depart_en_haut(self):
        s = Scroller()
        self.assertEqual(s.pos, 0)
        self.assertEqual(s.top(40, 10), 0)

    def test_move_et_clamp(self):
        s = Scroller()
        s.move(3)
        s.move(3)
        self.assertEqual(s.pos, 6)
        # Un excès n'est ramené qu'au bornage, à la dernière page utile.
        s.move(100)
        self.assertEqual(s.clamp(40, 10), 30)
        s.move(-1000)
        self.assertEqual(s.pos, 0)

    def test_liste_courte(self):
        s = Scroller()
        s.move(5)
        self.assertEqual(s.clamp(4, 10), 0)
        self.assertEqual(s.top(4, 10), 0)

    def test_set_top_borne(self):
        s = Scroller()
        s.set_top(12, 40, 10)
        self.assertEqual(s.top(40, 10), 12)
        s.set_top(99, 40, 10)
        self.assertEqual(s.pos, 30)
        s.set_top(-4, 40, 10)
        self.assertEqual(s.pos, 0)

    def test_reveal_au_plus_court(self):
        s = Scroller()
        s.reveal(3, 10)                  # déjà visible : rien ne bouge
        self.assertEqual(s.pos, 0)
        s.reveal(15, 10)                 # sous la fenêtre : dernière ligne
        self.assertEqual(s.pos, 6)
        s.reveal(2, 10)                  # au-dessus : première ligne
        self.assertEqual(s.pos, 2)
        s.reveal(11, 10)                 # visible : rien ne bouge
        self.assertEqual(s.pos, 2)


class TestScrollerDepuisLeBas(unittest.TestCase):
    def test_depart_sur_les_dernieres_lignes(self):
        s = Scroller(from_bottom=True)
        self.assertEqual(s.pos, 0)
        self.assertEqual(s.top(40, 10), 30)

    def test_le_sens_est_inverse(self):
        s = Scroller(from_bottom=True)
        s.move(-3)                       # vers le début : lignes cachées
        self.assertEqual(s.pos, 3)       # sous la fenêtre
        self.assertEqual(s.top(40, 10), 27)
        s.move(+5)                       # vers la fin, jusqu'à la butée
        self.assertEqual(s.pos, 0)

    def test_set_top(self):
        s = Scroller(from_bottom=True)
        s.set_top(0, 40, 10)
        self.assertEqual(s.pos, 30)
        s.set_top(30, 40, 10)
        self.assertEqual(s.pos, 0)
        s.set_top(12, 40, 10)
        self.assertEqual(s.top(40, 10), 12)

    def test_reveal_refuse(self):
        with self.assertRaises(ValueError):
            Scroller(from_bottom=True).reveal(1, 10)

    def test_liste_courte(self):
        s = Scroller(from_bottom=True)
        s.move(-9)
        self.assertEqual(s.top(4, 10), 0)


class TestLargeurDuContenu(unittest.TestCase):
    def test_la_barre_prend_une_colonne_si_la_liste_deborde(self):
        self.assertEqual(content_width(20, 11, 10), 19)
        self.assertEqual(content_width(20, 10, 10), 20)
        self.assertEqual(content_width(20, 0, 10), 20)


if __name__ == "__main__":
    unittest.main()
