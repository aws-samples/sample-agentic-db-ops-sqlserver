"""Chat with Agent Kai (Lab 2, Pattern 3).

  python3 kai_chat.py --layer 3     every turn starts from nothing
  python3 kai_chat.py --layer 4     Kai remembers the conversation and keeps a trip plan.
                                    The conversation is kept in AgentCore Memory, so if you
                                    exit and start again, Kai picks up where you left off.
  python3 kai_chat.py --layer 4 --script turns.txt    play turns from a file, one per line

Type 'exit' to quit, 'plan' to see the trip plan, 'new' to start over.
"""
import getpass
import sys
from datetime import datetime, timezone

# First words of terminal commands from the lab steps; never sent to Kai or saved to memory.
SHELL_WORDS = {"cd", "python3", "python", "bash", "source", "export", "aws", "sql", "ls", "pip"}


def main():
    args = sys.argv[1:]
    if "--layer" not in args:
        sys.exit(__doc__)
    layer = int(args[args.index("--layer") + 1])
    if layer not in (3, 4):
        sys.exit("kai_chat.py runs layer 3 (no memory) or layer 4 (memory). Use kai.py for one question.")
    script = None
    if "--script" in args:
        script = [l.strip() for l in open(args[args.index("--script") + 1]) if l.strip()]
    import kai_layers
    kai = kai_layers.configure(layer)
    import kai_report
    kai.ON_STEP = kai_report.progress
    import kai_compare as kc

    def plan_text(plan):
        return " · ".join(f"{k}={v}" for k, v in plan.items()) or "empty"

    def print_plan(plan):
        for l in kc._wrap(kc._c("36", plan_text(plan)), "  " + kc._c("2", "Trip plan: "), " " * 13):
            print(l)

    title = "Agent Kai · chat"
    print()
    print(kc._c("1;36", f"━━ {title} " + "━" * max(3, kc.WIDTH - len(title) - 4)))
    print(kc._c("2", f"  Kai · layer {layer} · {datetime.now(timezone.utc).strftime('%H:%M UTC')}"))
    print()
    print(kc._section(f"Layer {layer} · {kc.NAMES[layer]}"))
    print(kc._c("2", f"  {kc.INFO[layer]}"))
    memory = layer == 4 and not script
    resumed = kai_layers.use_memory(getpass.getuser()) if memory else 0
    if resumed:
        print("  " + kc._c("32", f"Picking up your last conversation ({resumed} turn{'s' if resumed > 1 else ''})") +
              kc._c("2", " from AgentCore Memory"))
        print_plan(kai_layers.PLAN)
    elif memory:
        print(kc._c("2", "  Kai keeps this conversation in AgentCore Memory, so it remembers it even if you exit."))
    else:
        print(kc._c("2", "  Each chat starts from nothing."))
    print(kc._c("2", "  Type 'exit' to quit" + (", 'plan' to see the trip plan, 'new' to start over." if memory else ".")))
    print()
    turns = iter(script) if script else None
    while True:
        if turns is not None:
            text = next(turns, None)
            if text is None:
                break
            print(kc._c("1", "You: ") + text)
        else:
            try:
                text = input(kc._c("1", "You: ")).strip()
            except EOFError:
                break
        if text.lower().startswith("you:"):  # pasted with the prompt
            text = text[4:].strip()
        if text.lower() in ("exit", "quit"):
            break
        if text.split(" ", 1)[0] in SHELL_WORDS:  # a terminal command typed at Kai's prompt
            print(kc._c("2", "  That looks like a terminal command, so Kai didn't get it. "
                             "Type 'exit' first, then run it in the terminal.") + "\n")
            continue
        if text.lower() == "plan":
            print_plan(kai_layers.PLAN)
            print()
            continue
        if text.lower() == "new":
            if memory:
                kai_layers.use_memory(getpass.getuser(), new=True)
            else:
                kai_layers.reset()
            print(kc._c("2", "  Started a new conversation.") + "\n")
            continue
        if not text:
            continue
        r = kai_layers.ask(text, keep_memory=(layer == 4))
        kai_report.clear_progress()
        print()
        print(kc._section("Kai"))
        kc.print_answer(r["reply"])
        word, color = kc.verdict(r)
        tools = " → ".join(t["tool"] for t in r["tools"]) or "none"
        print()
        for l in kc._wrap(kc._c('36', tools), "  " + kc._c('2', 'Tools used: '), " " * 14):
            print(l)
        print(f"  {kc._c('2', 'Check:')} {kc._c(color, word)}   {kc._c('2', 'Time:')} {r['secs']} s")
        kc.print_guardrails(r)
        for i, problems in enumerate(r["revisions"], 1):
            for l in kc._wrap(f"Draft {i} failed the check: " + "; ".join(problems)[:300], "  " + kc._c("33", "⚠ "), "    "):
                print(l)
        if layer == 4:
            print_plan(r["plan"])
        print()


if __name__ == "__main__":
    main()
