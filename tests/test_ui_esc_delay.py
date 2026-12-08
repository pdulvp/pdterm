"""Délai d'Échap réglé au démarrage de l'interface."""

import curses
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class TestDelaiEchap(unittest.TestCase):

    def lancer(self, environ):
        tmp = tempfile.mkdtemp()
        app = App(mock.Mock(), Store(os.path.join(tmp, "config.json")))
        app._loop = lambda: None
        noms = ("raw", "noecho", "curs_set", "has_colors", "mousemask")
        patches = [mock.patch.object(curses, n, return_value=False,
                                     create=True) for n in noms]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(curses, "set_escdelay",
                               create=True) as regle, \
                mock.patch.dict(os.environ, environ, clear=True), \
                mock.patch("os.write"):
            app.run()
        return regle

    def test_delai_court_par_defaut(self):
        self.lancer({}).assert_called_once_with(50)

    def test_variable_utilisateur_respectee(self):
        self.lancer({"ESCDELAY": "200"}).assert_not_called()


if __name__ == "__main__":
    unittest.main()
