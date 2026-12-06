"""Copie du chemin du journal sélectionné ([c]).

[c] dans la vue historique met le chemin réel du fichier journal
(sous ~/.local/state/pdterm/logs/…) dans le presse-papiers interne et
l'envoie au presse-papiers système via OSC 52, avec un message de
confirmation dans la barre d'état.
"""

import base64
import curses
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

# Pas d'écran curses réel sous le harnais : couples neutralisés.
curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.session import launch_log_dir  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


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


class TestCopieCheminJournal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        ws = self.store.get("ws1")
        d = launch_log_dir(ws["id"], ws["agents"][0]["id"])
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "20260101-010000-1.log"), "w") as f:
            f.write("ligne\n")
        with open(os.path.join(d, "20260101-010000-1.log.exit"), "w") as f:
            f.write("0\n")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app._select_ws("ws1")
        self.app.selected_agent = ws["agents"][0]["name"]
        self.scr = EcranFactice()
        self.app.stdscr = self.scr
        self.app._draw()
        self.chemin = os.path.join(
            d, "20260101-010000-1.log")
        # Environnement graphique neutralisé : les tests ne doivent pas
        # écrire dans le vrai presse-papiers de la machine.
        self._env = {}
        for var in ("DISPLAY", "WAYLAND_DISPLAY"):
            self._env[var] = os.environ.pop(var, None)

    def tearDown(self):
        for var, val in self._env.items():
            if val is not None:
                os.environ[var] = val

    def test_copie_interne_et_message(self):
        self.app.focus = "workspaces"
        self.app._handle_key("c")
        self.assertEqual(self.app.clipboard, self.chemin)
        self.assertIn("chemin du journal copié", self.app.message)
        # Le chemin complet est dans le popup, pas dans la barre.
        self.assertEqual(self.app.info_popup[1], self.chemin)

    def test_osc52_recu_par_le_terminal(self):
        self.app.focus = "workspaces"
        with mock.patch("os.write") as wr:
            self.app._handle_key("c")
        payloads = [a.args[1] for a in wr.call_args_list]
        attendu = ("\x1b]52;c;%s\x07" % base64.b64encode(
            self.chemin.encode()).decode("ascii")).encode("ascii")
        self.assertIn(attendu, payloads)
        # Le popup annonce la copie et montre le chemin complet.
        self.assertIsNotNone(self.app.info_popup)
        self.assertEqual(self.app.info_popup[1], self.chemin)

    def test_c_depuis_le_focus_terminal(self):
        # Agent arrêté, focus terminal : [c] copie aussi.
        self.app.focus = "terminal"
        self.app._handle_key("c")
        self.assertEqual(self.app.clipboard, self.chemin)

    def test_sans_lancement_pas_de_copie(self):
        # Aucun lancement : [c] ne remplace pas le presse-papiers.
        self.app.clipboard = "précédent"
        self.app.launch_sel = None
        self.app.focus = "workspaces"
        self.app._handle_key("c")
        self.assertEqual(self.app.clipboard, "précédent")


class TestFallbackPressePapiers(unittest.TestCase):
    """OSC 52 ignoré par le terminal : repli sur les outils natifs."""

    def setUp(self):
        self.app = object.__new__(App)
        self._env = {}
        for var in ("DISPLAY", "WAYLAND_DISPLAY"):
            self._env[var] = os.environ.pop(var, None)

    def tearDown(self):
        for var, val in self._env.items():
            if val is not None:
                os.environ[var] = val

    def test_commandes_candidates_selon_environnement(self):
        # Wayland : wl-copy seul ; X11 : xclip puis xsel ; ni l'un ni
        # l'autre : rien, la séquence OSC 52 reste la seule tentative.
        bin_dir = tempfile.mkdtemp()
        for name in ("wl-copy", "xclip", "xsel"):
            p = os.path.join(bin_dir, name)
            with open(p, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(p, 0o755)
        ancien = os.environ.get("PATH")
        os.environ["PATH"] = bin_dir
        try:
            os.environ["WAYLAND_DISPLAY"] = "wayland-0"
            self.assertEqual([os.path.basename(c[0])
                              for c in App._clipboard_commands()],
                             ["wl-copy"])
            del os.environ["WAYLAND_DISPLAY"]
            os.environ["DISPLAY"] = ":0"
            self.assertEqual([os.path.basename(c[0])
                              for c in App._clipboard_commands()],
                             ["xclip", "xsel"])
            os.environ.pop("DISPLAY")
            self.assertEqual(App._clipboard_commands(), [])
        finally:
            if ancien is not None:
                os.environ["PATH"] = ancien

    def test_outil_natif_recoit_le_texte(self):
        # L'outil disponible reçoit le texte sur son entrée standard.
        bin_dir = tempfile.mkdtemp()
        recu = os.path.join(bin_dir, "recu.txt")
        stub = os.path.join(bin_dir, "wl-copy")
        with open(stub, "w") as f:
            # /bin/cat en absolu : le PATH du test ne contient que le
            # dossier des outils factices.
            f.write("#!/bin/sh\nexec /bin/cat > %s\n" % recu)
        os.chmod(stub, 0o755)
        ancien = os.environ.get("PATH")
        os.environ["PATH"] = bin_dir
        os.environ["WAYLAND_DISPLAY"] = "wayland-0"
        try:
            self.app._copy_system_clipboard("/chemin/journal.log")
        finally:
            if ancien is not None:
                os.environ["PATH"] = ancien
            del os.environ["WAYLAND_DISPLAY"]
        with open(recu) as f:
            self.assertEqual(f.read(), "/chemin/journal.log")

    def test_absence_outil_est_silencieuse(self):
        # Ni OSC 52 honoré, ni outil présent : aucun crash, la copie
        # interne reste en place.
        self.app._copy_system_clipboard("/chemin/journal.log")


if __name__ == "__main__":
    unittest.main()
