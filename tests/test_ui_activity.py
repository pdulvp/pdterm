"""Activité des agents : « attend une réponse » et popups de repos."""

import curses
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

import pdterm.ui as ui  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import App, _screen_waiting  # noqa: E402


def cells(*texts):
    return [[(ch, 7, 0, 0, 0) for ch in t] for t in texts]


class FausseSession:
    def __init__(self):
        self.busy = False
        self.lines = cells("$")

    def is_running(self):
        return True

    def is_busy(self):
        return self.busy

    @contextmanager
    def view(self):
        class Emu:
            pass
        emu = Emu()
        emu.visible_lines = lambda offset=0: self.lines
        yield emu


class TestQuestionsALEcran(unittest.TestCase):
    def test_invites_reconnues(self):
        for t in ("Overwrite file? (y/n)", "Continue? [Y/n]",
                  "Do you want to proceed?", " ❯ 1. Yes",
                  "Allow edit to main.py?", "Press Enter to continue"):
            self.assertTrue(_screen_waiting(cells("sortie", t, "", "")), t)

    def test_ecran_ordinaire(self):
        self.assertFalse(_screen_waiting(cells("$ ls", "a b c", "$ ")))

    def test_seules_les_dernieres_lignes_comptent(self):
        lignes = cells("Continue? (y/n)", *["ligne %d" % i
                                             for i in range(20)])
        self.assertFalse(_screen_waiting(lignes))


class TestSuiviActivite(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.store.add_agent("ws1", "a2", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.sess = FausseSession()
        self.app.sessions[("ws1", "a1")] = self.sess
        self.app.selected_agent = "a2"     # a1 n'est pas affiché
        self.a1 = self.store.get("ws1")["agents"][0]
        self.t = 100.0
        self._orig = ui.time.monotonic
        ui.time.monotonic = lambda: self.t

    def tearDown(self):
        ui.time.monotonic = self._orig

    def tick(self, dt):
        self.t += dt
        self.app._watch_activity()

    def calme(self):
        """Premier tour calme, puis assez de calme pour le confirmer."""
        self.tick(0.1)
        self.tick(ui.ACTIVITY_IDLE_CONFIRM + 0.1)

    def statuts(self):
        return [st for _, st, _ in self.app.notifications.for_agent(
            self.a1["id"])]

    def test_repos_apres_un_vrai_travail(self):
        self.sess.busy = True
        self.tick(0)
        self.tick(6)
        self.sess.busy = False
        self.tick(0.1)
        self.tick(1)
        self.assertEqual(self.statuts(), [])     # calme pas confirmé
        self.tick(1.5)
        self.assertEqual(self.statuts(), ["REPOS"])
        self.assertTrue(self.app.popup_queue)
        self.tick(5)
        self.assertEqual(self.statuts(), ["REPOS"])  # une seule fois

    def test_rafale_courte_sans_notification(self):
        self.sess.busy = True
        self.tick(0)
        self.tick(1)
        self.sess.busy = False
        self.calme()
        self.assertEqual(self.statuts(), [])

    def test_attente_d_une_reponse(self):
        self.sess.busy = True
        self.tick(0)
        self.sess.busy = False
        self.sess.lines = cells("Do you want to proceed?", "❯ 1. Yes",
                                "  2. No")
        self.calme()
        self.assertEqual(self.statuts(), ["ATTENTE"])
        self.assertEqual(self.app._agent_badge("a1"), "?")
        # Réponse donnée, l'agent repart puis s'arrête vite : rien.
        self.sess.busy = True
        self.tick(0.1)
        self.assertNotEqual(self.app._agent_badge("a1"), "?")
        self.sess.busy = False
        self.sess.lines = cells("$")
        self.calme()
        self.assertEqual(self.statuts(), ["ATTENTE"])
        self.assertEqual(self.app._agent_badge("a1"), "●")

    def test_pastille_de_l_espace(self):
        self.store.add_workspace("ws2", self.dir)
        self.assertEqual(self.app._ws_badge("ws1"), "●")
        self.assertEqual(self.app._ws_badge("ws2"), " ")
        self.sess.busy = True           # pas de spinner sur l'espace
        self.assertEqual(self.app._ws_badge("ws1"), "●")
        self.sess.is_running = lambda: False
        self.assertEqual(self.app._ws_badge("ws1"), " ")

    def test_signe_de_planification(self):
        self.assertEqual(self.app._agent_marker("a1"), "")
        self.a1["schedule"] = {"every": 30}
        self.assertEqual(self.app._agent_marker("a1"), "◷")
        self.assertEqual(self.app._agent_marker("a2"), "")

    def test_agent_affiche_sans_popup(self):
        self.app.selected_agent = "a1"
        self.app.focus = "terminal"
        self.sess.busy = True
        self.tick(0)
        self.tick(6)
        self.sess.busy = False
        self.sess.lines = cells("Continue? (y/n)")
        self.calme()
        self.assertEqual(self.statuts(), [])
        self.assertEqual(self.app._agent_badge("a1"), "?")


if __name__ == "__main__":
    unittest.main()
