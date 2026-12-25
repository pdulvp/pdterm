"""Fenêtre d'aide [?]."""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

import curses  # noqa: E402

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import HELP_LINES, App  # noqa: E402


class Ecran:
    def __init__(self, rows=30, cols=120):
        self.size = (rows, cols)

    def getmaxyx(self):
        return self.size

    def erase(self):
        pass

    def addstr(self, *args):
        pass

    def refresh(self):
        pass


class Fenetre(Ecran):
    """Fenêtre factice : touches scriptées, texte écrit mémorisé."""

    def __init__(self, keys, rows, cols):
        super().__init__(rows, cols)
        self.keys = list(keys)
        self.text = []
        self.frames = []

    def keypad(self, flag):
        pass

    def erase(self):
        self.text = []

    def addstr(self, y, x, s, *a):
        self.text.append(s)

    def insstr(self, y, x, s, *a):
        self.text.append(s)

    def get_wch(self):
        self.frames.append(" ".join(self.text))
        return self.keys.pop(0)


class TestAide(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"

    def _aide(self, keys, rows=30, cols=120):
        win = Fenetre(keys, rows, cols)
        with mock.patch.object(curses, "newwin", lambda *a: win), \
                mock.patch.object(self.app, "_mouse_passthrough"):
            self.app.stdscr = Ecran(rows, cols)
            self.app._help()
        return win

    def test_contenu_et_fermeture(self):
        win = self._aide(["x", "\x1b"], rows=60)
        self.assertEqual(win.keys, [])          # "x" ignoré, Échap ferme
        texte = win.frames[0]
        for mot in ("Tab", "Suppr", "PgUp", "molette", "EDITOR"):
            self.assertIn(mot, texte)

    def test_ferme_par_q_point_interrogation_entree(self):
        for k in ("q", "?", "\n"):
            win = self._aide([k], rows=60)
            self.assertEqual(win.keys, [])

    def test_defilement(self):
        win = self._aide([curses.KEY_NPAGE, curses.KEY_END, curses.KEY_HOME,
                          curses.KEY_UP, "q"], rows=14)
        self.assertEqual(len(win.frames), 5)
        self.assertNotEqual(win.frames[0], win.frames[1])
        self.assertEqual(win.frames[0], win.frames[3])   # Début, puis Haut
        self.assertIn("▓", win.frames[0])                # barre présente

    def test_touche_interrogation_ouvre_hors_terminal(self):
        with mock.patch.object(self.app, "_help") as h:
            self.app.focus = "agents"
            self.app._handle_key("?")
            self.app.focus = "workspaces"
            self.app._handle_key("?")
        self.assertEqual(h.call_count, 2)

    def test_interrogation_vue_historique(self):
        # Agent arrêté : le terminal affiche l'historique, [?] ouvre l'aide.
        with mock.patch.object(self.app, "_help") as h:
            self.app.focus = "terminal"
            self.app._handle_key("?")
        h.assert_called_once()

    def test_interrogation_partie_au_pty(self):
        # Terminal en cours d'exécution : la touche va à l'agent.
        sess = mock.Mock()
        sess.is_running.return_value = True
        with mock.patch.object(self.app, "_help") as h, \
                mock.patch.object(self.app, "_current_session",
                                  return_value=sess), \
                mock.patch.object(self.app, "_terminal_key") as tk:
            self.app.focus = "terminal"
            self.app._handle_key("?")
        h.assert_not_called()
        tk.assert_called_once_with("?")

    def test_bouton_de_la_barre(self):
        self.app._draw_status(self.app._layout())
        boutons = [a for _, _, a in self.app._buttons]
        self.assertIn("help", boutons)
        x0, x1, _ = next(b for b in self.app._buttons if b[2] == "help")
        with mock.patch.object(self.app, "_help") as h:
            self.app._click_status(x0)
        h.assert_called_once()

    def test_touches_documentees_existent(self):
        texte = "\n".join(HELP_LINES)
        for t in ("Suppr", "PgUp / PgDn", "Maj+Tab", "Ctrl+clic"):
            self.assertIn(t, texte)


if __name__ == "__main__":
    unittest.main()
