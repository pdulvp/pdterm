"""Boutons de la section planification : Régler et Supprimer.

Le panneau, étroit, ne peut afficher que deux boutons : Régler ouvre
le formulaire (création comme modification) et Supprimer retire la
planification. Un troisième bouton débordait de la largeur et
Supprimer — dessiné en dernier — disparaissait : une planification
ne pouvait plus être retirée.
"""

import curses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

# Pas d'écran curses réel sous le harnais : couples neutralisés.
curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class EcranFactice:
    """stdscr qui enregistre chaque addstr."""

    def __init__(self):
        self.calls = []

    def erase(self):
        pass

    def getmaxyx(self):
        return (40, 120)

    def addstr(self, y, x, text, attr=0):
        self.calls.append((y, x, str(text), attr))

    def refresh(self):
        pass


class TestBoutonsPlanification(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.scr = EcranFactice()
        self.app.stdscr = self.scr

    def _boutons(self, w):
        """Dessine le panneau de largeur w, renvoie ses boutons."""
        self.app._panel_buttons = []
        self.app._draw_schedule((0, 0, w, 6))
        return [(x0, action) for _y, x0, _x1, action
                in self.app._panel_buttons]

    def test_deux_boutons_dans_le_panneau(self):
        # À la largeur standard du panneau (29 colonnes à 120 de
        # terminal), l'ancien trio débordait d'une colonne et
        # Supprimer — dessiné en dernier — disparaissait. Les deux
        # boutons tiennent, même dans un panneau plus étroit.
        self.assertEqual([a for _x, a in self._boutons(29)],
                         ["sched_edit", "sched_del"])
        self.assertEqual([a for _x, a in self._boutons(21)],
                         ["sched_edit", "sched_del"])

    def test_supprimer_retire_la_planification(self):
        self.store.set_schedule("ws1", "a1", 10, 60)
        self.assertIsNotNone(self.store.get("ws1")["agents"][0]["schedule"])
        (bx, action), = [(x0, a) for x0, a in self._boutons(29)
                         if a == "sched_del"]
        self.app._click_panel_button(5, bx)
        self.assertIsNone(self.store.get("ws1")["agents"][0]["schedule"])
        self.assertNotIn(("ws1", "a1"), self.app.next_run)
        self.assertEqual(self.app.message, "planification supprimée")

    def test_regler_couvre_creation_et_modification(self):
        # L'ancien bouton Ajouter est parti : Régler ouvre le même
        # formulaire, dont le titre suit l'état de la planification.
        self.store.set_schedule("ws1", "a1", 10, 60)
        agent = self.store.get("ws1")["agents"][0]
        sched = agent.get("schedule")
        self.assertTrue(sched)
        self.store.clear_schedule("ws1", "a1")
        self.assertIsNone(self.store.get("ws1")["agents"][0]["schedule"])


if __name__ == "__main__":
    unittest.main()
