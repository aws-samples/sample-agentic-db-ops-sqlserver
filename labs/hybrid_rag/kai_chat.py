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
import textwrap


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
    print(f"Agent Kai, layer {layer} ({kai_layers.LAYERS[layer]}): {kai_layers.LAYER_INFO[layer]}")
    memory = layer == 4 and not script
    resumed = kai_layers.use_memory(getpass.getuser()) if memory else 0
    if resumed:
        plan = " · ".join(f"{k}={v}" for k, v in kai_layers.PLAN.items()) or "empty"
        print(f"   Picking up your last conversation ({resumed} turn{'s' if resumed > 1 else ''}). PLAN: {plan}")
        print("   (from AgentCore Memory) Type 'new' to start over, 'exit' to quit.\n")
    else:
        print("   " + ("Kai keeps this conversation in AgentCore Memory, so it remembers it even if you exit." if memory
                       else "Each turn starts from nothing.") + " Type 'exit' to quit.\n")
    turns = iter(script) if script else None
    while True:
        if turns is not None:
            text = next(turns, None)
            if text is None:
                break
            print(f"You: {text}")
        else:
            try:
                text = input("You: ").strip()
            except EOFError:
                break
        if text.lower().startswith("you:"):  # pasted with the prompt
            text = text[4:].strip()
        if text.lower() in ("exit", "quit"):
            break
        if text.lower() == "plan":
            print(f"Trip plan: {kai_layers.PLAN or 'empty'}\n")
            continue
        if text.lower() == "new":
            if memory:
                kai_layers.use_memory(getpass.getuser(), new=True)
            else:
                kai_layers.reset()
            print("Started a new conversation.\n")
            continue
        if not text:
            continue
        r = kai_layers.ask(text, keep_memory=(layer == 4))
        kai_report.clear_progress()
        print("Kai: " + "\n     ".join(textwrap.fill(p, 72, subsequent_indent="     ") for p in r["reply"].replace("**", "").split("\n") if p.strip()))
        tools = " → ".join(t["tool"] for t in r["tools"]) or "no tools"
        print(f"     [{tools} · {r['drafts']} draft(s) · {r['secs']} s · check: {r['status'][:60]}]")
        for i, problems in enumerate(r["revisions"], 1):
            print(textwrap.fill(f"Draft {i} failed: " + "; ".join(problems), 72, initial_indent="     ",
                                subsequent_indent="       ")[:400])
        if layer == 4:
            print("     PLAN: " + (" · ".join(f"{k}={v}" for k, v in r["plan"].items()) or "empty"))
        print()


if __name__ == "__main__":
    main()
