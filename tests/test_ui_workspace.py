"""Création d'un espace : formulaire à deux champs, collage sûr.

L'ancienne invite mono-champ validait dès qu'un retour à la ligne
entrait — un chemin copié avec sa fin de ligne fermait donc la boîte
avant la saisie du nom. Comme les réglages d'agent, la création passe
par le formulaire générique, dont la gestion du collage retire les
caractères de contrôle.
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
from pdterm.ui import App, _paste_text  # noqa: E402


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


class TestCreationEspace(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.scr = EcranFactice()
        self.app.stdscr = self.scr

    def test_collage_sans_fin_de_ligne(self):
        # Le texte collé est débarrassé de ses caractères de contrôle :
        # un chemin copié avec sa fin de ligne ne valide plus la boîte.
        self.assertEqual(_paste_text("/tmp/projet\n"), "/tmp/projet")
        self.assertEqual(_paste_text("/tmp/a\tb"), "/tmp/a b")

    def test_formulaire_nom_et_dossier(self):
        # Un seul formulaire, deux champs, comme les réglages d'agent.
        vus = {}

        def faux_form(titre, labels, valeurs, validate):
            vus["labels"] = list(labels)
            vus["titre"] = titre
            return ("ws1", self.dir)

        self.app._form = faux_form
        self.app._add_workspace()
        self.assertEqual(vus["labels"], ["Nom", "Dossier"])
        self.assertIn("Nouvel espace", vus["titre"])
        self.assertIn(self.store.names(), [["ws1"]])
        self.assertEqual(self.app.selected_ws, "ws1")
        self.assertEqual(self.app.focus, "agents")

    def test_titre_obligatoire_premier_espace(self):
        def faux_form(titre, labels, valeurs, validate):
            vus = titre
            raise Arret(vus)

        class Arret(Exception):
            pass

        self.app._form = faux_form
        with self.assertRaises(Arret) as ctx:
            self.app._add_workspace(initial=True)
        self.assertIn("obligatoire pour commencer", str(ctx.exception))

    def test_validation_refuse_nom_doublon_et_dossier_absent(self):
        # Le validate du formulaire est exercé directement en capturant
        # la fermeture passée à _form.
        self.store.add_workspace("ws1", self.dir)
        err = {}

        def capteur(titre, labels, valeurs, validate):
            err["doublon"], _ = validate([["ws1"], [self.dir]])
            err["absent"], _ = validate([["ws2"], [self.dir + "/nul"]])
            err["vide"], _ = validate([[""], [self.dir]])
            err["ok"], err["res"] = validate([["ws2"], [self.dir]])
            return None

        self.app._form = capteur
        self.app._add_workspace()
        self.assertIn("existe déjà", err["doublon"])
        self.assertIn("introuvable", err["absent"])
        self.assertIn("requis", err["vide"])
        self.assertIsNone(err["ok"])
        self.assertEqual(err["res"], ("ws2", self.dir))


if __name__ == "__main__":
    unittest.main()
