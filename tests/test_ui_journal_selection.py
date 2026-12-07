"""Sélection à la souris dans le journal de la vue historique.

Vue agent arrêté ou vue espace : le panneau du bas se sélectionne
comme le terminal — pression qui ancre, glisser qui étend,
relâchement qui copie (flux, espaces de fin retirés), clic rapide qui
efface. La sélection est repérée par l'indice de ligne dans le texte :
elle survit au défilement, et un glisser sorti du panneau le fait
défiler.
"""

import curses
import os
import sys
import tempfile
import unittest
from unittest import mock  # noqa: F401

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

# Pas d'écran curses réel sous le harnais : couples neutralisés.
curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.session import launch_log_dir  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import SCROLL_STEP, App  # noqa: E402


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


class TestSelectionJournal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        ws = self.store.get("ws1")
        d = launch_log_dir(ws["id"], ws["agents"][0]["id"])
        os.makedirs(d, exist_ok=True)
        # Deux lancements, assez longs pour défiler : le clic sur la
        # liste change le journal affiché.
        for nom in ("20260101-010000-1.log", "20260101-010001-2.log"):
            with open(os.path.join(d, nom), "w") as f:
                for n in range(1, 41):
                    f.write("LOG_%02d_AAAAAAAAAA_BBBBBBBBBB\n" % n)
            with open(os.path.join(d, nom + ".exit"), "w") as f:
                f.write("0\n")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"  # vue historique, a1 arrêté
        self.app.stdscr = EcranFactice()
        self.copie_systeme = mock.Mock()
        self.app._copy_system_clipboard = self.copie_systeme
        self.app._draw()

    def souris(self, mx, my, bstate):
        original = curses.getmouse
        curses.getmouse = lambda: (0, mx, my, 0, bstate)
        try:
            self.app._handle_mouse()
        finally:
            curses.getmouse = original

    def panneau(self):
        return self.app._journal_rect

    def point(self, col, ligne):
        """Coordonnées écran d'une position (colonne, ligne) du journal."""
        jy, jx, _, _ = self.panneau()
        return (jx + 1 + col, jy + 1 + ligne)

    # Les 40 lignes du journal sont visibles par tranches de 25 :
    # à défilement nul, la ligne d'indice 16 est à la rangée 1.

    def test_la_pression_ancre_la_selection(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        jy, jx, _, _ = self.panneau()
        self.assertEqual(self.app.jsel, ((2, 16), (2, 16)))

    def test_le_mouvement_etend_la_selection(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        mx, my = self.point(6, 2)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.jsel, ((2, 16), (6, 17)))

    def test_le_relachement_copie_en_flux(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        mx, my = self.point(6, 2)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.souris(mx, my, curses.BUTTON1_RELEASED)
        # Première ligne de sa colonne à la fin, dernière du début à
        # sa colonne.
        lignes = self.app._journal_lines
        self.assertEqual(self.app.clipboard,
                         lignes[16][2:] + "\n" + lignes[17][:7])
        self.copie_systeme.assert_called_once_with(self.app.clipboard)

    def test_le_glisser_vers_le_haut_donne_la_meme_copie(self):
        mx, my = self.point(6, 2)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.souris(mx, my, curses.BUTTON1_RELEASED)
        lignes = self.app._journal_lines
        self.assertEqual(self.app.clipboard,
                         lignes[16][2:] + "\n" + lignes[17][:7])

    def test_les_espaces_de_fin_sont_retires(self):
        jy, jx, jw, jh = self.panneau()
        self.app._journal_lines = ["ABCDE" + " " * 15, "FGHIJ", "KLMNO"]
        self.app.jsel = ((0, 0), (0, 0))
        self.souris(jx + 1 + 30, jy + 1, curses.BUTTON1_RELEASED)
        # Le relâchement copie ; la ligne sélectionnée ne porte que
        # « ABCDE », les espaces de fin partent.
        self.assertEqual(self.app.clipboard, "ABCDE")

    def test_le_clic_rapide_efface_la_selection(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        self.souris(mx, my, curses.BUTTON1_CLICKED)
        self.assertIsNone(self.app.jsel)
        self.copie_systeme.assert_not_called()

    def test_une_nouvelle_pression_efface_l_ancienne_selection(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        mx, my = self.point(4, 3)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        self.assertEqual(self.app.jsel, ((4, 18), (4, 18)))

    def test_le_premier_mouvement_ancre_la_selection(self):
        # Pression absorbée par ncurses : seul le mouvement arrive.
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app.jsel, ((2, 16), (2, 16)))

    def test_le_glisser_sans_pression_copie(self):
        # Pression absorbée : seuls le mouvement et le relâchement
        # arrivent ; le glisser doit quand même copier.
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        mx, my = self.point(6, 2)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.souris(mx, my, curses.BUTTON1_RELEASED)
        lignes = self.app._journal_lines
        self.assertEqual(self.app.clipboard,
                         lignes[16][2:] + "\n" + lignes[17][:7])
        self.copie_systeme.assert_called_once_with(self.app.clipboard)

    def test_c_recopie_la_selection_du_journal(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        mx, my = self.point(6, 2)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.souris(mx, my, curses.BUTTON1_RELEASED)
        attendu = self.app.clipboard
        self.copie_systeme.reset_mock()
        self.app.clipboard = ""
        self.app._handle_key("c")
        # Le presse-papiers interne et le presse-papiers système
        # recevront de nouveau le texte de la surbrillance.
        self.assertEqual(self.app.clipboard, attendu)
        self.copie_systeme.assert_called_once_with(attendu)

    def test_c_avec_selection_vide_copie_le_chemin(self):
        jy, jx, _, _ = self.panneau()
        self.app.jsel = ((0, 0), (0, 0))
        self.app._journal_lines = [""]
        self.app._handle_key("c")
        # Zone blanche : pas d'écrasement du presse-papiers, la copie
        # du chemin du journal prend le relais.
        self.assertTrue(self.app.clipboard.endswith(".log"))

    def test_c_sans_selection_copie_le_chemin(self):
        self.app._handle_key("c")
        self.assertTrue(self.app.clipboard.endswith(".log"))
        self.copie_systeme.assert_called_once_with(self.app.clipboard)

    def test_la_copie_affiche_le_popup(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        mx, my = self.point(6, 2)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.souris(mx, my, curses.BUTTON1_RELEASED)
        self.assertIsNotNone(self.app.info_popup)
        _, message = self.app.info_popup
        self.assertIn("sélection copiée", message)
        self.assertIn(str(len(self.app.clipboard)), message)

    def test_la_molette_pendant_le_glisser_defile_sans_casser(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        avant = self.app.jsel
        self.souris(mx, my, curses.BUTTON4_PRESSED)
        self.assertEqual(self.app.journal_scroll, SCROLL_STEP)
        self.assertEqual(self.app.jsel, avant)

    def test_le_glisser_au_dessus_défile_et_etend(self):
        mx, my = self.point(2, 5)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        jy, jx, _, _ = self.panneau()
        self.souris(jx + 5, jy - 1, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app._drag_dir, -1)
        self.app._autoscroll()
        self.assertEqual(self.app.journal_scroll, SCROLL_STEP)
        # L'extrémité suit la première ligne visible (les plus
        # anciennes entrent par le haut).
        self.assertEqual(self.app.jsel[1][1], 40 - 25 - SCROLL_STEP)

    def test_le_glisser_en_dessous_tient_a_la_limite(self):
        mx, my = self.point(2, 5)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        jy, jx, _, _ = self.panneau()
        self.souris(jx + 5, jy + self.panneau()[3], curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self.app._drag_dir, 1)
        self.app._autoscroll()
        # Défilement nul déjà en bas : l'extrémité est la dernière
        # ligne du texte.
        self.assertEqual(self.app.journal_scroll, 0)
        self.assertEqual(self.app.jsel[1][1], 39)

    def test_un_mouvement_seul_hors_glisser_ne_fait_rien(self):
        ly = self.app._history_panels(self.app._layout()["term"])[0]
        mx, my = ly[1] + 1, ly[0] + 1  # première ligne des lancements
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.assertIsNone(self.app.jsel)
        self.copie_systeme.assert_not_called()

    def test_le_clic_d_un_autre_lancement_efface_la_selection(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        self.assertIsNotNone(self.app.jsel)
        lst = self.app._history_panels(self.app._layout()["term"])[0]
        self.souris(lst[1] + 1, lst[0] + 2, curses.BUTTON1_PRESSED)
        self.souris(lst[1] + 1, lst[0] + 2, curses.BUTTON1_CLICKED)
        self.assertIsNone(self.app.jsel)

    def test_la_surbrillance_est_dessinee(self):
        mx, my = self.point(2, 1)
        self.souris(mx, my, curses.BUTTON1_PRESSED)
        mx, my = self.point(6, 1)
        self.souris(mx, my, curses.REPORT_MOUSE_POSITION)
        self.souris(mx, my, curses.BUTTON1_RELEASED)
        self.app.stdscr.calls = []
        self.app._draw()
        jy, jx, _, _ = self.panneau()
        portion = [(x, t, a) for y, x, t, a in self.app.stdscr.calls
                   if y == jy + 2 and a & curses.A_REVERSE]
        # Ligne d'indice 16 à la rangée 1 du panneau : colonnes 2 à 6
        # en vidéo inverse, le reste sans.
        self.assertIn((jx + 3, "G_17_", curses.A_REVERSE), portion)
        tout = "".join(t for _, t, _ in portion)
        self.assertNotIn("LOG_17_AAAAAAAAAA_BBBBBBBBBB", tout)


class TestJsSpan(unittest.TestCase):
    """Bornes de surbrillance par ligne, indépendantes du sens."""

    def test_ligne_unique_colonnes_triees(self):
        self.assertEqual(App._jsel_span(((6, 3), (2, 3)), 3), (2, 6))
        self.assertIsNone(App._jsel_span(((6, 3), (2, 3)), 2))

    def test_premiere_ligne_jusqu_a_la_fin(self):
        # Glisser du bas vers le haut : la première ligne (indice 2)
        # part de sa colonne, la dernière s'arrête à la sienne.
        sel = ((4, 5), (2, 2))
        self.assertEqual(App._jsel_span(sel, 2), (2, None))
        self.assertEqual(App._jsel_span(sel, 5), (0, 4))
        self.assertEqual(App._jsel_span(sel, 3), (0, None))
        self.assertIsNone(App._jsel_span(sel, 1))
        self.assertIsNone(App._jsel_span(sel, 6))

    def test_derniere_ligne_du_debut_a_sa_colonne(self):
        sel = ((2, 2), (4, 5))
        self.assertEqual(App._jsel_span(sel, 2), (2, None))
        self.assertEqual(App._jsel_span(sel, 5), (0, 4))


if __name__ == "__main__":
    unittest.main()
