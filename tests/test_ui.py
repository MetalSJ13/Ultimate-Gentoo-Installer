import curses
import unittest

from ugi import ui


class FakeScreen:
    """Just enough of a curses window for the key-reading code."""

    def __init__(self, data: str):
        self.queue = [ord(c) for c in data]
        self.delay = True

    def keypad(self, flag):
        pass

    def nodelay(self, flag):
        self.delay = not flag

    def getch(self):
        if self.queue:
            return self.queue.pop(0)
        if not self.delay:
            return -1
        raise AssertionError("blocking read on an empty queue")


class FakeCurses:
    error = curses.error
    KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT = curses.KEY_UP, curses.KEY_DOWN, curses.KEY_LEFT, curses.KEY_RIGHT
    KEY_PPAGE, KEY_NPAGE, KEY_HOME, KEY_END = curses.KEY_PPAGE, curses.KEY_NPAGE, curses.KEY_HOME, curses.KEY_END

    @staticmethod
    def curs_set(_):
        pass


def reader(data: str) -> ui.CursesUI:
    return ui.CursesUI(FakeScreen(data), FakeCurses)


class KeyReaderTests(unittest.TestCase):
    def test_lone_escape(self):
        self.assertEqual(reader("\x1b")._read_key(), ui.KEY_ESC)

    def test_arrow_both_formats(self):
        self.assertEqual(reader("\x1b[B")._read_key(), curses.KEY_DOWN)
        self.assertEqual(reader("\x1bOA")._read_key(), curses.KEY_UP)
        self.assertEqual(reader("\x1b[6~")._read_key(), curses.KEY_NPAGE)

    def test_keys_after_sequence_stay_queued(self):
        # Regression: Down+Enter in one burst used to swallow the Enter.
        r = reader("\x1b[B\r")
        self.assertEqual(r._read_key(), curses.KEY_DOWN)
        self.assertEqual(r._read_key(), 13)

    def test_held_arrow_key(self):
        r = reader("\x1b[B\x1b[B\x1b[B")
        self.assertEqual([r._read_key() for _ in range(3)], [curses.KEY_DOWN] * 3)

    def test_unknown_sequence_is_ignored_not_leaked(self):
        r = reader("\x1b[15~x")   # F5, then 'x'
        self.assertEqual(r._read_key(), ui.UNKNOWN_KEY)
        self.assertEqual(r._read_key(), ord("x"))


if __name__ == "__main__":
    unittest.main()
