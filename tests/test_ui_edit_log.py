"""[o] : le journal sélectionné s'ouvre dans $EDITOR."""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

from pdterm.session import launch_log_dir  # noqa: E402
from pdterm.store import Store  # noqa: E402
from pdterm.ui import App  # noqa: E402


class TestEditerJournal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        ws = self.store.get("ws1")
        agent_id = ws["agents"][0]["id"]
        folder = launch_log_dir(ws["id"], agent_id)
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "20260101-010000-1.log")
        open(self.path, "w").close()
        self.app.launch_sel = (agent_id, os.path.basename(self.path))
        self.lancees = []
        self.app._run_outside_curses = self.lancees.append

    def test_o_ouvre_le_journal(self):
        with mock.patch.dict(os.environ, {"EDITOR": "vim -R"}):
            for focus in ("agents", "terminal"):
                self.app.focus = focus
                self.app._handle_key("o")
        self.assertEqual(self.lancees, [["vim", "-R", self.path]] * 2)

    def test_sans_editor(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.app._edit_launch_log()
        self.assertEqual(self.lancees, [])
        self.assertIn("EDITOR", self.app.message)


if __name__ == "__main__":
    unittest.main()
