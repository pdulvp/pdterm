"""Ctrl+Gauche / Ctrl+Droite : saut de mot dans les formulaires."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

from pdterm.ui import _word_move, _word_step  # noqa: E402


class TestSautDeMot(unittest.TestCase):
    def positions(self, text, pos, step):
        out = []
        for _ in range(6):
            new = _word_move(text, pos, step)
            if new == pos:
                break
            pos = new
            out.append(pos)
        return out

    def test_gauche_et_droite(self):
        text = "vibe --dir /tmp"
        self.assertEqual(self.positions(text, len(text), -1), [12, 7, 0])
        self.assertEqual(self.positions(text, 0, 1), [4, 10, 15])

    def test_champ_vide(self):
        self.assertEqual(_word_move("", 0, -1), 0)
        self.assertEqual(_word_move("", 0, 1), 0)

    def test_sequences_brutes(self):
        self.assertEqual(_word_step("\x1b[1;5D"), -1)
        self.assertEqual(_word_step("\x1b[1;5C"), 1)
        self.assertEqual(_word_step("a"), 0)


if __name__ == "__main__":
    unittest.main()
