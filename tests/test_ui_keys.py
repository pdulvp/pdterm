"""Tests de la table des séquences d'échappement de l'interface."""

import curses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.store import Store  # noqa: E402
from pdterm.ui import (ESCAPE_KEYS, App, _fmt_hm, _parse_hm,  # noqa: E402
                       _strip_ansi)


class TestEscapeKeys(unittest.TestCase):
    def test_forme_normale_et_application(self):
        """Chaque flèche existe en mode normal (\E[A) et application (\EOA)."""
        couples = [
            ("A", curses.KEY_UP),
            ("B", curses.KEY_DOWN),
            ("C", curses.KEY_RIGHT),
            ("D", curses.KEY_LEFT),
        ]
        for lettre, code in couples:
            self.assertEqual(ESCAPE_KEYS["\x1b[" + lettre], code)
            self.assertEqual(ESCAPE_KEYS["\x1bO" + lettre], code)

    def test_maj_tab_et_touches_diverses(self):
        self.assertEqual(ESCAPE_KEYS["\x1b[Z"], curses.KEY_BTAB)
        self.assertEqual(ESCAPE_KEYS["\x1b[H"], curses.KEY_HOME)
        self.assertEqual(ESCAPE_KEYS["\x1b[F"], curses.KEY_END)
        self.assertEqual(ESCAPE_KEYS["\x1b[3~"], curses.KEY_DC)
        self.assertEqual(ESCAPE_KEYS["\x1b[5~"], curses.KEY_PPAGE)
        self.assertEqual(ESCAPE_KEYS["\x1b[6~"], curses.KEY_NPAGE)

    def test_sequence_inconnue_absente(self):
        """Une séquence inconnue ne doit pas être traduite (transmise au PTY)."""
        self.assertNotIn("\x1b[99~", ESCAPE_KEYS)
        self.assertNotIn("\x1bX", ESCAPE_KEYS)


class TestDeplacementPageUpDown(unittest.TestCase):
    """PageUp / PageDown déplacent le workspace ou l'agent sélectionné."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        for name in ("a", "b", "c"):
            self.store.add_workspace(name, self.dir)
        for name in ("a1", "a2", "a3"):
            self.store.add_agent("a", name, name)
        self.app = App(None, self.store)

    def test_pageup_pagedown_deplace_workspace(self):
        self.app._select_ws("c")
        self.app._key_workspaces(curses.KEY_PPAGE)
        self.assertEqual(self.store.names(), ["a", "c", "b"])
        self.assertEqual(self.app.ws_cursor, 1)
        self.app._key_workspaces(curses.KEY_NPAGE)
        self.assertEqual(self.store.names(), ["a", "b", "c"])
        self.assertEqual(self.app.ws_cursor, 2)

    def test_pageup_pagedown_bornes_workspace(self):
        self.app._select_ws("a")
        self.app._key_workspaces(curses.KEY_PPAGE)
        self.assertEqual(self.store.names(), ["a", "b", "c"])
        self.assertEqual(self.app.ws_cursor, 0)

    def test_pageup_pagedown_deplace_agent(self):
        self.app._select_ws("a")
        self.app.agent_cursor = 2
        self.app._key_agents(curses.KEY_PPAGE)
        self.assertEqual([a["name"] for a in self.store.get("a")["agents"]],
                         ["a1", "a3", "a2"])
        self.assertEqual(self.app.agent_cursor, 1)
        self.app._key_agents(curses.KEY_NPAGE)
        self.assertEqual([a["name"] for a in self.store.get("a")["agents"]],
                         ["a1", "a2", "a3"])
        self.assertEqual(self.app.agent_cursor, 2)

    def test_pageup_pagedown_bornes_agent(self):
        self.app._select_ws("a")
        self.app.agent_cursor = 0
        self.app._key_agents(curses.KEY_PPAGE)
        self.assertEqual([a["name"] for a in self.store.get("a")["agents"]],
                         ["a1", "a2", "a3"])
        self.assertEqual(self.app.agent_cursor, 0)

    def test_pageup_premier_agent_va_fin_espace_precedent(self):
        self.store.add_agent("b", "b1", "b1")
        self.app._select_ws("b")
        self.app.agent_cursor = 0
        self.app._key_agents(curses.KEY_PPAGE)
        self.assertEqual(self.app.selected_ws, "a")
        self.assertEqual([a["name"] for a in self.store.get("a")["agents"]],
                         ["a1", "a2", "a3", "b1"])
        self.assertEqual(self.app.selected_agent, "b1")
        self.assertEqual(self.app.agent_cursor, 3)

    def test_pagedown_dernier_agent_va_debut_espace_suivant(self):
        self.store.remove_agent("a", "a3")
        self.app._select_ws("a")
        self.app.agent_cursor = 1
        self.app.selected_agent = "a2"
        self.app._key_agents(curses.KEY_NPAGE)
        self.assertEqual(self.app.selected_ws, "b")
        self.assertEqual([a["name"] for a in self.store.get("b")["agents"]],
                         ["a2"])
        self.assertEqual(self.app.selected_agent, "a2")
        self.assertEqual(self.app.agent_cursor, 0)

    def test_pageup_sans_espace_precedent_ne_rien_fait(self):
        self.app._select_ws("a")
        self.app.agent_cursor = 0
        self.app._key_agents(curses.KEY_PPAGE)
        self.assertEqual(self.app.selected_ws, "a")
        self.assertEqual([a["name"] for a in self.store.get("a")["agents"]],
                         ["a1", "a2", "a3"])
        self.assertEqual(self.app.agent_cursor, 0)

    def test_deplacement_refuse_si_agent_en_cours(self):
        """Un agent avec une session active ne change pas de workspace."""
        class SessionActive:
            def is_running(self):
                return True

        self.store.add_agent("b", "b1", "b1")
        self.app._select_ws("b")
        self.app.agent_cursor = 0
        self.app.sessions[("b", "b1")] = SessionActive()
        self.app._key_agents(curses.KEY_PPAGE)
        self.assertEqual(self.app.selected_ws, "b")
        self.assertEqual([a["name"] for a in self.store.get("b")["agents"]],
                         ["b1"])
        self.assertIn("en cours d'exécution", self.app.message)

    def test_deplacement_accepte_si_session_arretee(self):
        class SessionArrêtée:
            def is_running(self):
                return False

        self.store.add_agent("b", "b1", "b1")
        self.app._select_ws("b")
        self.app.agent_cursor = 0
        self.app.sessions[("b", "b1")] = SessionArrêtée()
        self.app._key_agents(curses.KEY_PPAGE)
        self.assertEqual(self.app.selected_ws, "a")
        self.assertEqual([a["name"] for a in self.store.get("a")["agents"]],
                         ["a1", "a2", "a3", "b1"])


class TestDurees(unittest.TestCase):
    def test_parse_hm(self):
        self.assertEqual(_parse_hm("1:30"), (90, None))
        self.assertEqual(_parse_hm("1h30"), (90, None))
        self.assertEqual(_parse_hm("1 30"), (90, None))
        self.assertEqual(_parse_hm("90"), (90, None))
        self.assertEqual(_parse_hm("0:10"), (10, None))
        self.assertIsNone(_parse_hm("abc")[0])
        self.assertIsNone(_parse_hm("1:2:3")[0])
        self.assertIsNone(_parse_hm("")[0])

    def test_fmt_hm(self):
        self.assertEqual(_fmt_hm(150), "2h30")
        self.assertEqual(_fmt_hm(45), "45 min")
        self.assertEqual(_fmt_hm(60), "1h00")

    def test_strip_ansi(self):
        text = _strip_ansi(
            "\x1b[31mrouge\x1b[0m \x1b]0;titre\x07suite\r\nfin\r")
        self.assertEqual(text, "rouge suite\nfin\n")


class TestPlanification(unittest.TestCase):
    """Le planificateur déclenche les agents à leur échéance."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("a", self.dir)
        self.store.add_agent("a", "a1", "a1")
        self.app = App(None, self.store)
        self.app._select_ws("a")
        self.app.selected_agent = "a1"
        self.lancees = []
        self.app._spawn_session = (
            lambda ws, agent, command=None:
            self.lancees.append((ws["name"], agent["name"])) or True)

    def test_echeance_declenche_le_demarrage(self):
        self.store.set_schedule("a", "a1", 0, 120)
        self.app.next_run[("a", "a1")] = 0  # échéance dépassée
        self.app._check_schedules()
        self.assertEqual(self.lancees, [("a", "a1")])
        self.assertGreater(self.app.next_run[("a", "a1")], 0)

    def test_premiere_echeance_maintenant_plus_intervalle(self):
        """Au démarrage, pas de rattrapage : maintenant + intervalle."""
        import time as time_mod
        self.store.set_schedule("a", "a1", 10, 120)
        self.app._check_schedules()
        attendu = time_mod.time() + 120 * 60
        self.assertAlmostEqual(self.app.next_run[("a", "a1")], attendu,
                               delta=5)
        self.assertEqual(self.lancees, [])

    def test_agent_sans_planification_ignore(self):
        self.app._check_schedules()
        self.assertEqual(self.lancees, [])
        self.assertEqual(self.app.next_run, {})

class TestCollage(unittest.TestCase):
    """Collage du presse-papiers : filtre du texte et événements."""

    def test_texte_colle_filtre(self):
        """Contrôles retirés : coller ne valide, n'annule ni n'exécute."""
        from pdterm.ui import _paste_text
        self.assertEqual(_paste_text("vibe --flag\r\n"), "vibe --flag")
        self.assertEqual(_paste_text("A\tB"), "A B")
        self.assertEqual(_paste_text("a\x1b[201~b"), "ab")
        self.assertEqual(_paste_text("\x03x"), "x")

    def test_texte_vide_apres_filtre(self):
        from pdterm.ui import _paste_text
        self.assertEqual(_paste_text("\r\n\x1b"), "")

    def test_collage_hors_terminal_sans_effet(self):
        """Un collage reçu hors focus terminal ne lève pas d'erreur."""
        dir_tmp = tempfile.mkdtemp()
        store = Store(os.path.join(dir_tmp, "config.json"))
        store.add_workspace("a", dir_tmp)
        app = App(None, store)
        app.focus = "terminal"
        app._handle_paste("texte\nmultiligne")


if __name__ == "__main__":
    unittest.main()
