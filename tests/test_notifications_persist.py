"""Notifications : persistance, sélection et suppression."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

import curses  # noqa: E402

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.notify import NotificationHub  # noqa: E402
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


class TestHubPersistant(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "sub", "n.json")

    def test_survit_au_redemarrage(self):
        h = NotificationHub(path=self.path)
        h.add("a", "ok", "un", timestamp=1.0)
        h.add("a", "warning", "deux", timestamp=2.0)
        h2 = NotificationHub(path=self.path)
        self.assertEqual(h2.for_agent("a"),
                         [(2.0, "WARNING", "deux"), (1.0, "OK", "un")])

    def test_chargement_sans_popup(self):
        NotificationHub(path=self.path).add("a", "ok", "x")
        recus = []
        NotificationHub(path=self.path, on_add=lambda *a: recus.append(a))
        self.assertEqual(recus, [])

    def test_limite_50_par_agent(self):
        h = NotificationHub(path=self.path)
        for i in range(60):
            h.add("a", "ok", "m%d" % i, timestamp=float(i))
        h.add("b", "ok", "autre")
        h2 = NotificationHub(path=self.path)
        self.assertEqual(len(h2.for_agent("a")), 50)
        self.assertEqual(h2.for_agent("a")[0][2], "m59")
        self.assertEqual(len(h2.for_agent("b")), 1)

    def test_fichier_trop_gros_est_borne_au_chargement(self):
        os.makedirs(os.path.dirname(self.path))
        rows = [[float(i), "OK", "m"] for i in range(80)]
        with open(self.path, "w") as f:
            json.dump({"a": rows}, f)
        self.assertEqual(len(NotificationHub(path=self.path).for_agent("a")),
                         50)

    def test_fichier_illisible(self):
        os.makedirs(os.path.dirname(self.path))
        for contenu in ("pas du json", "[1, 2]", '{"a": [[1]]}'):
            with open(self.path, "w") as f:
                f.write(contenu)
            self.assertEqual(NotificationHub(path=self.path).for_agent("a"),
                             [])

    def test_suppression_persistee(self):
        h = NotificationHub(path=self.path)
        h.add("a", "ok", "un", timestamp=1.0)
        h.add("a", "ok", "deux", timestamp=2.0)
        self.assertTrue(h.remove("a", 1.0, "OK", "un"))
        self.assertFalse(h.remove("a", 1.0, "OK", "un"))
        self.assertEqual(NotificationHub(path=self.path).for_agent("a"),
                         [(2.0, "OK", "deux")])

    def test_prune(self):
        h = NotificationHub(path=self.path)
        h.add("a", "ok", "x")
        h.add("b", "ok", "y")
        h.prune({"a"})
        h2 = NotificationHub(path=self.path)
        self.assertEqual(h2.for_agent("b"), [])
        self.assertEqual(len(h2.for_agent("a")), 1)

    def test_sans_chemin_rien_n_est_ecrit(self):
        h = NotificationHub()
        h.add("a", "ok", "x")
        self.assertTrue(h.remove("a", h.for_agent("a")[0][0], "OK", "x"))


class TestSelectionUI(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.store.add_agent("ws1", "a2", "true")
        self.a1, self.a2 = self.store.get("ws1")["agents"]
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Ecran()
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        for i in range(3):
            self.app.notifications.add(self.a1["id"], "ok", "m%d" % i,
                                       timestamp=10.0 + i)

    def _items(self):
        return self.app._current_notification_items()

    def test_clic_selectionne(self):
        self.app.queue_sel = object()
        self.app._click_notification(1)
        self.assertEqual(self.app.notif_sel,
                         (self.a1["id"], 11.0, "OK", "m1"))
        self.assertIsNone(self.app.queue_sel)
        self.assertEqual(self.app.focus, "terminal")
        self.app._click_notification(9)
        self.assertIsNone(self.app.notif_sel)

    def test_suppr_efface_et_selectionne_la_suivante(self):
        self.app._click_notification(1)      # m1 (plus récent d'abord)
        self.app.focus = "terminal"
        self.app._handle_key(curses.KEY_DC)
        self.assertEqual([m for _, _, m, _, _ in self._items()],
                         ["m2", "m0"])
        self.assertEqual(self.app.notif_sel[3], "m0")
        self.app._handle_key(curses.KEY_DC)
        self.app._handle_key(curses.KEY_DC)
        self.assertEqual(self._items(), [])
        self.assertIsNone(self.app.notif_sel)

    def test_suppr_persiste(self):
        self.app._click_notification(0)
        self.app._handle_key(curses.KEY_DC)
        h2 = NotificationHub(path=self.app.notifications.path)
        self.assertEqual(len(h2.for_agent(self.a1["id"])), 2)

    def test_suppr_sans_selection_ne_touche_pas_aux_notifications(self):
        self.app.focus = "terminal"
        with mock.patch.object(self.app, "_delete_launch_log"):
            self.app._handle_key(curses.KEY_DC)
        self.assertEqual(len(self._items()), 3)

    def test_vue_espace(self):
        self.app.notifications.add(self.a2["id"], "ok", "b", timestamp=99.0)
        self.app.selected_agent = None
        items = self._items()
        self.assertEqual(items[0][3:], ("a2", self.a2["id"]))
        self.app.notif_sel = (self.a2["id"], 99.0, "OK", "b")
        self.app._delete_notification()
        self.assertEqual(len(self._items()), 3)

    def test_dessin_marque_la_ligne(self):
        lignes = []
        self.app.stdscr = mock.Mock()
        self.app.stdscr.getmaxyx.return_value = (30, 120)
        self.app._click_notification(0)
        with mock.patch.object(self.app, "_safe_addstr",
                               lambda s, y, x, t, *a: lignes.append(t)):
            self.app._draw_notifications((0, 0, 60, 10), self.a1)
        self.assertTrue(any(l.startswith("\u203a") and "m2" in l
                            for l in lignes))


if __name__ == "__main__":
    unittest.main()
