"""Sélection à la souris dans le terminal d'un agent.

Le glisser doit s'étendre même quand ncurses absorbe la pression
(mouvement arrivé dans les 200 ms de mouseinterval) : le premier
mouvement ancre alors la sélection. Le relâchement copie l'intervalle
dans le presse-papiers interne et le pousse vers le presse-papiers
système ; un clic rapide efface la sélection ; le survol des panneaux
et de la vue historique ne change rien.
"""

import curses
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

# Pas d'écran curses réel sous le harnais : couples neutralisés.
curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402
from pdterm.vt import BLANK_CELL  # noqa: E402


class EcranFactice:
    """stdscr minimal : getmaxyx suffit à _layout."""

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


class EmuFactice:
    """Émulateur factice : contenu fixe, souris désactivée."""

    def __init__(self, lignes):
        self._lignes = lignes
        self.alt = None
        self.cols = 96

    def mouse_enabled(self):
        return False

    def visible_lines(self, offset=0):
        return self._lignes


class SessionFactice:
    """Session en cours, sans PTY : ne sert qu'à la sélection."""

    def __init__(self, emu):
        self._emu = emu

    def is_running(self):
        return True

    def view(self):
        return nullcontext(self._emu)


def ligne(texte):
    return [(ch, None, None, 0, False) for ch in texte]


class TestSelectionSouris(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app.stdscr = EcranFactice()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        emu = EmuFactice([ligne("ABCDE"), ligne("FGHIJ"), ligne("KLMNO")])
        self.app.sessions[("ws1", "a1")] = SessionFactice(emu)
        self.app._view_total = 3
        self.app._view_start = 0
        self.copie_systeme = mock.Mock()
        self.app._copy_system_clipboard = self.copie_systeme

    def souris(self, mx, my, bstate):
        original = curses.getmouse
        curses.getmouse = lambda: (0, mx, my, 0, bstate)
        try:
            self.app._handle_mouse()
        finally:
            curses.getmouse = original

    # Le terminal commence à la colonne 24 (panneaux à gauche) ; les
    # trois lignes factices donnent y_depuis_bas 2, 1, 0.

    def test_la_pression_ancre_la_selection(self):
        self.souris(24, 0, curses.BUTTON1_PRESSED)
        self.assertEqual(self.app.selection, ((0, 2), (0, 2)))

    def test_le_premier_mouvement_ancre_la_selection(self):
        # Pression absorbée par ncurses : seul le mouvement arrive.
        self.souris(24, 0, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.selection, ((0, 2), (0, 2)))

    def test_le_mouvement_etend_la_selection(self):
        self.souris(24, 0, curses.REPORT_MOUSE_POSITION)
        self.souris(28, 1, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.selection, ((0, 2), (4, 1)))

    def test_le_relachement_copie_l_intervalle(self):
        self.souris(24, 0, curses.REPORT_MOUSE_POSITION)
        self.souris(28, 0, curses.REPORT_MOUSE_POSITION)
        self.souris(28, 0, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.clipboard, "ABCDE")
        self.copie_systeme.assert_called_once_with("ABCDE")

    def test_la_pression_puis_le_relachement_copient(self):
        # Chemin historique : pression reçue, aucun mouvement (terminaux
        # sans suivi de mouvement), relâchement ailleurs.
        self.souris(24, 0, curses.BUTTON1_PRESSED)
        self.souris(28, 0, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.clipboard, "ABCDE")
        self.copie_systeme.assert_called_once_with("ABCDE")

    def test_le_clic_rapide_efface_la_selection(self):
        self.souris(24, 0, curses.BUTTON1_PRESSED)
        self.souris(26, 0, curses.BUTTON1_CLICKED)
        self.assertIsNone(self.app.selection)
        self.copie_systeme.assert_not_called()

    def test_le_survol_des_panneaux_ne_selectionne_pas(self):
        ay, ax, _, _ = self.app._layout()["ag"]
        self.souris(ax + 2, ay + 2, curses.REPORT_MOUSE_POSITION)
        self.assertIsNone(self.app.selection)
        self.copie_systeme.assert_not_called()

    def test_le_survol_de_la_vue_historique_ne_change_rien(self):
        self.app.sessions.clear()
        agent = self.store.get("ws1")["agents"][0]
        self.app.launch_sel = (agent["id"], "20260101-010000-1.log")
        self.souris(26, 0, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.launch_sel,
                         (agent["id"], "20260101-010000-1.log"))


if __name__ == "__main__":
    unittest.main()


class TestMessageDEtat(unittest.TestCase):
    """Message frais : il occupe la barre d'état tout entier."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.app = App(None, self.store)
        self.app.stdscr = EcranFactice()
        self.app.colors_n = 256
        self.app._select_ws("ws1")

    def _ligne_statut(self):
        self.app.stdscr.calls.clear()
        self.app._draw()
        return [(x, t) for y, x, t, a in self.app.stdscr.calls if y == 39]

    def test_le_message_frais_occupe_la_barre(self):
        self.app._say("sélection copiée (21 caractères) — "
                      "clic milieu pour coller")
        ligne = self._ligne_statut()
        self.assertEqual(ligne[0], (1, "sélection copiée (21 caractères) — "
                                    "clic milieu pour coller"))
        self.assertEqual(len(ligne), 1)

    def test_le_message_expire_rend_l_aide(self):
        self.app._say("sélection copiée (21 caractères)")
        self.app.message_until = 0.0
        ligne = self._ligne_statut()
        self.assertTrue(any("Tab" in t for x, t in ligne))
