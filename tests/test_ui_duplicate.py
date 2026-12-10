"""Duplication d'un agent ([d]) et suppression par la touche Suppr."""

import curses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class TestDuplication(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "config.json")
        self.store = Store(self.path)
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "claude", cwd="/tmp",
                             env={"K": "v"}, args="M=1")
        self.store.add_agent("ws1", "a2", "true")
        self.store.set_schedule("ws1", "a1", 0, 60)
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.focus = "agents"
        self.app.agent_cursor = 0
        self.app.selected_agent = "a1"
        self.confirms = []
        self.app._confirm = lambda msg: self.confirms.append(msg) or True

    def names(self):
        return [a["name"] for a in self.store.get("ws1")["agents"]]

    def test_d_duplique_sous_l_original(self):
        self.app._handle_key("d")
        self.assertEqual(self.names(), ["a1", "a1 copie", "a2"])
        self.assertEqual(self.app.selected_agent, "a1 copie")
        self.assertEqual(self.app.agent_cursor, 1)
        self.assertEqual(self.confirms, [])     # rien de supprimé

    def test_copie_des_reglages(self):
        self.app._handle_key("d")
        a1, copie = self.store.get("ws1")["agents"][:2]
        for k in ("command", "cwd", "env", "args"):
            self.assertEqual(copie[k], a1[k])
        self.assertNotEqual(copie["id"], a1["id"])
        self.assertIsNotNone(a1["schedule"])
        self.assertIsNone(copie["schedule"])
        # Copie indépendante de l'env.
        copie["env"]["K"] = "autre"
        self.assertEqual(a1["env"]["K"], "v")
        # Persistée.
        reloaded = Store(self.path)
        self.assertEqual([a["name"] for a in reloaded.get("ws1")["agents"]],
                         ["a1", "a1 copie", "a2"])

    def test_noms_uniques(self):
        self.app._handle_key("d")
        self.app.agent_cursor = 0
        self.app._handle_key("d")
        self.app.agent_cursor = 0
        self.app._handle_key("d")
        self.assertEqual(self.names(),
                         ["a1", "a1 copie 3", "a1 copie 2", "a1 copie", "a2"])

    def test_suppr_supprime_l_agent(self):
        self.app._handle_key(curses.KEY_DC)
        self.assertEqual(self.names(), ["a2"])
        self.assertEqual(len(self.confirms), 1)

    def test_suppr_supprime_l_espace(self):
        self.app.focus = "workspaces"
        called = []
        self.app._delete_workspace = lambda: called.append(True)
        self.app._handle_key("d")
        self.assertEqual(called, [])            # [d] ne supprime plus
        self.app._handle_key(curses.KEY_DC)
        self.assertEqual(called, [True])


if __name__ == "__main__":
    unittest.main()


class TestBarreEtat(unittest.TestCase):
    """Barre d'état selon le focus : espaces ou agent."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"

        class Ecran:
            calls = []

            def erase(s):
                pass

            def getmaxyx(s):
                return (30, 80)

            def addstr(s, y, x, t, a=0):
                s.calls.append((y, x, str(t)))

            def refresh(s):
                pass

        self.scr = Ecran()
        self.app.stdscr = self.scr

    def barre(self):
        self.scr.calls = []
        self.app._draw()
        return "".join(t for y, x, t in self.scr.calls if y == 29)

    def test_focus_agents(self):
        self.app.focus = "agents"
        b = self.barre()
        for etiquette in ("[N]ouveau", "[D]upliquer", "[Suppr]", "[F]ile",
                          "[Q]uitter"):
            self.assertIn(etiquette, b)
        self.assertNotIn("[A]", b)

    def test_focus_espaces(self):
        self.app.focus = "workspaces"
        b = self.barre()
        self.assertIn("[A]jouter", b)
        self.assertNotIn("[D]upliquer", b)

    def test_clic_dupliquer(self):
        self.app.focus = "agents"
        self.barre()
        x0 = next(x0 for x0, x1, a in self.app._buttons if a == "duplicate")
        self.app._click_status(x0)
        self.assertEqual([a["name"] for a in self.store.get("ws1")["agents"]],
                         ["a1", "a1 copie"])

    def test_suppr_depuis_le_terminal_vise_l_agent(self):
        self.app.focus = "terminal"
        self.barre()
        visé = []
        self.app._delete_agent = lambda: visé.append("agent")
        self.app._delete_workspace = lambda: visé.append("espace")
        x0 = next(x0 for x0, x1, a in self.app._buttons if a == "delete")
        self.app._click_status(x0)
        self.assertEqual(visé, ["agent"])
