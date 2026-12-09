"""Fenêtre visible des listes défilantes des panneaux."""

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


class TestPanelView(unittest.TestCase):
    def test_fenetre_dans_les_bornes(self):
        # Vue trop haute : ramenée sous le curseur ; trop basse : dans
        # la liste. Le curseur reste toujours visible.
        self.assertEqual(App._panel_view(-5, 0, 10, 4), 0)
        self.assertEqual(App._panel_view(50, 0, 10, 4), 0)
        self.assertEqual(App._panel_view(50, 8, 10, 4), 6)

    def test_liste_courante_sans_defilement(self):
        # La liste tient à l'écran : la vue reste à zéro.
        self.assertEqual(App._panel_view(0, 3, 4, 10), 0)
        self.assertEqual(App._panel_view(2, 0, 4, 10), 0)

    def test_le_curseur_reste_visible(self):
        # Le curseur descend : la fenêtre suit ; il remonte : pareil.
        self.assertEqual(App._panel_view(0, 5, 10, 4), 2)
        self.assertEqual(App._panel_view(4, 2, 10, 4), 2)

    def test_liste_vide_et_hauteur_nulle(self):
        self.assertEqual(App._panel_view(0, 0, 0, 4), 0)
        self.assertEqual(App._panel_view(3, 0, 5, 0), 0)

    @staticmethod
    def _bare():
        """App sans initialisation, pour les méthodes d'état pur."""
        app = object.__new__(App)
        app.ws_cursor = 0
        app.agent_cursor = 0
        app.ws_view = 0
        app.ag_view = 0
        return app

    def test_molette_la_fenetre_bornee(self):
        # La molette ne dépasse ni le début ni la fin de la liste.
        app = self._bare()
        app._wheel_panel("ag", (3, 0, 24, 34), 45, +5)
        self.assertEqual(app.ag_view, 5)
        app._wheel_panel("ag", (3, 0, 24, 34), 45, +100)
        # 32 lignes de liste : 15 éléments (deux lignes chacun, plus
        # l'intercalaire final).
        self.assertEqual(app.ag_view, 45 - 15)
        app._wheel_panel("ag", (3, 0, 24, 34), 45, -100)
        self.assertEqual(app.ag_view, 0)

    def test_molette_le_curseur_suit_la_fenetre(self):
        # Curseur en haut, molette vers le bas : il descend avec la
        # fenêtre ; la sélection n'est pas touchée ici, seul l'état
        # des listes l'est.
        app = self._bare()
        app._wheel_panel("ws", (0, 0, 24, 8), 10, +5)
        self.assertEqual(app.ws_view, 5)
        self.assertEqual(app.ws_cursor, 5)
        app._wheel_panel("ws", (0, 0, 24, 8), 10, -2)
        # Le curseur reste dans la fenêtre [3, 6) : il ne bouge pas.
        self.assertEqual(app.ws_view, 3)
        self.assertEqual(app.ws_cursor, 5)
        # Il ne la suit que s'il en sortirait.
        app._wheel_panel("ws", (0, 0, 24, 8), 10, -5)
        self.assertEqual(app.ws_view, 0)
        self.assertEqual(app.ws_cursor, 2)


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


class TestDefilementPanneaux(unittest.TestCase):
    """Liste d'agents plus grande que le panneau : elle défile."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        for i in range(1, 46):
            self.store.add_agent("ws1", "agent-%02d" % i, "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.focus = "agents"
        self.scr = EcranFactice()
        self.app.stdscr = self.scr

    def _trace(self):
        self.scr.calls = []
        self.app._draw()
        return self.scr.calls

    def _ligne(self, y):
        cells = {}
        for yy, x, text, _attr in self.scr.calls:
            if yy == y:
                for i, ch in enumerate(text):
                    cells[x + i] = ch
        return "".join(cells.get(x, " ") for x in range(24)).rstrip()

    def _premiere_et_derniere_lignes_agents(self):
        """Première et dernière rangées d'éléments du panneau agents."""
        ay, ax, aw, ah = self.app._layout()["ag"]
        n = App._panel_items_visible(ah - 2)
        return ay + 2, ay + 2 + 2 * (n - 1)

    def test_les_flèches_font_défiler_la_liste(self):
        self._trace()
        for _ in range(40):
            self.app._handle_key(curses.KEY_DOWN)
        self.assertEqual(self.app.agent_cursor, 40)
        self._trace()
        # Le curseur agent-41 est en bas de la fenêtre ; la tête liste
        # l'élément décalé d'autant que la fenêtre compte de lignes.
        tete, bas = self._premiere_et_derniere_lignes_agents()
        premier = 40 - ((bas - tete) // 2 + 1) + 1
        self.assertIn("agent-%02d" % (premier + 1), self._ligne(tete))
        self.assertIn("agent-41", self._ligne(bas))

    def test_la_molette_du_panneau_défile(self):
        self._trace()
        ay, ax, _, _ = self.app._layout()["ag"]
        mx, my = ax + 5, ay + 5
        original = curses.getmouse
        curses.getmouse = lambda: (0, mx, my, 0, curses.BUTTON5_PRESSED)
        try:
            for _ in range(5):
                self.app._handle_mouse()
        finally:
            curses.getmouse = original
        self.assertEqual(self.app.ag_view, 5)
        self._trace()
        tete, _ = self._premiere_et_derniere_lignes_agents()
        self.assertIn("agent-06", self._ligne(tete))


class TestSurlignageTroisLignes(unittest.TestCase):
    """L'élément surligné déborde en demi-blocs sur ses intercalaires."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        for name in ("a1", "a2", "a3"):
            self.store.add_agent("ws1", name, "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.scr = EcranFactice()
        self.app.stdscr = self.scr

    def _ligne(self, y):
        return TestDefilementPanneaux._ligne(self, y)

    def _colonne(self):
        self.scr.calls = []
        self.app._draw()
        ay = self.app._layout()["ag"][0]
        return [self._ligne(ay + 1 + r)[:3].strip() for r in range(7)]

    def test_caracteres_d_intercalaire(self):
        from pdterm.ui import _separator_char
        self.assertEqual(_separator_char(False, False), " ")
        self.assertEqual(_separator_char(True, False), "\u2580")
        self.assertEqual(_separator_char(False, True), "\u2584")
        self.assertEqual(_separator_char(True, True), "\u2588")

    def test_agent_du_milieu(self):
        self.app.focus = "workspaces"
        self.app.selected_agent = "a2"
        col = self._colonne()
        self.assertEqual(col[0], "")            # avant a1
        self.assertIn("a1", self._ligne(self.app._layout()["ag"][0] + 2))
        self.assertEqual(col[2], "\u2584" * 3)  # au-dessus de a2
        self.assertEqual(col[4], "\u2580" * 3)  # en dessous de a2
        self.assertEqual(col[6], "")            # après a3

    def test_premier_et_dernier(self):
        self.app.focus = "workspaces"
        self.app.selected_agent = "a1"
        col = self._colonne()
        self.assertEqual(col[0], "\u2584" * 3)
        self.assertEqual(col[2], "\u2580" * 3)
        self.app.selected_agent = "a3"
        col = self._colonne()
        self.assertEqual(col[4], "\u2584" * 3)
        self.assertEqual(col[6], "\u2580" * 3)

    def test_clic_sur_les_lignes(self):
        self.app._fit_displayed = lambda: None
        rect = (0, 0, 20, 10)
        names = ["a1", "a2", "a3"]
        # Élément ou intercalaire au-dessus : même agent.
        for my, attendu in ((1, "a1"), (2, "a1"), (3, "a2"), (4, "a2"),
                            (6, "a3")):
            self.app._click_list(rect, names, 2, my, "ag")
            self.assertEqual(self.app.selected_agent, attendu)
        # Intercalaire final : rien de sélectionné en plus.
        self.app._click_list(rect, names, 2, 7, "ag")
        self.assertEqual(self.app.selected_agent, "a3")


if __name__ == "__main__":
    unittest.main()
