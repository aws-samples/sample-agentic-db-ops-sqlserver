"""A small menu for the interactive agents: arrow keys, Enter, number keys or a mouse click.

Uses prompt_toolkit when it is installed and the terminal is interactive. Otherwise, or with
--plain, it prints a numbered list and reads a number, so the agents never depend on it.
"""
import os
import sys

PLAIN = '--plain' in sys.argv or os.getenv('MENU_PLAIN', '').lower() in ('1', 'true', 'yes')

try:
    from prompt_toolkit.application import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import Layout, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.mouse_events import MouseEventType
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

    def clicked(n):
        def handler(ev):
            if ev.event_type == MouseEventType.MOUSE_UP:
                app.exit(result=n)
            elif ev.event_type == MouseEventType.MOUSE_MOVE:
                state['i'] = n
            else:
                return NotImplemented
        return handler

    def text():
        out = [('bold', f"{title}\n")]
        for n, o in enumerate(options):
            on = n == state['i']
            out.append(('fg:ansicyan bold' if on else '', f"  {'❯' if on else ' '} {n + 1}. {o}\n", clicked(n)))
        out.append(('fg:ansibrightblack', "  ↑/↓ or click, Enter to choose, q to go back"))
        return out

    app = Application(layout=Layout(Window(FormattedTextControl(text, focusable=True), height=len(options) + 2,
                                                 always_hide_cursor=True)),
                      key_bindings=kb, mouse_support=True, full_screen=False, erase_when_done=True)
    picked = app.run()
    print(f"{title} {options[picked]}")
    return picked
