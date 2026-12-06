"""Réécriture de l'écran par _draw() : ce que change un défilement.

Un défilement du journal ne doit réécrire aucune cellule des panneaux
de gauche (espaces, agents, planification) : la molette ne touche que
la zone du journal, sinon la barre de gauche semble scintiller dans le
terminal hôte.
"""

import curses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

# Pas d'écran curses réel sous le harnais : les couples de couleurs
# sont neutralisés ; les attributs (gras, Dim…) restent comparables.
curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.session import launch_log_dir  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class EcranFactice:
    """stdscr qui enregistre chaque addstr pour comparer les trames."""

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


def _cellules(calls):
    """Toutes les cellules (y, x) -> (caractère, attribut) d'une trame."""
    out = {}
    for y, x, text, attr in calls:
        for i, ch in enumerate(text):
            out[(y, x + i)] = (ch, attr)
    return out


class TestDefilementJournal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        for name in ("a1", "a2", "a3"):
            self.store.add_agent("ws1", name, "true")
        ws = self.store.get("ws1")
        d = launch_log_dir(ws["id"], ws["agents"][0]["id"])
        os.makedirs(d, exist_ok=True)
        # Journal assez long pour défiler sur plusieurs pages.
        with open(os.path.join(d, "20260101-010000-1.log"), "w") as f:
            f.write("\n".join("ligne %04d" % n for n in range(1, 501)))
        with open(os.path.join(d, "20260101-010000-1.log.exit"), "w") as f:
            f.write("0\n")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"  # vue historique, a1 arrêté
        self.scr = EcranFactice()
        self.app.stdscr = self.scr

    def _trace(self):
        self.scr.calls = []
        self.app._draw()
        return _cellules(self.scr.calls)

    def test_le_defilement_n_epargne_pas_les_panneaux(self):
        """Aucune cellule des colonnes de gauche ne change au défilement."""
        avant = self._trace()
        self.app._click_history(50, 20, curses.BUTTON4_PRESSED)
        self.assertEqual(self.app.journal_scroll, 3)
        apres = self._trace()
        gauche = {k for k in set(avant) | set(apres)
                  if k[1] < 24 and avant.get(k) != apres.get(k)}
        self.assertEqual(gauche, set())
        # Le journal, lui, a bien défilé.
        tout = {k for k in set(avant) | set(apres)
                if avant.get(k) != apres.get(k)}
        self.assertTrue(tout)
        lignes = sorted(set(y for y, _ in tout))
        self.assertTrue(all(y >= 13 for y in lignes), lignes)

    def test_deux_molettes_sans_contenu_n_eprivent_rien(self):
        """Défiler au-delà des bornes ne réécrit rien du tout."""
        self.app._click_history(50, 20, curses.BUTTON5_PRESSED)
        self.assertEqual(self.app.journal_scroll, 0)
        avant = self._trace()
        self.app._click_history(50, 20, curses.BUTTON5_PRESSED)
        apres = self._trace()
        self.assertEqual(
            {k for k in set(avant) | set(apres)
             if avant.get(k) != apres.get(k)}, set())


if __name__ == "__main__":
    unittest.main()
