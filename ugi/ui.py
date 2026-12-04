"""Screen layer for the guided menu.

Two interchangeable front ends with the same three methods:
- CursesUI: full-screen arrow-key menus (Python's built-in curses)
- PlainUI:  numbered prompts on a plain terminal (fallback, or --plain)

select() and text() return BACK when the user presses Esc, which the
wizard treats as "keep the current value".
"""

from __future__ import annotations

import os
import sys
import textwrap
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol


class _Back:
    def __repr__(self) -> str:
        return "BACK"


BACK: Any = _Back()

Validator = Callable[[str], "str | None"]  # returns an error message, or None if valid


@dataclass
class Option:
    label: str
    value: Any
    help: str = ""


class UI(Protocol):
    def select(self, title: str, prompt: str, options: list[Option], default: Any = None) -> Any: ...
    def text(self, title: str, prompt: str, default: str = "", validate: Validator | None = None) -> Any: ...
    def show(self, title: str, lines: list[str]) -> None: ...


# ---------------------------------------------------------------------------
# Plain terminal
# ---------------------------------------------------------------------------
class PlainUI:
    def __init__(self, input_fn: Callable[[str], str] = input, out=None):
        self._input = input_fn
        self._out = out or sys.stdout

    def _print(self, text: str = "") -> None:
        print(text, file=self._out)

    def _header(self, title: str, prompt: str) -> None:
        self._print()
        self._print(f"== {title} ==")
        for line in prompt.splitlines():
            self._print(line)

    def select(self, title, prompt, options, default=None):
        self._header(title, prompt)
        default_idx = next((i for i, o in enumerate(options) if o.value == default), None)
        for i, opt in enumerate(options, 1):
            mark = "*" if default_idx == i - 1 else " "
            self._print(f" {mark}{i:2}) {opt.label}")
            if opt.help:
                self._print(f"       {opt.help}")
        hint = f" [Enter = {default_idx + 1}]" if default_idx is not None else ""
        while True:
            raw = self._input(f"Choose 1-{len(options)}{hint}: ").strip()
            if not raw and default_idx is not None:
                return options[default_idx].value
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                return options[int(raw) - 1].value
            self._print("Please enter one of the numbers above.")

    def text(self, title, prompt, default="", validate=None):
        self._header(title, prompt)
        while True:
            raw = self._input(f"> [{default}]: " if default else "> ").strip()
            value = raw or default
            error = validate(value) if validate else None
            if not error:
                return value
            self._print(f"  ! {error}")

    def show(self, title, lines):
        self._header(title, "\n".join(lines))
        self._input("Press Enter to continue... ")


# ---------------------------------------------------------------------------
# curses
# ---------------------------------------------------------------------------
KEY_ESC = 27
UNKNOWN_KEY = -2

# Escape sequences for terminals whose terminfo does not match what they send
# (e.g. the Linux console vs. xterm application mode).
ESC_SEQUENCES = {
    "[A": "KEY_UP", "OA": "KEY_UP",
    "[B": "KEY_DOWN", "OB": "KEY_DOWN",
    "[C": "KEY_RIGHT", "OC": "KEY_RIGHT",
    "[D": "KEY_LEFT", "OD": "KEY_LEFT",
    "[5~": "KEY_PPAGE", "[6~": "KEY_NPAGE",
    "[H": "KEY_HOME", "OH": "KEY_HOME", "[1~": "KEY_HOME", "[7~": "KEY_HOME",
    "[F": "KEY_END", "OF": "KEY_END", "[4~": "KEY_END", "[8~": "KEY_END",
}
FOOTER_SELECT = "Up/Down: move   Enter: choose   Esc: keep current value"
FOOTER_TEXT = "Type, then Enter   Backspace: delete   Ctrl-U: clear   Esc: keep current value"


class CursesUI:
    def __init__(self, stdscr, curses_mod):
        self.s = stdscr
        self.c = curses_mod
        self.s.keypad(True)
        self._cursor(0)

    def _cursor(self, visible: int) -> None:
        try:
            self.c.curs_set(visible)
        except self.c.error:
            pass

    def _pending_sequence(self) -> str:
        """After an ESC byte, read the rest of ONE escape sequence, if one follows.

        Reads only up to the end of that sequence, so keys typed right after it
        (e.g. Enter, or the next arrow key when a key is held down) stay queued.
        Returns "" for a lone Esc.
        """
        self.s.nodelay(True)
        try:
            first = self.s.getch()
            if first == -1:
                return ""
            seq = chr(first) if 0 <= first < 256 else ""
            if first == ord("["):          # CSI: parameters, then one final byte 0x40-0x7E
                for _ in range(16):
                    ch = self.s.getch()
                    if ch == -1:
                        break
                    seq += chr(ch)
                    if 0x40 <= ch <= 0x7E:
                        break
            elif first == ord("O"):        # SS3: exactly one more byte
                ch = self.s.getch()
                if ch != -1:
                    seq += chr(ch)
            return seq                     # anything else: Alt+key, ignored by callers
        finally:
            self.s.nodelay(False)

    def _read_key(self) -> int:
        """getch() that tells a lone Esc apart from an arrow-key escape sequence."""
        key = self.s.getch()
        if key != KEY_ESC:
            return key
        seq = self._pending_sequence()
        if not seq:
            return KEY_ESC
        name = ESC_SEQUENCES.get(seq)
        return getattr(self.c, name) if name else UNKNOWN_KEY

    def _put(self, y: int, x: int, text: str, attr: int = 0) -> None:
        h, w = self.s.getmaxyx()
        if 0 <= y < h and x < w - 1:
            try:
                self.s.addnstr(y, x, text, w - x - 1, attr)
            except self.c.error:
                pass

    def _frame(self, title: str, prompt: str, footer: str) -> int:
        """Draw title, wrapped prompt and footer. Returns the first free row."""
        self.s.erase()
        h, w = self.s.getmaxyx()
        self._put(0, 0, f" Ultimate Gentoo Installer - {title} ".ljust(w - 1), self.c.A_REVERSE | self.c.A_BOLD)
        row = 2
        for para in prompt.splitlines() or [""]:
            for line in textwrap.wrap(para, max(10, w - 3)) or [""]:
                self._put(row, 1, line)
                row += 1
        self._put(h - 1, 0, footer, self.c.A_DIM)
        return row + 1

    def select(self, title, prompt, options, default=None):
        idx = next((i for i, o in enumerate(options) if o.value == default), 0)
        top = 0
        while True:
            row = self._frame(title, prompt, FOOTER_SELECT)
            h, _ = self.s.getmaxyx()
            avail = max(1, h - row - 3)  # leave room for the help line and footer
            if idx < top:
                top = idx
            elif idx >= top + avail:
                top = idx - avail + 1
            for line_no, i in enumerate(range(top, min(len(options), top + avail))):
                selected = i == idx
                marker = ">" if selected else " "
                self._put(row + line_no, 2, f"{marker} {options[i].label}",
                          self.c.A_REVERSE if selected else 0)
            if top > 0:
                self._put(row - 1, 2, "  (more above)", self.c.A_DIM)
            if top + avail < len(options):
                self._put(row + avail, 2, "  (more below)", self.c.A_DIM)
            if options[idx].help:
                self._put(h - 2, 1, options[idx].help, self.c.A_BOLD)
            self.s.refresh()

            key = self._read_key()
            if key in (self.c.KEY_UP, ord("k")):
                idx = (idx - 1) % len(options)
            elif key in (self.c.KEY_DOWN, ord("j")):
                idx = (idx + 1) % len(options)
            elif key == self.c.KEY_PPAGE:
                idx = max(0, idx - avail)
            elif key == self.c.KEY_NPAGE:
                idx = min(len(options) - 1, idx + avail)
            elif key == self.c.KEY_HOME:
                idx = 0
            elif key == self.c.KEY_END:
                idx = len(options) - 1
            elif key in (10, 13, self.c.KEY_ENTER):
                return options[idx].value
            elif key == KEY_ESC:
                return BACK

    def text(self, title, prompt, default="", validate=None):
        buf = default
        error = ""
        self._cursor(1)
        try:
            while True:
                row = self._frame(title, prompt, FOOTER_TEXT)
                if error:
                    self._put(row + 2, 1, f"! {error}", self.c.A_BOLD)
                self._put(row, 1, "> " + buf)
                _, w = self.s.getmaxyx()
                try:
                    self.s.move(row, min(3 + len(buf), w - 2))
                except self.c.error:
                    pass
                self.s.refresh()

                try:
                    key = self.s.get_wch()
                except self.c.error:
                    continue
                if key in ("\n", "\r") or key == self.c.KEY_ENTER:
                    value = buf.strip()
                    error = (validate(value) if validate else None) or ""
                    if not error:
                        return value
                elif key == "\x1b":
                    if not self._pending_sequence():
                        return BACK
                    # an arrow/function key: not used in text fields, ignore it
                elif key in ("\x7f", "\b") or key == self.c.KEY_BACKSPACE:
                    buf = buf[:-1]
                elif key == "\x15":  # Ctrl-U
                    buf = ""
                elif isinstance(key, str) and key.isprintable():
                    buf += key
                    error = ""
        finally:
            self._cursor(0)

    def show(self, title, lines):
        self._frame(title, "\n".join(lines), "Press any key to continue")
        self.s.refresh()
        self.s.getch()


def curses_usable() -> bool:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    if os.environ.get("TERM", "dumb") in ("", "dumb"):
        return False
    try:
        import curses  # noqa: F401
    except ImportError:
        return False
    return True


@contextmanager
def open_ui(force_plain: bool = False) -> Iterator[UI]:
    """Yield a CursesUI when the terminal supports it, otherwise a PlainUI."""
    if force_plain or not curses_usable():
        yield PlainUI()
        return
    import curses

    os.environ.setdefault("ESCDELAY", "25")  # make Esc respond immediately
    try:
        stdscr = curses.initscr()
    except curses.error:
        yield PlainUI()
        return
    try:
        curses.noecho()
        curses.cbreak()
        if hasattr(curses, "set_escdelay"):
            curses.set_escdelay(25)  # ESCDELAY in the environment is not always honored
        yield CursesUI(stdscr, curses)
    finally:
        try:
            stdscr.keypad(False)
            curses.nocbreak()
            curses.echo()
        finally:
            curses.endwin()
