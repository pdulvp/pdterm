import os
import tempfile
import time
import unittest
from unittest import mock

from pdterm import session as S
from pdterm.session import Session


def group_gone(pid, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        time.sleep(0.05)
    return False


class KillTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        for name, v in (("KILL_GRACE_HUP", 0.1), ("KILL_GRACE_TERM", 0.2),
                        ("KILL_GRACE_KILL", 0.3)):
            p = mock.patch.object(S, name, v)
            p.start()
            self.addCleanup(p.stop)

    def start(self, cmd):
        s = Session("ws", self.tmp.name, "t", cmd, cols=40, rows=10)
        self.addCleanup(lambda: s.kill())
        time.sleep(0.15)
        return s

    def test_normal(self):
        s = self.start("sleep 30")
        pid = s.proc.pid
        s.kill()
        self.assertTrue(s.killed)
        self.assertTrue(group_gone(pid))

    def test_ignore_hup(self):
        s = self.start("trap '' HUP; sleep 30")
        pid = s.proc.pid
        s.kill()
        s.wait_stopped(5)
        self.assertTrue(group_gone(pid))

    def test_ignore_hup_and_term(self):
        s = self.start("trap '' HUP TERM; while :; do sleep 1; done")
        pid = s.proc.pid
        s.kill()
        s.wait_stopped(5)
        self.assertTrue(group_gone(pid))

    def test_orphan_child_killed(self):
        s = self.start("trap '' HUP; sleep 30 & exit 0")
        pid = s.proc.pid
        time.sleep(0.15)
        s.kill()
        s.wait_stopped(5)
        self.assertTrue(group_gone(pid))

    def test_already_gone(self):
        s = self.start("true")
        time.sleep(0.15)
        s.kill()
        s.wait_stopped(1)
        self.assertTrue(s.killed)


if __name__ == "__main__":
    unittest.main()
