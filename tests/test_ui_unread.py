"""◆ : nouvelles notifications des agents et de leurs espaces."""

import os
import sys
import tempfile
import time
import unittest
from urllib.request import urlopen

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

from pdterm.notify import start_notify_server  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class TestNonLues(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        for ws in ("ws1", "ws2"):
            self.store.add_workspace(ws, self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.store.add_agent("ws2", "b1", "true")
        self.store.add_agent("ws2", "b2", "true")
        self.app = App(None, self.store)
        self.app._select_ws("ws1")
        self.b1 = self.store.get("ws2")["agents"][0]

    def marks(self):
        self.app._update_unread()
        ws = [self.app._ws_marker(n) for n in ("ws1", "ws2")]
        self.app._update_unread()
        return ws

    def agent_mark(self, ws, name):
        saved = self.app.selected_ws
        self.app.selected_ws = ws      # sans redessin : lecture seule
        try:
            return self.app._agent_marker(name)
        finally:
            self.app.selected_ws = saved

    def test_recue_par_http_puis_effacee(self):
        server, port = start_notify_server(self.app.notifications, 47470)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        urlopen("http://127.0.0.1:%d/?agent=%s&status=OK"
                % (port, self.b1["id"])).read()
        for _ in range(100):
            if self.app.new_notifications:
                break
            time.sleep(0.01)
        self.assertEqual(self.marks(), ["", "◆"])
        self.assertEqual(self.agent_mark("ws2", "b1"), "◆")
        self.assertEqual(self.agent_mark("ws2", "b2"), "")
        # L'espace sélectionné : son signe part, celui de l'agent reste.
        self.app._select_ws("ws2")
        self.assertEqual(self.marks(), ["", ""])
        self.assertEqual(self.agent_mark("ws2", "b1"), "◆")
        self.app.selected_agent = "b1"
        self.app._update_unread()
        self.assertEqual(self.agent_mark("ws2", "b1"), "")

    def test_agent_selectionne_sans_signe(self):
        self.app._select_ws("ws2")
        self.app.selected_agent = "b1"
        self.app.notifications.add(self.b1["id"], "ok", "fini")
        self.app._update_unread()
        self.app._select_ws("ws1")
        self.assertEqual(self.marks(), ["", ""])
        self.assertEqual(self.agent_mark("ws2", "b1"), "")

    def test_avec_planification(self):
        self.b1["schedule"] = {"every": 30}
        self.app.notifications.add(self.b1["id"], "ok", "fini")
        self.app._update_unread()
        self.assertEqual(self.agent_mark("ws2", "b1"), "◷ ◆")


if __name__ == "__main__":
    unittest.main()
