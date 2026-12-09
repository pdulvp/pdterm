"""Arguments demandés au lancement d'un agent.

Les réglages d'un agent peuvent définir des arguments (étiquettes
séparées par des espaces) réclamés à chaque lancement manuel dans un
dialogue ; la commande effective est la commande des réglages suivie
des valeurs saisies. Les démarrages planifiés réutilisent les
dernières valeurs, sans dialogue.

Un argument « NOM » ou « NOM=défaut » cité dans la commande par $NOM ou
${NOM} y est remplacé en ligne, valeur avec espaces comprise ; seuls les
arguments non cités sont ajoutés à la fin.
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
from pdterm.ui import App, _apply_args, _parse_args_spec  # noqa: E402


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


class TestRemplacementEnLigne(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "bash -c '$TOTO'; echo $TITI",
                             args="TOTO=2 TITI=3")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")

    def test_analyse_definition(self):
        self.assertEqual(_parse_args_spec('TOTO=2 TITI CMD="ls -la" V='),
                         ([("TOTO", "2"), ("TITI", None),
                           ("CMD", "ls -la"), ("V", "")], None))
        self.assertIsNotNone(_parse_args_spec('CMD="ls')[1])
        self.assertIsNotNone(_parse_args_spec("=2")[1])
        self.assertIsNotNone(_parse_args_spec("A-B=2")[1])
        self.assertIsNotNone(_parse_args_spec("A=1 A=2")[1])

    def test_remplacement(self):
        self.assertEqual(
            _apply_args("bash -c '$TOTO'; echo $TITI",
                        {"TOTO": "ls -la /tmp", "TITI": "a b"}),
            "bash -c 'ls -la /tmp'; echo a b")
        # ${NOM}, occurrences multiples, variables étrangères intactes,
        # nom plus long non confondu.
        self.assertEqual(
            _apply_args("x${N}y $N $NN $HOME", {"N": "1"}),
            "x1y 1 $NN $HOME")
        # Un argument non cité reste ajouté à la fin.
        self.assertEqual(_apply_args("run $A", {"A": "1", "B": "2"}),
                         "run 1 2")
        # Pas d'interprétation des antislashs de la valeur.
        self.assertEqual(_apply_args("e $A", {"A": r"\1 \\"}),
                         r"e \1 \\")

    def test_planifie_utilise_les_defauts(self):
        ws = self.store.get("ws1")
        a1 = ws["agents"][0]
        self.assertEqual(self.app._agent_command(ws, a1),
                         "bash -c '2'; echo 3")
        self.app.args_values[("ws1", "a1")] = {"TOTO": "echo hi there"}
        self.assertEqual(self.app._agent_command(ws, a1),
                         "bash -c 'echo hi there'; echo 3")

    def test_dialogue_valeurs_avec_espaces(self):
        ws = self.store.get("ws1")
        a1 = ws["agents"][0]
        seen = {}

        def form(title, labels, initials, validate):
            seen["labels"], seen["initials"] = labels, initials
            return validate([["ls -la"], ["deux mots"]])[1]

        self.app._form = form
        from pdterm.ui import _args_spec
        command = self.app._ask_agent_args(ws, a1, _args_spec(a1))
        self.assertEqual(seen["labels"], ["TOTO", "TITI"])
        self.assertEqual(seen["initials"], ["2", "3"])
        self.assertEqual(command, "bash -c 'ls -la'; echo deux mots")

    def test_defaut_vide_autorise(self):
        # Avec défaut (même vide) le champ peut rester vide ; sans
        # défaut il est requis.
        ws = self.store.get("ws1")
        a1 = ws["agents"][0]
        res = {}

        def form(t, l, i, validate):
            res["vide_b"] = validate([[""], [""]])
            res["ok"] = validate([[""], ["x"]])
            return None

        self.app._form = form
        self.assertIsNone(self.app._ask_agent_args(
            ws, a1, [("A", ""), ("B", None)]))
        self.assertEqual(res["vide_b"], ("« B » est requis", None))
        self.assertEqual(res["ok"], (None, ["", "x"]))

    def test_execution_reelle(self):
        import subprocess
        cmd = _apply_args("bash -c '$TOTO'; echo $TITI",
                          {"TOTO": "echo un deux", "TITI": "trois  quatre"})
        out = subprocess.run(cmd, shell=True, capture_output=True,
                             text=True).stdout
        self.assertEqual(out, "un deux\ntrois quatre\n")


if __name__ == "__main__":
    unittest.main()
