"""Fin d'un agent : l'historique affiche le journal qui vient de finir.

La sélection d'un ancien journal dans la page de l'agent est remplacée
par celui du lancement terminé, une seule fois : l'utilisateur peut
ensuite revenir sur un autre journal.
"""

import curses
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class Ecran:
    def getmaxyx(self):
        return (40, 120)


class TestSuiviJournal(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.store.add_agent("ws1", "a2", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        self.ws = self.store.get("ws1")

    def _run(self, name, command):
        agent = next(a for a in self.ws["agents"] if a["name"] == name)
        self.assertTrue(self.app._spawn_session(self.ws, agent,
                                                command=command))
        return agent, self.app.sessions[("ws1", name)]

    def _wait_end(self, sess):
        deadline = time.time() + 5
        while time.time() < deadline:
            if (not sess.is_running() and sess.log_path
                    and os.path.exists(sess.log_path)):
                return
            time.sleep(0.02)
        self.fail("la session ne s'est pas terminée")

    def test_selection_suit_le_dernier_lancement(self):
        self.app.selected_agent = "a1"
        agent, first = self._run("a1", "echo un")
        self._wait_end(first)
        self.app._follow_finished_sessions()
        self.assertEqual(self.app.launch_sel,
                         (agent["id"], os.path.basename(first.log_path)))
        # L'utilisateur choisit un autre journal (ici, un ancien fictif)
        # puis relance : la fin du nouveau lancement reprend la main.
        self.app.launch_sel = (agent["id"], "ancien.log")
        time.sleep(1.1)             # horodatage à la seconde
        _, second = self._run("a1", "echo deux")
        self.app._follow_finished_sessions()     # encore en cours ou non
        self._wait_end(second)
        self.app._follow_finished_sessions()
        self.assertEqual(self.app.launch_sel,
                         (agent["id"], os.path.basename(second.log_path)))
        # Une seule fois : un choix ultérieur n'est plus écrasé.
        self.app.launch_sel = (agent["id"], "ancien.log")
        self.app._follow_finished_sessions()
        self.assertEqual(self.app.launch_sel, (agent["id"], "ancien.log"))

    def test_autre_agent_ne_change_pas_la_selection(self):
        self.app.selected_agent = "a1"
        self.app.launch_sel = ("x", "garde.log")
        _, sess = self._run("a2", "echo autre")
        self._wait_end(sess)
        self.app._follow_finished_sessions()
        self.assertEqual(self.app.launch_sel, ("x", "garde.log"))

    def test_attend_le_journal_finalise(self):
        self.app.selected_agent = "a1"
        agent, sess = self._run("a1", "sleep 0.3")
        self.app.launch_sel = ("x", "garde.log")
        self.app._follow_finished_sessions()
        self.assertEqual(self.app.launch_sel, ("x", "garde.log"))
        self._wait_end(sess)
        self.app._follow_finished_sessions()
        self.assertEqual(self.app.launch_sel[1],
                         os.path.basename(sess.log_path))


if __name__ == "__main__":
    unittest.main()
