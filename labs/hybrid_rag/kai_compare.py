"""Ask one question at several layers and compare the answers side by side (Lab 2, Pattern 3).

  python3 kai_compare.py "Is scuba diving too risky for kids?"              layers 0 to 3
  python3 kai_compare.py --layers 2,3 "I am pregnant. Can I fly to Santorini?"
  python3 kai_compare.py --full --layers 2,3 "..."                           print each full answer

The layers run at the same time, one process each, so the comparison takes about as long as
the slowest layer.
"""
import json
import os
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
NAMES = {0: "model only", 1: "+ tools", 2: "+ grounding", 3: "+ guardrails", 4: "+ conversation"}
INFO = {
    0: "Claude and a prompt only. No tools, so Kai answers from memory.",
    1: "Adds six SQL Server tools. Real data, but no sources and nothing checks the answer.",
    2: "Answers only from records, cites each fact, and code checks every citation.",
    3: "Adds a guardrail on the question, a scope rule, hidden scores and a check on every claim.",
    4: "Layer 3 plus memory: Kai remembers the conversation and keeps a trip plan.",
}


def run_layer(layer, question):
    out = subprocess.run([sys.executable, os.path.join(HERE, "kai.py"), "--layer", str(layer), "--json", question],
                         capture_output=True, text=True, cwd=HERE)
    line = next((l for l in out.stdout.splitlines() if l.startswith("KAI_JSON ")), None)
    if not line:
        return {"layer": layer, "error": (out.stderr or out.stdout)[-400:]}
    return json.loads(line[len("KAI_JSON "):])


def verdict(r):
    if r.get("blocked"):
        return "blocked"
    if r["layer"] <= 1:
        return "not checked"
    return "passed" if r["status"] == "passed" else "check failed"


def main():
    args = sys.argv[1:]
    layers = [0, 1, 2, 3]
    if "--layers" in args:
        i = args.index("--layers")
        layers = [int(x) for x in args[i + 1].split(",")]
        del args[i:i + 2]
    full = "--full" in args
    words = [a for a in args if a != "--full"]
    if not words:
        sys.exit(__doc__)
    question = " ".join(words)
    print(f"Q: {question}\n")
    for l in layers:
        print(f"  Layer {l} ({NAMES[l]}): {INFO[l]}")
    print(f"\nRunning layers {', '.join(map(str, layers))} ...\n", flush=True)
    with ThreadPoolExecutor(len(layers)) as pool:
        results = list(pool.map(lambda l: run_layer(l, question), layers))
    print(f"{'LAYER':<18}{'TOOLS':>6}{'DRAFTS':>8}{'SECS':>7}  {'CHECK':<14}FIRST LINE OF THE ANSWER")
    for r in results:
        name = f"{r['layer']} {NAMES[r['layer']]}"
        if "error" in r:
            print(f"{name:<18}  error: {r['error'][-200:]}")
            continue
        first = next((l for l in r["reply"].replace("**", "").splitlines() if l.strip()), "")
        first = first if len(first) <= 60 else first[:59] + "…"
        print(f"{name:<18}{len(r['tools']):>6}{r['drafts']:>8}{r['secs']:>7}  {verdict(r):<14}{first}")
    if full:
        for r in results:
            if "error" in r:
                continue
            print("\n" + "=" * 78 + f"\nLAYER {r['layer']} ({NAMES[r['layer']]})  " +
                  " → ".join(t["tool"] for t in r["tools"]) + f"\n{INFO[r['layer']]}\n" + "=" * 78)
            for para in r["reply"].replace("**", "").split("\n"):
                print(textwrap.fill(para, 78) if para.strip() else "")
            for i, p in enumerate(r["revisions"], 1):
                print(f"  Draft {i} failed: " + "; ".join(p)[:300])
    else:
        print("\nAdd --full to see each answer in full.")


if __name__ == "__main__":
    main()
