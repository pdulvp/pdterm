"""Tests du serveur de notifications et du stockage par agent."""

import os
import sys
import time
import unittest
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.notify import (NotificationHub, STATUS_MAX,  # noqa: E402
                           start_notify_server)


class TestHub(unittest.TestCase):
    def test_ajout_et_ordre(self):
        """Les notifications sont rendues plus récentes d'abord."""
        hub = NotificationHub()
        hub.add("ag", "OK", "premier", timestamp=100)
        hub.add("ag", "KO", "second", timestamp=200)
        items = hub.for_agent("ag")
        self.assertEqual([m for _, _, m in items], ["second", "premier"])

    def test_statut_tronque_et_par_defaut(self):
        """Statut en majuscules, 10 caractères au plus, INFO à défaut."""
        hub = NotificationHub()
        hub.add("ag", "warning", "x")
        self.assertEqual(hub.for_agent("ag")[0][1], "WARNING")
        hub.add("ag", "un-statut-bien-trop-long", "x")
        self.assertEqual(hub.for_agent("ag")[0][1], "UN-STATUT-"[:STATUS_MAX])
        hub.add("ag", "", "x")
        self.assertEqual(hub.for_agent("ag")[0][1], "INFO")

    def test_limite_par_agent(self):
        """Seules les dernières notifications sont conservées."""
        hub = NotificationHub(keep=3)
        for i in range(5):
            hub.add("ag", "OK", "message %d" % i, timestamp=i)
        items = hub.for_agent("ag")
        self.assertEqual([m for _, _, m in items],
                         ["message 4", "message 3", "message 2"])

    def test_agents_separe(self):
        hub = NotificationHub()
        hub.add("a", "OK", "pour a")
        hub.add("b", "OK", "pour b")
        self.assertEqual([m for _, _, m in hub.for_agent("a")], ["pour a"])
        self.assertEqual(hub.for_agent("inconnu"), [])

    def test_rappel_a_chaque_notification(self):
        """Le rappel reçoit (identifiant, horodatage, statut, message)."""
        recus = []
        hub = NotificationHub(on_add=lambda *args: recus.append(args))
        hub.add("ag", "OK", "pop-up", timestamp=42)
        self.assertEqual(recus, [("ag", 42, "OK", "pop-up")])
        # Un rappel fautif ne doit pas casser l'enregistrement.
        hub = NotificationHub(on_add=lambda *args: 1 / 0)
        hub.add("ag", "OK", "quand même")
        self.assertEqual([m for _, _, m in hub.for_agent("ag")],
                         ["quand même"])


class TestServeur(unittest.TestCase):
    def setUp(self):
        self.hub = NotificationHub()
        self.server, self.port = start_notify_server(self.hub, port=0)
        self.addCleanup(self._stop)

    def _stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()

    def _get(self, path):
        req = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (self.port, path))
        with urllib.request.urlopen(req, timeout=2) as rep:
            return rep.status

    def test_get_devient_notification(self):
        """La requête de l'exemple arrive dans le hub de l'agent nommé."""
        self.assertEqual(
            self._get("/?agent=xxxx&status=OK"
                      "&message=Everything%20looks%20good"), 204)
        items = self.hub.for_agent("xxxx")
        self.assertEqual(len(items), 1)
        ts, status, message = items[0]
        self.assertEqual(status, "OK")
        self.assertEqual(message, "Everything looks good")
        self.assertLess(abs(ts - time.time()), 5)

    def test_post_et_sans_statut(self):
        """POST accepté aussi ; statut INFO quand absent."""
        req = urllib.request.Request(
            "http://127.0.0.1:%d/?agent=ag&message=bonjour" % self.port,
            data=b"", method="POST")
        with urllib.request.urlopen(req, timeout=2) as rep:
            self.assertEqual(rep.status, 204)
        items = self.hub.for_agent("ag")
        self.assertEqual(items[0][1], "INFO")
        self.assertEqual(items[0][2], "bonjour")

    def test_sans_agent_rejete_silencieusement(self):
        """Pas de paramètre agent : la requête aboutit, rien n'est stocké."""
        self.assertEqual(self._get("/?status=OK&message=x"), 204)
        self.assertEqual(self.hub.for_agent("xxxx"), [])


if __name__ == "__main__":
    unittest.main()
