"""Notifications des agents : petit serveur HTTP local.

Un agent (ou n'importe quel processus de la machine) signale un
événement par une requête sur le port d'écoute de pdterm :

    curl "http://localhost:4747/?agent=<id>&status=OK&message=Everything%20looks%20good"

Le paramètre `agent` désigne l'identifiant stable de l'agent, exporté
aux sessions dans PDTERM_AGENT_ID : une notification survit ainsi au
renommage de l'agent. Le statut est ramené à 10 caractères (CRITICAL,
WARNING, OK…), le message est libre. Les notifications sont gardées en
mémoire, les 50 dernières par agent, et consommées uniquement par
l'interface.
"""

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


class NotificationHub:
    """Notifications reçues, indexées par identifiant d'agent.

    Fil d'écriture unique (le serveur HTTP), lecteurs multiples
    (l'interface) : tout accès passe par le verrou.
    """

    def __init__(self, keep=KEEP_PER_AGENT, on_add=None):
        self._lock = threading.Lock()
        self._items = {}   # identifiant d'agent -> [(horodatage, statut, message)]
        self._keep = keep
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
        if self.on_add is not None:
            try:
                self.on_add(agent_id, ts, status, message)
            except Exception:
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
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]
