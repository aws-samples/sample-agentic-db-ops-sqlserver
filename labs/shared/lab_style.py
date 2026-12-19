"""Terminal styling shared by the Lab 2 scripts (Patterns 3 and 4).

Colors are on only when the output is a terminal and NO_COLOR is not set.
"""
import os
import re
import sys

WIDTH = 88
_COLOR = not os.getenv("NO_COLOR") and sys.stdout.isatty()
_ANSI = re.compile(r"\033\[[0-9;]*m")


def _c(code, text):
    """ANSI style: 1 bold, 2 dim, 31 red, 32 green, 33 yellow, 36 cyan."""
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def _vlen(text):
    return len(_ANSI.sub("", text))


def _section(title):
    return _c("1;36", title) + " " + _c("36", "─" * max(3, WIDTH - _vlen(title) - 1))


def _inline(text):
    """Markdown bold and code, and [Table#id] citations, to terminal styles."""
    text = re.sub(r"`([^`]+)`", lambda m: _c("36", m.group(1)), text)
    text = re.sub(r"\*\*(.+?)\*\*", lambda m: _c("1", m.group(1)), text)
    return re.sub(r"\[([A-Za-z]+#\d+(?:;\s*[A-Za-z]+#\d+)*)\]", lambda m: _c("36", f"[{m.group(1)}]"), text)


def _wrap(text, first, rest):
    lines, line, prefix = [], "", first
    for word in text.split():
        if line and _vlen(prefix + line + " " + word) > WIDTH:
            lines.append(prefix + line)
            line, prefix = word, rest
        else:
            line = f"{line} {word}" if line else word
    lines.append(prefix + line)
    return lines
