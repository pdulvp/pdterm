"""Tests de bout en bout d'une session PTY (pdterm.session)."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pdterm.session import Session  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
