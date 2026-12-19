"""A small menu for the interactive agents: arrow keys, Enter or number keys.

Uses prompt_toolkit when it is installed and the terminal is interactive. Otherwise, or with
--plain, it prints a numbered list and reads a number, so the agents never depend on it.
"""
import os
import sys

# The menu never needs the cursor position. Without this, prompt_toolkit prints
# "WARNING: your terminal doesn't support cursor position requests (CPR)" in the Code Editor terminal.
os.environ.setdefault('PROMPT_TOOLKIT_NO_CPR', '1')

PLAIN = '--plain' in sys.argv or os.getenv('MENU_PLAIN', '').lower() in ('1', 'true', 'yes')

try:
    from prompt_toolkit.application import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import Layout, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    _HAVE_PTK = True
except Exception:  # not installed, or too old
    _HAVE_PTK = False


def _numbered(title, options):
    print(title)
    for n, o in enumerate(options, 1):
        print(f"  {n}. {o}")
    while True:
        raw = input("  Choose a number: ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return int(raw) - 1
        if raw.lower() in ('q', 'exit', 'quit'):
            return len(options) - 1


def choose(title, options, default=0):
    """Show options, return the index picked. The last option is the one Esc or q picks."""
    if PLAIN or not _HAVE_PTK or not sys.stdin.isatty() or not sys.stdout.isatty():
        return _numbered(title, options)

    state = {'i': default}
    kb = KeyBindings()

    @kb.add('up')
    @kb.add('left')
    def _up(e):
        state['i'] = (state['i'] - 1) % len(options)

    @kb.add('down')
    @kb.add('right')
    @kb.add('tab')
    def _down(e):
        state['i'] = (state['i'] + 1) % len(options)

    @kb.add('enter')
    def _pick(e):
        e.app.exit(result=state['i'])

    @kb.add('escape')
    @kb.add('q')
    @kb.add('c-c')
    def _quit(e):
        e.app.exit(result=len(options) - 1)

    for n in range(min(len(options), 9)):
        @kb.add(str(n + 1))
        def _num(e, n=n):
            e.app.exit(result=n)

    def text():
        out = [('bold', f"{title}\n")]
        for n, o in enumerate(options):
            on = n == state['i']
            out.append(('fg:ansicyan bold' if on else '', f"  {'❯' if on else ' '} {n + 1}. {o}\n"))
        out.append(('fg:ansibrightblack', "  ↑/↓, Enter to choose, q to go back"))
        return out

    app = Application(layout=Layout(Window(FormattedTextControl(text, focusable=True), height=len(options) + 2,
                                                 always_hide_cursor=True)),
                      key_bindings=kb, mouse_support=False, full_screen=False, erase_when_done=True)
    picked = app.run()
    print(f"{title} {options[picked]}")
    return picked
