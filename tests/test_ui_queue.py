"""File d'attente : relancer un agent en cours avec d'autres arguments.

Le lancement attend la fin de la session en cours (journal finalisé),
puis part avec sa propre commande ; le panneau FILE D'ATTENTE de la vue
historique liste ce qui attend, un clic retire une ligne.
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
    def __init__(self):
        self.calls = []

    def erase(self):
        pass

    def getmaxyx(self):
        return (40, 140)

    def addstr(self, y, x, text, attr=0):
        self.calls.append((y, x, str(text), attr))

    def refresh(self):
        pass


class TestFileAttente(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "sleep $T; echo fini $T",
                             args="T=0.3")
        self.store.add_agent("ws1", "a2", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.app.agent_cursor = 0
        self.ws = self.store.get("ws1")
        self.a1 = self.ws["agents"][0]
        self.valeurs = []
        # Le dialogue d'arguments répond avec la prochaine valeur.
        self.app._form = (lambda title, labels, initials, validate:
                          validate([[self.valeurs.pop(0)]])[1])
        self.app._confirm = lambda msg: True

    def tearDown(self):
        for s in self.app.sessions.values():
            s.kill()

    def session(self):
        return self.app.sessions.get(("ws1", "a1"))

    def attendre(self, cond, delai=5):
        fin = time.time() + delai
        while time.time() < fin:
            self.app._follow_finished_sessions()
            self.app._run_queues()
            if cond():
                return
            time.sleep(0.02)
        self.fail("délai dépassé")

    def test_relance_apres_la_fin(self):
        self.valeurs = ["0.3", "0", "0"]
        self.app._start_agent(self.a1)
        premier = self.session()
        self.assertEqual(premier.command, "sleep 0.3; echo fini 0.3")
        # En cours : deux nouveaux lancements vont en file.
        self.app._start_agent(self.a1)
        self.app._enqueue_agent()
        self.assertIs(self.session(), premier)
        file = self.app.queue[self.a1["id"]]
        self.assertEqual([i["label"] for i in file], ["T=0", "T=0"])
        self.app._run_queues()
        self.assertIs(self.session(), premier)     # encore en cours
        self.attendre(lambda: self.session() is not premier)
        self.assertEqual(self.session().command, "sleep 0; echo fini 0")
        self.assertEqual(len(self.app.queue[self.a1["id"]]), 1)
        # Le journal du premier lancement est finalisé et conservé.
        self.assertTrue(os.path.exists(premier.log_path))
        second = self.session()
        self.attendre(lambda: self.session() is not second)
        self.assertNotIn(self.a1["id"], self.app.queue)

    def test_agent_arrete_demarre_tout_de_suite(self):
        self.valeurs = ["0"]
        self.app._enqueue_agent()
        self.assertIsNotNone(self.session())
        self.assertNotIn(self.a1["id"], self.app.queue)

    def test_annuler_le_dialogue_n_ajoute_rien(self):
        self.valeurs = ["5"]
        self.app._start_agent(self.a1)
        self.app._form = lambda *a, **k: None
        self.app._enqueue_agent()
        self.assertNotIn(self.a1["id"], self.app.queue)

    def test_panneau_et_retrait(self):
        self.valeurs = ["5", "1", "2"]
        self.app._start_agent(self.a1)
        self.app._enqueue_agent()
        self.app._enqueue_agent()
        self.app.history_forced = ("ws1", "a1")
        self.app.focus = "terminal"
        self.app.stdscr.calls = []
        self.app._draw()
        textes = [c[2] for c in self.app.stdscr.calls]
        self.assertTrue(any("FILE D'ATTENTE" in t for t in textes))
        self.assertTrue(any("1. T=1" in t for t in textes))
        self.assertTrue(any("2. T=2" in t for t in textes))
        # Clic sur la première ligne : sélectionnée, puis Suppr.
        _, _, _, (qy, qx, qw, qh) = self.app._history_panels(
            self.app._layout()["term"])
        original = curses.getmouse
        curses.getmouse = lambda: (0, qx + 3, qy + 1, 0,
                                   curses.BUTTON1_CLICKED)
        try:
            self.app._handle_mouse()
        finally:
            curses.getmouse = original
        self.assertEqual(self.app.queue_sel["label"], "T=1")
        self.app._handle_key(curses.KEY_DC)
        self.assertEqual([i["label"] for i in self.app.queue[self.a1["id"]]],
                         ["T=2"])
        self.assertEqual(self.app.queue_sel["label"], "T=2")
        self.app._handle_key(curses.KEY_DC)
        self.assertEqual(self.app.queue, {})
        self.assertIsNone(self.app.queue_sel)

    def test_pageup_pagedown_deplacent(self):
        self.valeurs = ["5", "1", "2", "3"]
        self.app._start_agent(self.a1)
        for _ in range(3):
            self.app._enqueue_agent()
        self.app.history_forced = ("ws1", "a1")
        self.app.focus = "terminal"
        labels = lambda: [i["label"] for i in self.app.queue[self.a1["id"]]]
        self.app._click_queue(0)
        self.app._handle_key(curses.KEY_NPAGE)
        self.assertEqual(labels(), ["T=2", "T=1", "T=3"])
        self.app._handle_key(curses.KEY_NPAGE)
        self.app._handle_key(curses.KEY_NPAGE)     # déjà en bas
        self.assertEqual(labels(), ["T=2", "T=3", "T=1"])
        self.app._handle_key(curses.KEY_PPAGE)
        self.assertEqual(labels(), ["T=2", "T=1", "T=3"])
        # Rien n'est parti vers l'agent.
        self.assertTrue(self.session().is_running())

    def test_sans_selection_les_touches_ne_font_rien(self):
        self.valeurs = ["5", "1"]
        self.app._start_agent(self.a1)
        self.app._enqueue_agent()
        self.app.history_forced = ("ws1", "a1")
        self.app.focus = "terminal"
        self.app._handle_key(curses.KEY_DC)
        self.assertEqual(len(self.app.queue[self.a1["id"]]), 1)

    def test_titre_du_terminal(self):
        self.valeurs = ["5", "1"]
        self.app._start_agent(self.a1)
        self.app._enqueue_agent()
        self.app.stdscr.calls = []
        self.app._draw()
        self.assertTrue(any("1 EN ATTENTE" in c[2]
                            for c in self.app.stdscr.calls))

    def test_suppression_de_l_agent_vide_sa_file(self):
        self.valeurs = ["5", "1"]
        self.app._start_agent(self.a1)
        self.app._enqueue_agent()
        self.app._delete_agent()
        self.assertEqual(self.app.queue, {})

    def test_renommage_garde_la_file(self):
        self.valeurs = ["5", "1"]
        self.app._start_agent(self.a1)
        self.app._enqueue_agent()
        self.store.update_agent("ws1", "a1", "b1", self.a1["command"],
                                args=self.a1["args"])
        self.assertEqual(len(self.app._queue_items(self.ws)), 1)


if __name__ == "__main__":
    unittest.main()
