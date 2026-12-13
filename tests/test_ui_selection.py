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
from pdterm.ui import SCROLL_STEP, App  # noqa: E402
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
    """Émulateur factice : contenu fixe, souris désactivée.

    visible_lines tient compte du décalage : chaque ligne d'offset est
    une ligne d'historique rendue comme les autres, ce qui suffit à
    tester le défilement du glisser.
    """

    def __init__(self, lignes):
        self._lignes = lignes
        self.alt = None
        self.cols = 96
        self.scrollback = []
        self.x = 0
        self.y = 0
        self.cursor_visible = False

    def mouse_enabled(self):
        return False

    def visible_lines(self, offset=0):
        avant = [ligne("~" * 10) for _ in
                 range(min(offset, len(self.scrollback)))]
        return avant + self._lignes


class SessionFactice:
    """Session en cours, sans PTY : ne sert qu'à la sélection."""

    def __init__(self, emu):
        self._emu = emu

    def is_running(self):
        return True

    def is_busy(self):
        return False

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

    # Le terminal commence à la colonne 24 (panneaux à gauche) et à la
    # ligne 1 (titre en 0) ; les trois lignes factices donnent
    # y_depuis_bas 2, 1, 0.

    def test_la_pression_ancre_la_selection(self):
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.assertEqual(self.app.selection, ((0, 2), (0, 2)))

    def test_le_premier_mouvement_ancre_la_selection(self):
        # Pression absorbée par ncurses : seul le mouvement arrive.
        self.souris(24, 1, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.selection, ((0, 2), (0, 2)))

    def test_le_mouvement_etend_la_selection(self):
        self.souris(24, 1, curses.REPORT_MOUSE_POSITION)
        self.souris(28, 2, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.selection, ((0, 2), (4, 1)))

    def test_le_relachement_copie_l_intervalle(self):
        self.souris(24, 1, curses.REPORT_MOUSE_POSITION)
        self.souris(28, 1, curses.REPORT_MOUSE_POSITION)
        self.souris(28, 1, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.clipboard, "ABCDE")
        self.copie_systeme.assert_called_once_with("ABCDE")

    def test_la_pression_puis_le_relachement_copient(self):
        # Chemin historique : pression reçue, aucun mouvement (terminaux
        # sans suivi de mouvement), relâchement ailleurs.
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(28, 1, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.clipboard, "ABCDE")
        self.copie_systeme.assert_called_once_with("ABCDE")

    def test_double_clic_selectionne_le_mot(self):
        emu = self.app.sessions[("ws1", "a1")]._emu
        emu._lignes[0] = ligne("cd /tmp/a.log;")
        self.souris(29, 1, curses.BUTTON1_DOUBLE_CLICKED)
        self.assertEqual(self.app.clipboard, "/tmp/a.log")

    def test_deux_clics_puis_relachement_gardent_le_mot(self):
        for bstate in (curses.BUTTON1_PRESSED, curses.BUTTON1_RELEASED,
                       curses.BUTTON1_PRESSED, curses.REPORT_MOUSE_POSITION,
                       curses.BUTTON1_RELEASED):
            self.souris(26, 1, bstate)
        self.assertEqual(self.app.selection, ((0, 2), (4, 2)))
        self.assertEqual(self.app.clipboard, "ABCDE")

    def test_le_clic_rapide_efface_la_selection(self):
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(26, 1, curses.BUTTON1_CLICKED)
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

    def test_la_copie_en_flux_decale_les_colonnes(self):
        # Première ligne de sa colonne à la fin, dernière du début à sa
        # colonne, intermédiaires entières.
        self.souris(26, 1, curses.BUTTON1_PRESSED)   # ligne 0, col 2
        self.souris(28, 3, curses.BUTTON1_RELEASED)  # ligne 2, col 4
        self.assertEqual(self.app.clipboard, "CDE\nFGHIJ\nKLMNO")

    def test_le_glisser_vers_le_haut_donne_la_meme_copie(self):
        self.souris(28, 3, curses.BUTTON1_PRESSED)   # ligne 2, col 4
        self.souris(26, 1, curses.BUTTON1_RELEASED)  # ligne 0, col 2
        self.assertEqual(self.app.clipboard, "CDE\nFGHIJ\nKLMNO")

    def test_les_espaces_de_fin_sont_retires(self):
        emu = EmuFactice([ligne("ABCDE" + " " * 15), ligne("FGHIJ"),
                          ligne("KLMNO")])
        self.app.sessions[("ws1", "a1")] = SessionFactice(emu)
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(44, 1, curses.BUTTON1_RELEASED)  # après le texte
        self.assertEqual(self.app.clipboard, "ABCDE")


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


class TestDefilementDuGlisser(unittest.TestCase):
    """Un glisser sorti par le bas fait défiler et étend la sélection."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app.stdscr = EcranFactice()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.emu = EmuFactice([ligne("ABCDE"), ligne("FGHIJ"),
                               ligne("KLMNO")])
        self.emu.scrollback = [ligne("~" * 10)] * 50
        self.app.sessions[("ws1", "a1")] = SessionFactice(self.emu)
        self.app._view_total = 3
        self.app._view_start = 0
        self.app._copy_system_clipboard = mock.Mock()

    def souris(self, mx, my, bstate):
        original = curses.getmouse
        curses.getmouse = lambda: (0, mx, my, 0, bstate)
        try:
            self.app._handle_mouse()
        finally:
            curses.getmouse = original

    def _amorce_le_glisser(self):
        # Terminal à partir de la ligne 1 (titre en 0) : le bas de la
        # zone est à la ligne 38 (écran de 40 lignes, barre d'état en
        # 39).
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(25, 38, curses.REPORT_MOUSE_POSITION)

    def test_le_pointeur_sous_le_bord_provoque_le_defilement(self):
        self._amorce_le_glisser()
        self.souris(25, 39, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app._drag_dir, 1)

    def test_le_pointeur_revenu_dedans_arrete_le_defilement(self):
        self._amorce_le_glisser()
        self.souris(25, 39, curses.REPORT_MOUSE_POSITION)
        self.souris(25, 5, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app._drag_dir, 0)

    def test_le_relachement_arrete_le_defilement(self):
        self._amorce_le_glisser()
        self.souris(25, 39, curses.REPORT_MOUSE_POSITION)
        self.souris(25, 39, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app._drag_dir, 0)

    def test_autoscroll_avance_et_etend_la_selection(self):
        self._amorce_le_glisser()
        self.souris(25, 39, curses.REPORT_MOUSE_POSITION)
        self.app._autoscroll()
        self.assertEqual(self.app.scroll_offset, SCROLL_STEP)
        # La sélection va de la ligne d'ancrage à la dernière ligne
        # visible (y_depuis_bas 0 avec le contenu factice).
        self.assertEqual(self.app.selection, ((0, 2), (1, 0)))

    def test_autoscroll_s_arrete_a_la_limite_de_l_historique(self):
        self._amorce_le_glisser()
        self.souris(25, 39, curses.REPORT_MOUSE_POSITION)
        for _ in range(20):
            self.app._autoscroll()
        self.assertEqual(self.app.scroll_offset, len(self.emu.scrollback))


    def test_le_relachement_sous_le_terminal_copie(self):
        self._amorce_le_glisser()
        self.souris(25, 39, curses.REPORT_MOUSE_POSITION)
        self.app._autoscroll()
        self.souris(25, 39, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app._drag_dir, 0)
        self.assertTrue(self.app.clipboard)
        self.app._copy_system_clipboard.assert_called_once_with(
            self.app.clipboard)

    def test_une_selection_sur_plusieurs_lignes_copie_tout(self):
        # Chemin historique : pression, aucun mouvement (terminaux sans
        # suivi de mouvement), relâchement deux lignes plus bas.
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(28, 3, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.clipboard, "ABCDE\nFGHIJ\nKLMNO")

    def test_une_nouvelle_pression_efface_l_ancienne_selection(self):
        self._amorce_le_glisser()
        self.souris(25, 39, curses.REPORT_MOUSE_POSITION)
        self.souris(5, 5, curses.BUTTON1_PRESSED)   # panneau des espaces
        self.assertIsNone(self.app.selection)
        self.souris(5, 5, curses.BUTTON1_RELEASED)
        self.app._copy_system_clipboard.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class TestTitreTerminal(unittest.TestCase):
    """Ligne de titre TERMINAL : bouton [Copier] au-dessus du contenu.

    Le clic sur le bouton copie la sélection comme [c] dans les autres
    vues, avec la popup explicite ; sans sélection, il ne fait rien. Un
    clic ailleurs sur la ligne de titre n'est pas transmis au PTY.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app.stdscr = EcranFactice()
        self.app.colors_n = 256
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

    def titre_dessine(self):
        return [(x, t, a) for y, x, t, a in self.app.stdscr.calls
                if y == 0]

    def test_le_titre_et_le_bouton_sont_dessines(self):
        self.app._draw()
        titre = self.titre_dessine()
        self.assertTrue(any(t == " TERMINAL " for x, t, a in titre))
        bouton = [t for x, t, a in titre if t == "[Copier]"]
        self.assertEqual(len(bouton), 1)
        self.assertEqual(len(self.app._term_button), 2)

    def test_le_bouton_est_grise_sans_selection(self):
        self.app._draw()
        titre = self.titre_dessine()
        bouton = [(x, a) for x, t, a in titre if t == "[Copier]"]
        self.assertEqual(bouton[0][1], curses.A_DIM)

    def test_le_bouton_est_actif_avec_une_selection(self):
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(28, 1, curses.BUTTON1_RELEASED)
        self.app.stdscr.calls.clear()
        self.app._draw()
        titre = self.titre_dessine()
        bouton = [(x, a) for x, t, a in titre if t == "[Copier]"]
        self.assertEqual(bouton[0][1], 0)

    def test_le_clic_sur_le_bouton_copie_avec_popup(self):
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(28, 1, curses.BUTTON1_RELEASED)
        # Le relâchement a déjà copié ; le bouton recopie, comme [c].
        self.copie_systeme.reset_mock()
        self.app._draw()
        bx = self.app._term_button[0]
        self.souris(bx + 1, 0, curses.BUTTON1_CLICKED)
        self.assertEqual(self.app.clipboard, "ABCDE")
        self.copie_systeme.assert_called_once_with("ABCDE")
        self.assertIsNotNone(self.app.info_popup)
        self.assertIn("sélection copiée (5 caractères)",
                      self.app.info_popup[1])
        # Le clic sur le bouton ne doit pas effacer la sélection.
        self.assertIsNotNone(self.app.selection)

    def test_le_clic_lent_sur_le_bouton_copie(self):
        # Clic un peu lent pour ncurses : pression puis relâchement
        # séparés, sans BUTTON1_CLICKED.
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(28, 1, curses.BUTTON1_RELEASED)
        self.copie_systeme.reset_mock()
        self.app._draw()
        bx = self.app._term_button[0]
        self.souris(bx + 1, 0, curses.BUTTON1_PRESSED)
        self.souris(bx + 1, 0, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.clipboard, "ABCDE")
        self.copie_systeme.assert_called_once()
        self.assertIsNotNone(self.app.selection)

    def test_le_clic_sur_le_bouton_sans_selection_ne_copie_pas(self):
        self.app._draw()
        bx = self.app._term_button[0]
        self.souris(bx + 1, 0, curses.BUTTON1_CLICKED)
        self.assertEqual(self.app.clipboard, "")
        self.copie_systeme.assert_not_called()
        self.assertIsNone(self.app.info_popup)

    def test_un_clic_ailleurs_sur_le_titre_ne_fait_rien(self):
        self.souris(24, 1, curses.BUTTON1_PRESSED)
        self.souris(28, 1, curses.BUTTON1_RELEASED)
        avant = self.app.clipboard
        self.souris(30, 0, curses.BUTTON1_CLICKED)
        self.assertEqual(self.app.clipboard, avant)
        self.copie_systeme.assert_called_once()


class TestInSelection(unittest.TestCase):
    """Surbrillance multi-lignes : côtés cohérents avec le glisser.

    Sélection triée ((10, 4), (0, 5)) : ligne du bas (yfb 4) jusqu'à la
    colonne 10, ligne du haut (yfb 5) à partir de la colonne 0 — un
    glisser du haut à gauche vers le bas à droite.
    """

    SEL = ((10, 4), (0, 5))

    def test_la_ligne_du_haut_de_sa_colonne_a_la_fin(self):
        self.assertTrue(App._in_selection(self.SEL, 0, 5))
        self.assertTrue(App._in_selection(self.SEL, 79, 5))

    def test_la_ligne_du_bas_du_debut_a_sa_colonne(self):
        self.assertTrue(App._in_selection(self.SEL, 0, 4))
        self.assertTrue(App._in_selection(self.SEL, 10, 4))
        self.assertFalse(App._in_selection(self.SEL, 11, 4))
        self.assertFalse(App._in_selection(self.SEL, 79, 4))

    def test_les_lignes_hors_selection_sont_ignorees(self):
        self.assertFalse(App._in_selection(self.SEL, 0, 3))
        self.assertFalse(App._in_selection(self.SEL, 0, 6))


if __name__ == "__main__":
    unittest.main()
