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

    def test_set_workspace_path(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        autre = os.path.join(self.dir, "autre")
        os.makedirs(autre)
        s.set_workspace_path("dev", autre)
        self.assertEqual(s.get("dev")["path"], os.path.abspath(autre))
        # Le chemin est normalisé comme à la création.
        s.set_workspace_path("dev", os.path.join(autre, "..", "autre"))
        self.assertEqual(s.get("dev")["path"], os.path.abspath(autre))

    def test_set_workspace_path_refuse_inexistant_et_vide(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        with self.assertRaises(ValueError):
            s.set_workspace_path("dev", os.path.join(self.dir, "inexistant"))
        with self.assertRaises(ValueError):
            s.set_workspace_path("dev", "")
        with self.assertRaises(ValueError):
            s.set_workspace_path("inconnu", self.dir)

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

    def test_agent_cwd_env_and_update(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        s.add_agent("dev", "vibe", "vibe", cwd="/tmp", env={"FOO": "bar"})
        s.update_agent("dev", "vibe", "opencode", "opencode",
                       cwd=None, env={"A": "1", "B": "2"})
        s2 = self.store()
        agents = s2.get("dev")["agents"]
        self.assertEqual(len(agents), 1)
        self.assertEqual(agents[0]["name"], "opencode")
        self.assertEqual(agents[0]["command"], "opencode")
        self.assertIsNone(agents[0]["cwd"])
        self.assertEqual(agents[0]["env"], {"A": "1", "B": "2"})

    def test_update_agent_rejects_duplicates(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        s.add_agent("dev", "vibe", "vibe")
        s.add_agent("dev", "shell", "bash")
        with self.assertRaises(ValueError):
            s.update_agent("dev", "shell", "vibe", "bash")
        # se renommer soi-même est autorisé
        s.update_agent("dev", "shell", "shell", "zsh")
        self.assertEqual(s.get("dev")["agents"][1]["command"], "zsh")

    def test_corrupt_file_is_set_aside(self):
        with open(self.path, "w") as f:
            f.write("{pas du json")
        s = self.store()
        self.assertEqual(s.names(), [])
        self.assertTrue(os.path.exists(self.path + ".corrupt"))

    def test_move_workspace_order_and_persistence(self):
        s = self.store()
        for name in ("a", "b", "c"):
            s.add_workspace(name, self.dir)
        s.move_workspace("c", -1)
        self.assertEqual(s.names(), ["a", "c", "b"])
        s.move_workspace("a", 1)
        self.assertEqual(s.names(), ["c", "a", "b"])
        s2 = self.store()  # rechargement depuis le disque
        self.assertEqual(s2.names(), ["c", "a", "b"])

    def test_move_workspace_bounds(self):
        """Aux bornes de la liste, le déplacement ne fait rien."""
        s = self.store()
        for name in ("a", "b"):
            s.add_workspace(name, self.dir)
        s.move_workspace("a", -1)
        self.assertEqual(s.names(), ["a", "b"])
        s.move_workspace("b", 1)
        self.assertEqual(s.names(), ["a", "b"])

    def test_move_agent_order_and_persistence(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        for name in ("a", "b", "c"):
            s.add_agent("dev", name, name)
        s.move_agent("dev", "c", -1)
        self.assertEqual([a["name"] for a in s.get("dev")["agents"]],
                         ["a", "c", "b"])
        s.move_agent("dev", "a", 1)
        self.assertEqual([a["name"] for a in s.get("dev")["agents"]],
                         ["c", "a", "b"])
        s2 = self.store()
        self.assertEqual([a["name"] for a in s2.get("dev")["agents"]],
                         ["c", "a", "b"])
        with self.assertRaises(ValueError):
            s.move_agent("dev", "inconnu", -1)
        with self.assertRaises(ValueError):
            s.move_agent("inconnu", "a", -1)

    def test_move_agent_to_other_workspace(self):
        s = self.store()
        for name in ("dev", "prod"):
            s.add_workspace(name, self.dir)
        for name in ("a", "b"):
            s.add_agent("dev", name, name)
        s.add_agent("prod", "c", "c")
        s.move_agent_to("dev", "b", "prod", 0)
        self.assertEqual([a["name"] for a in s.get("dev")["agents"]], ["a"])
        self.assertEqual([a["name"] for a in s.get("prod")["agents"]],
                         ["b", "c"])
        s2 = self.store()  # rechargement depuis le disque
        self.assertEqual([a["name"] for a in s2.get("prod")["agents"]],
                         ["b", "c"])
        with self.assertRaises(ValueError):
            s.move_agent_to("dev", "a", "dev", 0)
        with self.assertRaises(ValueError):
            s.move_agent_to("dev", "a", "inconnu", 0)
        with self.assertRaises(ValueError):
            s.move_agent_to("dev", "inconnu", "prod", 0)

    def test_schedule_crud_and_persistence(self):
        s = self.store()
        s.add_workspace("dev", self.dir)
        s.add_agent("dev", "vibe", "vibe")
        self.assertIsNone(s.get("dev")["agents"][0]["schedule"])
        s.set_schedule("dev", "vibe", 10, 120)
        self.assertEqual(s.get("dev")["agents"][0]["schedule"],
                         {"first": 10, "every": 120})
        s2 = self.store()  # rechargement depuis le disque
        self.assertEqual(s2.get("dev")["agents"][0]["schedule"],
                         {"first": 10, "every": 120})
        s.clear_schedule("dev", "vibe")
        self.assertIsNone(s.get("dev")["agents"][0]["schedule"])
        with self.assertRaises(ValueError):
            s.set_schedule("dev", "vibe", 0, 0)
        with self.assertRaises(ValueError):
            s.set_schedule("dev", "inconnu", 0, 60)

    def test_schedule_absent_dans_ancienne_config(self):
        """Une config écrite avant les planifications se charge sans eux."""
        with open(self.path, "w") as f:
            f.write('{"workspaces": [{"name": "dev", "path": "%s", '
                    '"agents": [{"name": "vibe", "command": "vibe"}]}]}'
                    % self.dir)
        s = self.store()
        self.assertIsNone(s.get("dev")["agents"][0]["schedule"])

    def test_ids_attribues_et_uniques(self):
        s = self.store()
        s.add_workspace("a", self.dir)
        s.add_workspace("b", self.dir)
        s.add_agent("a", "x", "echo")
        s.add_agent("a", "y", "echo")
        ids = [s.get("a")["id"], s.get("b")["id"],
               s.get("a")["agents"][0]["id"], s.get("a")["agents"][1]["id"]]
        for i in ids:
            self.assertTrue(i)
        self.assertEqual(len(set(ids)), 4)

    def test_ids_stables_au_renommage(self):
        """Journaux et notifications se raccrochent à l'identifiant : un
        renommage d'espace ou d'agent ne doit pas le changer."""
        s = self.store()
        s.add_workspace("dev", self.dir)
        s.add_agent("dev", "build", "echo ok")
        ws_id = s.get("dev")["id"]
        ag_id = s.get("dev")["agents"][0]["id"]
        s.rename_workspace("dev", "prod")
        s.update_agent("prod", "build", "ci", "echo ok")
        self.assertEqual(s.get("prod")["id"], ws_id)
        self.assertEqual(s.get("prod")["agents"][0]["id"], ag_id)

    def test_migration_ancienne_config_sans_ids(self):
        """Une config écrite avant les identifiants en reçoit, posés
        tout de suite sur disque pour rester stables ensuite."""
        with open(self.path, "w") as f:
            f.write('{"workspaces": [{"name": "dev", "path": "%s", '
                    '"agents": [{"name": "vibe", "command": "vibe"}]}]}'
                    % self.dir)
        s = self.store()
        ws_id = s.get("dev")["id"]
        ag_id = s.get("dev")["agents"][0]["id"]
        self.assertTrue(ws_id and ag_id)
        s2 = self.store()  # les identifiants ont été persistés
        self.assertEqual(s2.get("dev")["id"], ws_id)
        self.assertEqual(s2.get("dev")["agents"][0]["id"], ag_id)


if __name__ == "__main__":
    unittest.main()
