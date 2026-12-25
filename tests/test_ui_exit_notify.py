"""Notification quand un agent se termine : FIN ou ERREUR."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

import curses  # noqa: E402

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class Ecran:
    def getmaxyx(self):
        return (30, 120)

    def erase(self):
        pass

    def addstr(self, *args):
        pass

    def refresh(self):
        pass


class TestNotificationDeFin(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.store.add_agent("ws1", "a2", "true")
        self.ws = self.store.get("ws1")
        self.a1, self.a2 = self.ws["agents"]
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a2"          # a1 n'est pas affiché
        self.sessions = []

    def tearDown(self):
        for s in self.sessions:
            s.kill()

    def _lancer(self, command, agent=None):
        agent = agent or self.a1
        self.assertTrue(self.app._spawn_session(self.ws, agent,
                                                command=command))
        sess = self.app.sessions[(self.ws["name"], agent["name"])]
        self.sessions.append(sess)
        return sess

    def _attendre_fin(self, sess, n=1):
        fin = time.monotonic() + 5
        while time.monotonic() < fin:
            if sess.state == "exited" and len(self.app.exit_events) >= n:
                return
            time.sleep(0.02)
        self.fail("la session ne s'est pas terminée")

    def _notifs(self, agent=None):
        return self.app.notifications.for_agent((agent or self.a1)["id"])

    def test_sortie_normale_notifie_fin(self):
        sess = self._lancer("exit 0")
        self._attendre_fin(sess)
        self.app._notify_exits(None)
        (ts, status, message), = self._notifs()
        self.assertEqual(status, "FIN")
        self.assertIn("normalement", message)

    def test_code_non_nul_notifie_erreur(self):
        sess = self._lancer("exit 3")
        self._attendre_fin(sess)
        self.app._notify_exits(None)
        (ts, status, message), = self._notifs()
        self.assertEqual(status, "ERREUR")
        self.assertIn("code 3", message)

    def test_signal_notifie_erreur(self):
        sess = self._lancer("kill -9 $$")
        self._attendre_fin(sess)
        self.app._notify_exits(None)
        (ts, status, message), = self._notifs()
        self.assertEqual(status, "ERREUR")
        self.assertIn("signal 9", message)

    def test_arret_demande_ne_notifie_pas(self):
        sess = self._lancer("sleep 30")
        sess.kill()
        self._attendre_fin(sess)
        self.app._notify_exits(None)
        self.assertEqual(self._notifs(), [])

    def test_agent_affiche_ne_notifie_pas(self):
        sess = self._lancer("exit 1")
        self._attendre_fin(sess)
        self.app._notify_exits(sess)
        self.assertEqual(self._notifs(), [])

    def test_agent_supprime_ne_notifie_pas(self):
        sess = self._lancer("exit 1")
        self._attendre_fin(sess)
        self.store.remove_agent("ws1", "a1")
        self.app._notify_exits(None)
        self.assertEqual(self.app.notifications.for_agent(self.a1["id"]), [])

    def test_session_remplacee_est_notifiee(self):
        # La file d'attente relance l'agent dès qu'il se termine : la
        # session plantée est tuée (kill) à son remplacement, mais sa fin
        # n'était pas demandée.
        sess = self._lancer("exit 2")
        self._attendre_fin(sess)
        self.assertFalse(sess.ended_by_kill)
        self._lancer("sleep 30")
        self.app._notify_exits(None)
        (ts, status, message), = self._notifs()
        self.assertEqual(status, "ERREUR")

    def test_arret_puis_kill_tardif_garde_le_resultat(self):
        sess = self._lancer("exit 0")
        self._attendre_fin(sess)
        sess.kill()                       # kill après la fin naturelle
        self.assertTrue(sess.killed)
        self.assertFalse(sess.ended_by_kill)

    def test_la_boucle_d_activite_les_traite(self):
        sess = self._lancer("exit 4")
        self._attendre_fin(sess)
        self.app._watch_activity()
        self.assertEqual(len(self._notifs()), 1)
        self.assertEqual(len(self.app.exit_events), 0)

    def test_notification_a_la_popup_et_au_marqueur(self):
        sess = self._lancer("exit 1")
        self._attendre_fin(sess)
        self.app._notify_exits(None)
        self.app._update_unread()
        self.assertIn(self.a1["id"], self.app.unread_agents)
        self.assertEqual(self.app.popup_queue[-1][2], "ERREUR")


if __name__ == "__main__":
    unittest.main()
