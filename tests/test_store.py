"""Tests du magasin de workspaces (pdterm.store)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.store import Store  # noqa: E402


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "config.json")

    def store(self):
        return Store(self.path)

    def test_add_and_persist_workspace(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        s2 = self.store()  # rechargement depuis le disque
        self.assertEqual(s2.names(), ["dev"])
        self.assertEqual(s2.get("dev")["path"], os.path.abspath(self.dir))

    def test_add_workspace_rejects_missing_dir(self):
        s = self.store()
        with self.assertRaises(ValueError):
            s.add_workspace("x", os.path.join(self.dir, "inexistant"))

    def test_add_workspace_rejects_duplicate(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        with self.assertRaises(ValueError):
            s.add_workspace("dev", self.dir)

    def test_rename_and_remove_workspace(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        s.rename_workspace("dev", "prod")
        self.assertEqual(s.names(), ["prod"])
        s.remove_workspace("prod")
        self.assertEqual(s.names(), [])
        with self.assertRaises(ValueError):
            s.remove_workspace("prod")

    def test_agents_crud_and_persistence(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        s.add_agent("dev", "vibe", "vibe")
        s.add_agent("dev", "shell", "bash")
        s2 = self.store()
        agents = s2.get("dev")["agents"]
        self.assertEqual([a["name"] for a in agents], ["vibe", "shell"])
        s.rename_agent("dev", "shell", "bash2")
        s.remove_agent("dev", "vibe")
        s3 = self.store()
        self.assertEqual([a["name"] for a in s3.get("dev")["agents"]], ["bash2"])

    def test_agent_duplicates_rejected(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        s.add_agent("dev", "vibe", "vibe")
        with self.assertRaises(ValueError):
            s.add_agent("dev", "vibe", "opencode")

    def test_corrupt_file_is_set_aside(self):
        with open(self.path, "w") as f:
            f.write("{pas du json")
        s = self.store()
        self.assertEqual(s.names(), [])
        self.assertTrue(os.path.exists(self.path + ".corrupt"))


if __name__ == "__main__":
    unittest.main()
