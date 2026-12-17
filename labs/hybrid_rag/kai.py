"""Ask Agent Kai one question at one layer (Lab 2, Pattern 3).

  python3 kai.py --layer 2 "Cheapest rental car in Rome for 5 people"
  python3 kai.py --layer 3 --json "..."     print the result as JSON (used by kai_compare.py)

Layers: 0 model only, 1 + tools, 2 + grounding, 3 + guardrails, 4 + conversation.
"""
import json
import sys


def main():
    args = ["--layer" if a == "--layers" else a for a in sys.argv[1:]]
    if "--layer" not in args or args.index("--layer") + 1 >= len(args):
        sys.exit(__doc__)
    i = args.index("--layer")
    layer = int(args[i + 1])
    as_json = "--json" in args
    words = [a for j, a in enumerate(args) if j not in (i, i + 1) and a != "--json"]
    if not words:
        sys.exit(__doc__)
    import kai_layers
    kai = kai_layers.configure(layer)
    if not as_json:
        import kai_report
        kai.ON_STEP = kai_report.progress
    result = kai_layers.ask(" ".join(words))
    if as_json:
        print("KAI_JSON " + json.dumps(result, default=str))
    else:
        import kai_report
        kai_report.clear_progress()
        kai_layers.report(result)


if __name__ == "__main__":
    main()
