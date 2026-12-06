"""Repli des lignes du journal ([w]).

Sans repli, les lignes plus longues que le panneau sont tronquées ;
la bascule [w] les replie à la largeur du panneau, avec coupure aux
espaces, et le titre du journal l'annonce.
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

from pdterm.session import launch_log_dir  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class TestRepliLignes(unittest.TestCase):
    def test_coupure_aux_espaces(self):
        lignes = App._wrap_lines(["aaa bbb ccc ddd"], 7)
        self.assertEqual(lignes, ["aaa bbb", "ccc ddd"])

    def test_mot_plus_long_que_la_largeur(self):
        lignes = App._wrap_lines(["abcdefghij"], 4)
        self.assertEqual(lignes, ["abcd", "efgh", "ij"])

    def test_lignes_courtes_et_vides_inchangees(self):
        lignes = App._wrap_lines(["", "ok", "  fin"], 20)
        self.assertEqual(lignes, ["", "ok", "  fin"])

    def test_espaces_de_coupure_supprimes(self):
        # L'espace de coupure ne doit pas laisser de fin traînante ni
        # d'indentation fantôme sur la ligne suivante.
        lignes = App._wrap_lines(["aaaa    bb"], 6)
        self.assertEqual(lignes, ["aaaa", "bb"])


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


class TestBasculeRepliJournal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        ws = self.store.get("ws1")
        d = launch_log_dir(ws["id"], ws["agents"][0]["id"])
        os.makedirs(d, exist_ok=True)
        # Une ligne beaucoup plus large que le panneau du journal.
        with open(os.path.join(d, "20260101-010000-1.log"), "w") as f:
            f.write(" ".join("mot%03d" % n for n in range(60)))
        with open(os.path.join(d, "20260101-010000-1.log.exit"), "w") as f:
            f.write("0\n")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"   # agent arrêté : vue historique
        self.scr = EcranFactice()
        self.app.stdscr = self.scr

    def _trace(self):
        self.scr.calls = []
        self.app._draw()

    def _texte(self):
        return "\n".join(t for _, _, t, _ in self.scr.calls)

    def test_tronque_par_defaut_repli_apres_w(self):
        self.app.focus = "workspaces"
        self._trace()
        self.assertNotIn("(repli)", self._texte())
        # La ligne tronquée ne tient pas sur deux rangées.
        self.app._handle_key("w")
        self.assertTrue(self.app.journal_wrap)
        self._trace()
        self.assertIn("(repli)", self._texte())
        # La fin du mot long (mot059) apparaît : elle était tronquée.
        self.assertIn("mot059", self._texte())

    def test_w_depuis_le_focus_terminal(self):
        # Agent arrêté, focus terminal : [w] bascule aussi.
        self.app.focus = "terminal"
        self.app._handle_key("w")
        self.assertTrue(self.app.journal_wrap)
        self.app._handle_key("w")
        self.assertFalse(self.app.journal_wrap)

    def test_defilement_borne_aux_lignes_repliees(self):
        # L'offset de défilement est borné par le nombre de lignes
        # repliées : au-delà, il est ramené à zéro.
        self.app.focus = "workspaces"
        self.app._handle_key("w")
        self._trace()
        self.app.journal_scroll = 10000
        self._trace()
        self.assertEqual(self.app.journal_scroll, 0)


if __name__ == "__main__":
    unittest.main()
