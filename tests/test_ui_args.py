"""Arguments demandés au lancement d'un agent.

Les réglages d'un agent peuvent définir des arguments (étiquettes
séparées par des espaces) réclamés à chaque lancement manuel dans un
dialogue ; la commande effective est la commande des réglages suivie
des valeurs saisies. Les démarrages planifiés réutilisent les
dernières valeurs, sans dialogue.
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

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class TestArgumentsAgent(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "echo", args="modèle température")
        self.store.add_agent("ws1", "a2", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"

    def test_arguments_persistes(self):
        # La définition survit à un rechargement du store.
        reloaded = Store(os.path.join(self.dir, "config.json"))
        a = reloaded.get("ws1")["agents"][0]
        self.assertEqual(a["args"], "modèle température")
        # Un agent sans arguments reste sans.
        b = reloaded.get("ws1")["agents"][1]
        self.assertIsNone(b["args"])

    def test_mise_a_jour_des_arguments(self):
        self.store.update_agent("ws1", "a1", "a1", "echo",
                                args="seul argument")
        a = self.store.get("ws1")["agents"][0]
        self.assertEqual(a["args"], "seul argument")
        self.store.update_agent("ws1", "a1", "a1", "echo")
        self.assertIsNone(self.store.get("ws1")["agents"][0]["args"])

    def test_commande_sans_arguments_definis(self):
        ws = self.store.get("ws1")
        a2 = ws["agents"][1]
        self.assertEqual(self.app._agent_command(ws, a2), "true")

    def test_commande_planifiee_avec_dernieres_valeurs(self):
        ws = self.store.get("ws1")
        a1 = ws["agents"][0]
        # Aucune valeur saisie : la commande part sans arguments.
        self.assertEqual(self.app._agent_command(ws, a1), "echo")
        self.app.args_values[("ws1", "a1")] = {
            "modèle": "gpt", "température": "0.2"}
        self.assertEqual(self.app._agent_command(ws, a1),
                         "echo gpt 0.2")

    def test_dialogue_construit_la_commande(self):
        # Le validate du dialogue exige chaque argument et renvoie la
        # commande complète ; les valeurs sont retenues pour la
        # prochaine fois.
        ws = self.store.get("ws1")
        a1 = ws["agents"][0]
        spec = (a1.get("args") or "").split()
        self.assertEqual(spec, ["modèle", "température"])
        # Simulation : _ask_agent_args sans interface → on reproduit
        # son contrat via son validate interne en appelant le dialogue
        # mocké.
        self.app._form = (
            lambda title, labels, initials, validate:
            validate([[v, 0] for v in ("gpt", "0.2")])[1])
        command = self.app._ask_agent_args(ws, a1, spec)
        self.assertEqual(command, "echo gpt 0.2")
        self.assertEqual(self.app.args_values[("ws1", "a1")],
                         {"modèle": "gpt", "température": "0.2"})

    def test_dialogue_annule_ne_lance_pas(self):
        ws = self.store.get("ws1")
        a1 = ws["agents"][0]
        self.app._form = lambda *a, **k: None
        self.assertIsNone(self.app._ask_agent_args(ws, a1, ["modèle"]))

    def test_lancement_avec_arguments(self):
        # _spawn_session honore la commande passée, pas celle des
        # réglages : le vrai processus reçoit les arguments.
        class Ecran:
            def getmaxyx(self):
                return (40, 120)

        self.app.stdscr = Ecran()
        ws = self.store.get("ws1")
        a1 = ws["agents"][0]
        self.assertTrue(self.app._spawn_session(
            ws, a1, command="echo gpt 0.2"))
        key = ("ws1", "a1")
        self.assertIn(key, self.app.sessions)
        self.assertEqual(self.app.sessions[key].command, "echo gpt 0.2")
        self.app.sessions[key].kill()


if __name__ == "__main__":
    unittest.main()
