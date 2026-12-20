"""Suppr dans la vue historique : supprime le journal sélectionné."""

import curses
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.session import launch_log_dir, list_launches  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class Grille:
    def __init__(self, rows, cols):
        self.rows, self.cols = rows, cols
        self.erase()

    def erase(self):
        self.g = [[" "] * self.cols for _ in range(self.rows)]

    def getmaxyx(self):
        return (self.rows, self.cols)

    def addstr(self, y, x, text, attr=0):
        for i, ch in enumerate(str(text)):
            if 0 <= y < self.rows and 0 <= x + i < self.cols:
                self.g[y][x + i] = ch

    def refresh(self):
        pass

    def texte(self):
        return "\n".join("".join(r) for r in self.g)


NOMS = ["20261216-100000-1.log", "20261216-110000-1.log",
        "20261216-120000-1.log"]        # du plus ancien au plus récent


class TestSupprimerUnJournal(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        store = Store(os.path.join(self.dir, "config.json"))
        store.add_workspace("ws1", self.dir)
        store.add_agent("ws1", "a1", "true")
        self.ws = store.get("ws1")
        self.agent = self.ws["agents"][0]
        self.d = launch_log_dir(self.ws["id"], self.agent["id"])
        os.makedirs(self.d, exist_ok=True)
        for n in NOMS:
            with open(os.path.join(self.d, n), "w") as f:
                f.write("contenu %s\n" % n)
            with open(os.path.join(self.d, n + ".exit"), "w") as f:
                f.write("0")
        self.app = App(None, store)
        self.app.colors_n = 256
        self.app.stdscr = Grille(30, 120)
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.app.focus = "terminal"
        self.app.history_forced = ("ws1", "a1")
        self.app._draw()
        self.reponse = True
        self.questions = []
        self.app._confirm = self._confirm

    def _confirm(self, question):
        self.questions.append(question)
        return self.reponse

    def _sel(self, nom):
        self.app.launch_sel = (self.agent["id"], nom)

    def _suppr(self):
        self.app._handle_key(curses.KEY_DC)
        self.app.stdscr.erase()
        self.app._draw()

    def _fichiers(self):
        return sorted(os.listdir(self.d))

    def test_supprime_le_journal_et_son_code_de_sortie(self):
        self._sel(NOMS[1])
        self._suppr()
        self.assertEqual(self._fichiers(),
                         sorted([NOMS[0], NOMS[0] + ".exit",
                                 NOMS[2], NOMS[2] + ".exit"]))
        self.assertEqual(len(self.questions), 1)
        self.assertIn(NOMS[1], self.questions[0])

    def test_la_selection_passe_au_journal_suivant(self):
        # Liste : récent d'abord. Retirer le 2e : le plus ancien suit.
        self._sel(NOMS[1])
        self._suppr()
        self.assertEqual(self.app.launch_sel, (self.agent["id"], NOMS[0]))

    def test_dernier_de_la_liste_selectionne_le_precedent(self):
        self._sel(NOMS[0])               # le plus ancien : en bas de liste
        self._suppr()
        self.assertEqual(self.app.launch_sel, (self.agent["id"], NOMS[1]))

    def test_le_journal_affiche_est_reinitialise(self):
        self._sel(NOMS[2])
        self.app.journal_scroll = 12
        self.app.jsel = ((0, 0), (0, 3))
        self._suppr()
        self.assertEqual(self.app.journal_scroll, 0)
        self.assertIsNone(self.app.jsel)
        self.assertEqual(self.app.launch_sel, (self.agent["id"], NOMS[1]))
        self.assertIn("contenu %s" % NOMS[1], self.app.stdscr.texte())

    def test_refus_de_la_confirmation(self):
        self.reponse = False
        self._sel(NOMS[1])
        self._suppr()
        self.assertEqual(len(self._fichiers()), 6)
        self.assertEqual(self.app.launch_sel, (self.agent["id"], NOMS[1]))

    def test_dernier_journal_laisse_une_liste_vide(self):
        for n in NOMS[1:]:
            self._sel(n)
            self._suppr()
        self._sel(NOMS[0])
        self._suppr()
        self.assertEqual(self._fichiers(), [])
        self.assertIsNone(self.app.launch_sel)
        # Suppr encore : rien à supprimer, rien ne plante.
        n = len(self.questions)
        self._suppr()
        self.assertEqual(len(self.questions), n)

    def test_echec_de_suppression_garde_la_selection(self):
        self._sel(NOMS[1])
        with mock.patch("pdterm.ui.os.unlink",
                        side_effect=PermissionError(13, "Permission denied")):
            self._suppr()
        self.assertEqual(len(self._fichiers()), 6)
        self.assertEqual(self.app.launch_sel, (self.agent["id"], NOMS[1]))
        self.assertIn("suppression impossible", self.app.message)

    def test_journal_deja_parti(self):
        self._sel(NOMS[1])
        os.unlink(os.path.join(self.d, NOMS[1]))
        self._suppr()
        self.assertNotEqual(self.app.launch_sel, (self.agent["id"], NOMS[1]))
        self.assertEqual(len(list_launches(self.ws["id"],
                                           self.agent["id"])), 2)

    def test_un_lancement_de_la_file_selectionne_garde_la_priorite(self):
        item = {"label": "T=1"}
        self.app.queue[self.agent["id"]] = [item]
        self.app.queue_sel = item
        self._sel(NOMS[1])
        self._suppr()
        self.assertEqual(len(self._fichiers()), 6)      # journaux intacts
        self.assertEqual(self.app.queue.get(self.agent["id"]), None)

    def test_focus_agents_suppr_supprime_toujours_l_agent(self):
        appels = []
        self.app._delete_agent = lambda: appels.append("agent")
        self.app.focus = "agents"
        self._sel(NOMS[1])
        self._suppr()
        self.assertEqual(appels, ["agent"])
        self.assertEqual(len(self._fichiers()), 6)

    def test_clic_sur_un_journal_le_met_au_clavier(self):
        # Le focus passe au terminal et la file n'a plus de sélection :
        # Suppr vise donc le journal.
        self.app.focus = "agents"
        item = {"label": "T=1"}
        self.app.queue[self.agent["id"]] = [item]
        self.app.queue_sel = item
        lst = self.app._history_panels(self.app._layout()["term"])[0]
        ly, lx, lw, lh = lst
        mouse = curses.BUTTON1_PRESSED
        curses.getmouse = lambda: (0, lx + 3, ly + 2, 0, mouse)  # 2e ligne
        self.app._handle_mouse()
        self.assertEqual(self.app.focus, "terminal")
        self.assertIsNone(self.app.queue_sel)
        self.assertEqual(self.app.launch_sel, (self.agent["id"], NOMS[1]))

    def test_l_aide_annonce_suppr(self):
        self._sel(NOMS[1])
        self.app.stdscr = Grille(30, 160)      # l'aide cède aux boutons
        self.app._draw()
        self.assertIn("Suppr : effacer le journal",
                      self.app.stdscr.texte().replace("\n", ""))
        # Aucun journal sélectionné : pas d'aide Suppr.
        self.app.launch_sel = None
        self.app.stdscr.erase()
        for n in NOMS:
            os.unlink(os.path.join(self.d, n))
        self.app._draw()
        self.assertNotIn("effacer le journal",
                         self.app.stdscr.texte().replace("\n", ""))


if __name__ == "__main__":
    unittest.main()
