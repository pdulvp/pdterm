"""Tests de bout en bout d'une session PTY (pdterm.session)."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.session import (KEEP_LAUNCHES, Session, _prune_logs,  # noqa: E402
                            launch_exit_code, launch_log_dir, list_launches,
                            read_launch_tail)


def wait_for(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_simple_echo(self):
        s = Session("ws", self.dir, "test", "echo bonjour", cols=40, rows=10)
        try:
            self.assertTrue(wait_for(
                lambda: any("bonjour" in "".join(c[0] for c in row)
                            for row in s.emulator.grid)))
        finally:
            s.kill()

    def test_env_variables(self):
        s = Session("monws", self.dir, "agent1",
                    "echo $PDTERM_WORKSPACE_NAME/$PDTERM_AGENT_NAME/"
                    "$PDTERM_WORKSPACE_PATH", cols=80, rows=10)
        try:
            expected = "monws/agent1/" + self.dir
            self.assertTrue(wait_for(
                lambda: any(expected in "".join(c[0] for c in row)
                            for row in s.emulator.grid)))
        finally:
            s.kill()

    def test_env_identifiants(self):
        """Les identifiants stables sont exportés aux sessions : les
        notifications des agents les citent au lieu du nom."""
        s = Session("monws", self.dir, "agent1",
                    "echo $PDTERM_WORKSPACE_ID/$PDTERM_AGENT_ID",
                    cols=60, rows=10, workspace_id="wsid12",
                    agent_id="agid34")
        try:
            self.assertTrue(wait_for(
                lambda: any("wsid12/agid34" in "".join(c[0] for c in row)
                            for row in s.emulator.grid)))
        finally:
            s.kill()

    def test_cwd_and_extra_env(self):
        other = tempfile.mkdtemp()
        s = Session("monws", self.dir, "agent1",
                    "echo $PDTERM_TEST_VAR ; pwd", cols=60, rows=10,
                    cwd=other, extra_env={"PDTERM_TEST_VAR": "vrai"})
        def text():
            return "".join(c[0] for row in s.emulator.grid for c in row)
        try:
            self.assertTrue(wait_for(
                lambda: "vrai" in text() and other in text(), 5.0))
        finally:
            s.kill()

    def test_busy_recent_output(self):
        s = Session("ws", self.dir, "test", "echo bonjour ; sleep 5",
                    cols=40, rows=10)
        try:
            # Sortie fraîche : occupé tout de suite…
            self.assertTrue(s.is_busy())
            # … puis au repos après QUIET_DELAY de silence (le sleep ne
            # consomme pas de CPU).
            time.sleep(1.3)
            self.assertFalse(s.is_busy())
        finally:
            s.kill()

    def test_busy_cpu(self):
        # Commande muette mais gourmande : occupé sans aucune sortie.
        s = Session("ws", self.dir, "test",
                    "yes > /dev/null 2>&1 & sleep 8", cols=40, rows=10)
        try:
            time.sleep(1.3)
            self.assertTrue(wait_for(s.is_busy, 3.0))
        finally:
            s.kill()

    def test_busy_not_running(self):
        s = Session("ws", self.dir, "test", "true", cols=40, rows=10)
        try:
            self.assertTrue(wait_for(lambda: not s.is_running(), 5.0))
            self.assertFalse(s.is_busy())
        finally:
            s.kill()

    def test_command_out_of_path_uses_login_path(self):
        import pdterm.session as sess_mod
        bindir = tempfile.mkdtemp()
        tool = os.path.join(bindir, "pdterm-fake-tool")
        with open(tool, "w") as f:
            f.write("#!/bin/sh\necho trouvé-par-login\n")
        os.chmod(tool, 0o755)
        old_path = os.environ["PATH"]
        old_cache = sess_mod._LOGIN_PATH_CACHE
        os.environ["PATH"] = "/usr/bin:/bin"
        sess_mod._LOGIN_PATH_CACHE = bindir
        try:
            s = Session("ws", self.dir, "test", "pdterm-fake-tool",
                        cols=40, rows=10)
            self.assertTrue(wait_for(
                lambda: any("trouvé-par-login" in "".join(c[0] for c in row)
                            for row in s.emulator.grid), 15.0))
            s.kill()
        finally:
            os.environ["PATH"] = old_path
            sess_mod._LOGIN_PATH_CACHE = old_cache

    def test_terminal_type(self):
        s = Session("ws", self.dir, "t", "echo $TERM", cols=40, rows=10)
        try:
            self.assertTrue(wait_for(
                lambda: any("xterm-256color" in "".join(c[0] for c in row)
                            for row in s.emulator.grid)))
        finally:
            s.kill()

    def test_exit_code(self):
        s = Session("ws", self.dir, "t", "exit 3", cols=40, rows=10)
        self.assertTrue(wait_for(lambda: s.state == "exited"))
        self.assertEqual(s.exit_code, 3)

    def test_write_reaches_process(self):
        s = Session("ws", self.dir, "t", "read ligne ; echo recu:$ligne",
                    cols=40, rows=10)
        try:
            s.write(b"abc\r")
            self.assertTrue(wait_for(
                lambda: any("recu:abc" in "".join(c[0] for c in row)
                            for row in s.emulator.grid)))
        finally:
            s.kill()

    def test_kill_ends_process(self):
        s = Session("ws", self.dir, "t", "sleep 60", cols=40, rows=10)
        self.assertTrue(wait_for(lambda: s.proc.poll() is None or True))
        s.kill()
        self.assertTrue(wait_for(lambda: s.proc.poll() is not None))

    def test_ctrl_c_reaches_foreground(self):
        # Ctrl+C (0x03) doit interrompre le processus d'avant-plan du
        # PTY : ce test échouait quand le groupe d'avant-plan n'était
        # pas posé (TIOCSPGRP).
        s = Session("ws", self.dir, "t", "sleep 60", cols=40, rows=10)
        try:
            self.assertTrue(wait_for(lambda: s.proc.poll() is None))
            time.sleep(0.3)
            s.write(b"\x03")
            self.assertTrue(wait_for(lambda: s.state == "exited"))
        finally:
            s.kill()

    def test_resize(self):
        s = Session("ws", self.dir, "t", "stty size ; read l ; stty size",
                    cols=40, rows=10)
        try:
            self.assertTrue(wait_for(
                lambda: any("10 40" in "".join(c[0] for c in row)
                            for row in s.emulator.grid)))
            s.resize(60, 12)
            s.write(b"go\r")
            self.assertTrue(wait_for(
                lambda: any("12 60" in "".join(c[0] for c in row)
                            for row in s.emulator.grid)))
        finally:
            s.kill()

    def test_journal_de_lancement(self):
        """Les sorties du PTY sont journalisées jusqu'à la mort du agent."""
        os.environ["XDG_STATE_HOME"] = self.dir
        log_dir = launch_log_dir("ws", "test")
        s = Session("ws", self.dir, "test",
                    "echo bonjour ; echo erreur >&2", cols=40, rows=10,
                    log_dir=log_dir)
        try:
            self.assertTrue(wait_for(
                lambda: "bonjour" in "".join(c[0] for row in s.emulator.grid
                                             for c in row)))
        finally:
            s.kill()
        self.assertTrue(wait_for(lambda: list_launches("ws", "test")))
        logs = list_launches("ws", "test")
        self.assertEqual(len(logs), 1)
        self.assertTrue(logs[0].endswith(".log"))
        text = read_launch_tail("ws", "test", logs[0])
        self.assertIn("bonjour", text)
        self.assertIn("erreur", text)
        self.assertFalse(os.path.exists(os.path.join(log_dir,
                                                     logs[0] + ".part")))
        # Code de sortie en fichier compagnon : 0 ici, donc OK.
        self.assertEqual(launch_exit_code("ws", "test", logs[0]), 0)
        self.assertIsNone(launch_exit_code("ws", "test", "inexistant.log"))

    def test_purge_des_anciens_journaux(self):
        log_dir = os.path.join(self.dir, "logs")
        os.makedirs(log_dir)
        total = KEEP_LAUNCHES + 2
        for i in range(total):
            with open(os.path.join(log_dir, "20260101-%06d-1.log" % i),
                      "w") as f:
                f.write("x")
            if i < 2:  # compagnons sur les journaux appelés à disparaître
                with open(os.path.join(log_dir,
                                       "20260101-%06d-1.log.exit" % i),
                          "w") as f:
                    f.write("0\n")
        _prune_logs(log_dir)
        restants = sorted(f for f in os.listdir(log_dir))
        self.assertEqual(restants,
                         ["20260101-%06d-1.log" % i
                          for i in range(2, total)])


if __name__ == "__main__":
    unittest.main()
