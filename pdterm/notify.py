"""Notifications des agents : petit serveur HTTP local.

Un agent (ou n'importe quel processus de la machine) signale un
événement par une requête sur le port d'écoute de pdterm :

    curl "http://localhost:4747/?agent=<id>&status=OK&message=Everything%20looks%20good"

Le paramètre `agent` désigne l'identifiant stable de l'agent, exporté
aux sessions dans PDTERM_AGENT_ID : une notification survit ainsi au
renommage de l'agent. Le statut est ramené à 10 caractères (CRITICAL,
WARNING, OK…), le message est libre. Les 50 dernières notifications de
chaque agent sont gardées, consommées uniquement par l'interface, et
enregistrées dans ~/.local/state/pdterm/notifications.json pour
survivre d'une session à l'autre.
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# Port d'écoute par défaut ; PDTERM_NOTIFY_PORT le surcharge et, s'il
# est pris, les ports suivants sont essayés.
DEFAULT_PORT = 4747

# Statut par défaut et taille maximale du statut affiché.
DEFAULT_STATUS = "INFO"
STATUS_MAX = 10

# Nombre de notifications conservées par agent.
KEEP_PER_AGENT = 50


def default_path():
    """Fichier des notifications : à côté des journaux, sous
    XDG_STATE_HOME (~/.local/state par défaut)."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser(
        "~/.local/state")
    return os.path.join(base, "pdterm", "notifications.json")


class NotificationHub:
    """Notifications reçues, indexées par identifiant d'agent.

    Fil d'écriture unique (le serveur HTTP), lecteurs multiples
    (l'interface) : tout accès passe par le verrou.
    """

    def __init__(self, keep=KEEP_PER_AGENT, on_add=None, path=None):
        self._lock = threading.Lock()
        self._items = {}   # identifiant d'agent -> [(horodatage, statut, message)]
        self._keep = keep
        # Fichier de persistance (None : mémoire seule). Chargé ici sans
        # prévenir on_add : une notification d'une session précédente
        # n'est pas un popup.
        self.path = path
        self._load()
        # Prévenu à chaque notification reçue (fil du serveur HTTP) :
        # l'interface y branche sa file de popups.
        self.on_add = on_add

    def add(self, agent_id, status, message, timestamp=None):
        """Enregistre une notification pour un agent."""
        status = (status or "").strip().upper()[:STATUS_MAX] or DEFAULT_STATUS
        message = (message or "").strip()
        ts = timestamp if timestamp is not None else time.time()
        with self._lock:
            items = self._items.setdefault(agent_id, [])
            items.insert(0, (ts, status, message))
            del items[self._keep:]
            self._save()
        if self.on_add is not None:
            try:
                self.on_add(agent_id, ts, status, message)
            except Exception:
                pass

    def remove(self, agent_id, timestamp, status, message):
        """Supprime une notification (la première identique). Vrai si
        elle existait."""
        with self._lock:
            items = self._items.get(agent_id, [])
            try:
                items.remove((timestamp, status, message))
            except ValueError:
                return False
            if not items:
                del self._items[agent_id]
            self._save()
        return True

    def prune(self, valid_ids):
        """Oublie les notifications des agents qui n'existent plus."""
        with self._lock:
            gone = [a for a in self._items if a not in valid_ids]
            for a in gone:
                del self._items[a]
            if gone:
                self._save()

    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            for agent_id, rows in data.items():
                items = [(float(ts), str(st), str(msg))
                         for ts, st, msg in rows]
                if items:
                    self._items[str(agent_id)] = items[:self._keep]
        except (OSError, ValueError, TypeError, AttributeError):
            self._items = {}      # absent ou illisible : on repart de zéro

    def _save(self):
        """Écriture atomique ; sous le verrou. Un échec est sans suite :
        les notifications restent en mémoire."""
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({a: [list(i) for i in items]
                           for a, items in self._items.items()}, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def for_agent(self, agent_id):
        """Les notifications d'un agent, plus récentes d'abord."""
        with self._lock:
            return list(self._items.get(agent_id, []))


class _Handler(BaseHTTPRequestHandler):
    """Requête GET ou POST : les paramètres deviennent une notification.

    Réponse minimale (204) : le client n'attend rien en retour. Les
    paramètres attendus sont `agent` (requis, identifiant de l'agent),
    `status` et `message`.
    """

    def _notify(self):
        query = parse_qs(urlparse(self.path).query)
        agent = (query.get("agent") or [""])[0].strip()
        if agent:
            self.server.hub.add(
                agent,
                (query.get("status") or [""])[0],
                (query.get("message") or [""])[0])
        self.send_response(204)
        self.end_headers()

    do_GET = _notify
    do_POST = _notify
    do_HEAD = _notify

    def log_message(self, format, *args):
        """Silence : une requête d'agent n'est pas un journal d'erreur."""
        pass


def start_notify_server(hub, port=None):
    """Démarre l'écoute ; renvoie (serveur, port) ou (None, None).

    Le port par défaut vient de PDTERM_NOTIFY_PORT, sinon DEFAULT_PORT ;
    en cas d'occupation, les dix ports suivants sont essayés.
    """
    if port is None:
        try:
            port = int(os.environ.get("PDTERM_NOTIFY_PORT", DEFAULT_PORT))
        except ValueError:
            port = DEFAULT_PORT
    server = None
    for p in range(port, port + 10):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), _Handler)
            break
        except OSError:
            continue
    if server is None:
        return None, None
    server.hub = hub
    server.daemon_threads = True
    # Sondage court : shutdown() n'attend pas une demi-seconde.
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, server.server_address[1]
