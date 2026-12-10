"""Persistance des workspaces et des agents dans un fichier JSON.

Un workspace est un nom, un identifiant stable et un dossier ; il porte
une liste d'agents, chaque agent étant un nom, un identifiant stable et
une ligne de commande. L'identifiant ne change jamais au renommage :
journaux de lancement et notifications se raccrochent à lui, si bien
que renommer un agent ou un espace ne perd aucun contenu.

Les agents sont persistés mais ne sont jamais démarrés automatiquement :
leur démarrage est une action explicite de l'utilisateur.

L'emplacement par défaut est ~/.config/pdterm/config.json, surchargeable
par la variable d'environnement PDTERM_CONFIG.
"""

import json
import os
import uuid


def _new_id():
    """Identifiant court, en hexadécimal, suffisant à l'échelle locale."""
    return uuid.uuid4().hex[:8]


def default_config_path():
    """Chemin du fichier de configuration, surchargeable par PDTERM_CONFIG."""
    p = os.environ.get("PDTERM_CONFIG")
    if p:
        return p
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "pdterm", "config.json")


class Store:
    """Liste des workspaces et de leurs agents, persistée en JSON."""

    def __init__(self, path=None):
        self.path = path or default_config_path()
        self.workspaces = []
        self._load()

    # -- chargement et sauvegarde -------------------------------------------

    def _load(self):
        migrated = False
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            # Un fichier corrompu ne doit pas empêcher de démarrer ; on le
            # met de côté pour qu'il reste inspectable.
            try:
                os.replace(self.path, self.path + ".corrupt")
            except OSError:
                pass
            return
        if isinstance(data, dict):
            for ws in data.get("workspaces", []):
                if not isinstance(ws, dict):
                    continue
                name = ws.get("name")
                path = ws.get("path")
                if not name or not path:
                    continue
                agents = []
                for a in ws.get("agents", []):
                    if isinstance(a, dict) and a.get("name") and a.get("command"):
                        agents.append({
                            "id": a.get("id") or self._unused_id(),
                            "name": a["name"],
                            "command": a["command"],
                            "cwd": a.get("cwd") or None,
                            "env": a.get("env") or None,
                            "args": a.get("args") or None,
                            "schedule": self._load_schedule(a.get("schedule")),
                        })
                        if not a.get("id"):
                            migrated = True
                self.workspaces.append(
                    {"id": ws.get("id") or self._unused_id(),
                     "name": name, "path": path, "agents": agents}
                )
                if not ws.get("id"):
                    migrated = True
        if migrated:
            # Migration d'un ancien fichier sans identifiants : posés
            # tout de suite pour rester stables d'un lancement à l'autre.
            self._save()

    def _unused_id(self):
        """Identifiant absent de tous les espaces et agents connus."""
        taken = {ws["id"] for ws in self.workspaces}
        for ws in self.workspaces:
            taken.update(a["id"] for a in ws["agents"])
        while True:
            i = _new_id()
            if i not in taken:
                return i

    def _save(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"workspaces": self.workspaces}, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, self.path)

    @staticmethod
    def _load_schedule(data):
        """Planification d'un agent : {first, every} en minutes, ou None."""
        if not isinstance(data, dict):
            return None
        first, every = data.get("first"), data.get("every")
        if not isinstance(first, int) or not isinstance(every, int):
            return None
        if first < 0 or every < 1:
            return None
        return {"first": first, "every": every}

    def set_schedule(self, ws_name, agent_name, first_min, every_min):
        """Planifie un agent : premier démarrage et intervalle, en minutes.

        Le premier démarrage est un délai depuis l'enregistrement ; la
        planification ne vaut que pdterm est lancé.
        """
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        if every_min < 1:
            raise ValueError("l'intervalle doit valoir au moins une minute")
        if first_min < 0:
            raise ValueError("le délai du premier démarrage est négatif")
        for a in ws["agents"]:
            if a["name"] == agent_name:
                a["schedule"] = {"first": first_min, "every": every_min}
                self._save()
                return
        raise ValueError("agent inconnu : %s" % agent_name)

    def clear_schedule(self, ws_name, agent_name):
        """Retire la planification d'un agent, s'il en a une."""
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        for a in ws["agents"]:
            if a["name"] == agent_name:
                a["schedule"] = None
                self._save()
                return
        raise ValueError("agent inconnu : %s" % agent_name)

    # -- accès ----------------------------------------------------------------

    def get(self, name):
        """Renvoie le workspace nommé, ou None."""
        for ws in self.workspaces:
            if ws["name"] == name:
                return ws
        return None

    def names(self):
        return [ws["name"] for ws in self.workspaces]

    # -- workspaces -----------------------------------------------------------

    def add_workspace(self, name, path):
        if not name:
            raise ValueError("le nom du workspace est vide")
        if not path:
            raise ValueError("le chemin du workspace est vide")
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(path):
            raise ValueError("dossier introuvable : %s" % path)
        if self.get(name):
            raise ValueError("un workspace nommé « %s » existe déjà" % name)
        self.workspaces.append(
            {"id": self._unused_id(), "name": name, "path": path,
             "agents": []})
        self._save()

    def remove_workspace(self, name):
        ws = self.get(name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % name)
        self.workspaces.remove(ws)
        self._save()

    def rename_workspace(self, old, new):
        if not new:
            raise ValueError("le nouveau nom est vide")
        if self.get(new):
            raise ValueError("un workspace nommé « %s » existe déjà" % new)
        ws = self.get(old)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % old)
        ws["name"] = new
        self._save()

    def set_workspace_path(self, name, path):
        """Change le dossier d'un espace, avec les contrôles de création.

        Le chemin est développé (~, variables via le shell non gérées ici,
        absolu) et doit exister : les agents sans dossier propre y sont
        lancés.
        """
        if not path:
            raise ValueError("le chemin du workspace est vide")
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(path):
            raise ValueError("dossier introuvable : %s" % path)
        ws = self.get(name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % name)
        ws["path"] = path
        self._save()

    def move_workspace(self, name, delta):
        """Déplace un workspace de delta positions (négatif = vers le haut)."""
        ws = self.get(name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % name)
        i = self.workspaces.index(ws)
        j = min(max(0, i + delta), len(self.workspaces) - 1)
        if j != i:
            self.workspaces.remove(ws)
            self.workspaces.insert(j, ws)
            self._save()

    def move_agent(self, ws_name, agent_name, delta):
        """Déplace un agent de delta positions (négatif = vers le haut)."""
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        for a in ws["agents"]:
            if a["name"] == agent_name:
                i = ws["agents"].index(a)
                j = min(max(0, i + delta), len(ws["agents"]) - 1)
                if j != i:
                    ws["agents"].remove(a)
                    ws["agents"].insert(j, a)
                    self._save()
                return
        raise ValueError("agent inconnu : %s" % agent_name)

    def move_agent_to(self, ws_name, agent_name, target_ws_name, index):
        """Déplace un agent vers un autre workspace, à l'indice donné."""
        if ws_name == target_ws_name:
            raise ValueError("le workspace cible est identique à l'origine")
        target = self.get(target_ws_name)
        if target is None:
            raise ValueError("workspace inconnu : %s" % target_ws_name)
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        for a in ws["agents"]:
            if a["name"] == agent_name:
                ws["agents"].remove(a)
                index = min(max(0, index), len(target["agents"]))
                target["agents"].insert(index, a)
                self._save()
                return
        raise ValueError("agent inconnu : %s" % agent_name)

    # -- agents ---------------------------------------------------------------

    def add_agent(self, ws_name, agent_name, command, cwd=None, env=None,
                  args=None):
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        if not agent_name:
            raise ValueError("le nom de l'agent est vide")
        if not command:
            raise ValueError("la commande de l'agent est vide")
        for a in ws["agents"]:
            if a["name"] == agent_name:
                raise ValueError("un agent nommé « %s » existe déjà" % agent_name)
        ws["agents"].append({
            "id": self._unused_id(),
            "name": agent_name,
            "command": command,
            "cwd": cwd or None,
            "env": env or None,
            "args": args or None,
            "schedule": None,
        })
        self._save()

    def duplicate_agent(self, ws_name, agent_name):
        """Copie un agent juste après l'original ; renvoie le nouveau nom.

        Commande, dossier, env et arguments sont copiés ; la copie reçoit
        un nouvel identifiant (journaux séparés) et aucune planification,
        pour ne pas doubler les lancements planifiés. Nom : « nom copie »,
        puis « nom copie 2 », « nom copie 3 »… jusqu'à un nom libre.
        """
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        for i, a in enumerate(ws["agents"]):
            if a["name"] == agent_name:
                break
        else:
            raise ValueError("agent inconnu : %s" % agent_name)
        taken = {x["name"] for x in ws["agents"]}
        new_name = "%s copie" % agent_name
        n = 2
        while new_name in taken:
            new_name = "%s copie %d" % (agent_name, n)
            n += 1
        env = a.get("env")
        ws["agents"].insert(i + 1, {
            "id": self._unused_id(),
            "name": new_name,
            "command": a["command"],
            "cwd": a.get("cwd") or None,
            "env": dict(env) if env else None,
            "args": a.get("args") or None,
            "schedule": None,
        })
        self._save()
        return new_name

    def update_agent(self, ws_name, old_name, new_name, command,
                     cwd=None, env=None, args=None):
        """Modifie nom, commande, dossier, env et arguments d'un agent."""
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        if not new_name:
            raise ValueError("le nom de l'agent est vide")
        if not command:
            raise ValueError("la commande de l'agent est vide")
        for a in ws["agents"]:
            if a["name"] == new_name and new_name != old_name:
                raise ValueError("un agent nommé « %s » existe déjà" % new_name)
        for a in ws["agents"]:
            if a["name"] == old_name:
                a["name"] = new_name
                a["command"] = command
                a["cwd"] = cwd or None
                a["env"] = env or None
                a["args"] = args or None
                self._save()
                return
        raise ValueError("agent inconnu : %s" % old_name)

    def remove_agent(self, ws_name, agent_name):
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        for a in ws["agents"]:
            if a["name"] == agent_name:
                ws["agents"].remove(a)
                self._save()
                return
        raise ValueError("agent inconnu : %s" % agent_name)

    def rename_agent(self, ws_name, old, new):
        if not new:
            raise ValueError("le nouveau nom est vide")
        ws = self.get(ws_name)
        if ws is None:
            raise ValueError("workspace inconnu : %s" % ws_name)
        for a in ws["agents"]:
            if a["name"] == new:
                raise ValueError("un agent nommé « %s » existe déjà" % new)
        for a in ws["agents"]:
            if a["name"] == old:
                a["name"] = new
                self._save()
                return
        raise ValueError("agent inconnu : %s" % old)
