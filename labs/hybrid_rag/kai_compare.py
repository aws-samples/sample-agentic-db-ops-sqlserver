"""Ask one question at several layers and compare the answers side by side (Lab 2, Pattern 3).

  python3 kai_compare.py "Is scuba diving too risky for kids?"              layers 0 to 3
  python3 kai_compare.py --layer 2,3 "I am pregnant. Can I fly to Santorini?"

It prints a summary table, then each layer's full answer. Set NO_COLOR=1 to turn colours off.

The layers run at the same time, one process each, so the comparison takes about as long as
the slowest layer.
"""
import json
import os
import re
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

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


def verdict(r):
    if r.get("blocked"):
        return "blocked", "33"
    if r["layer"] <= 1:
        return "not checked", "2"
    return ("passed", "32") if r["status"] == "passed" else ("check failed", "31")


def print_answer(reply):
    for para in reply.split("\n"):
        if not para.strip():
            print()
            continue
        m = re.match(r"\s*([-*•])\s+(.*)", para)
        if m:
            for l in _wrap(_inline(m.group(2)), f"    {m.group(1)} ", "      "):
                print(l)
        else:
            for l in _wrap(_inline(para), "  ", "  "):
                print(l)


def print_guardrails(r):
    """Layer 3 and up: what each Bedrock guardrail decided for this question."""
    if r.get("blocked"):
        inp = _c("33", f"blocked ({r['blocked']}) before the model saw it")
    else:
        inp = _c("32", "passed")
    print(f"  {_c('2', 'Input guardrail')} {_c('36', '(kai-input-guardrail)')}: {inp}")
    scores = [c["grounding"] for c in r.get("claims") or [] if c.get("grounding") is not None]
    if r.get("blocked"):
        g = _c("2", "not run")
    elif scores:
        low = min(scores)
        g = _c("32" if low >= 0.5 else "31", f"{len(scores)} claims scored, lowest {low:.2f}")
    else:
        g = _c("2", "no claims to score")
    print(f"  {_c('2', 'Grounding check')} {_c('36', '(kai-grounding-check)')}: {g}")


def print_header(question, layers):
    q = question if len(question) <= WIDTH - 8 else question[:WIDTH - 9] + "…"
    now = datetime.now(timezone.utc).strftime("%H:%M UTC")
    print()
    print(_c("1;36", f"━━ {q} " + "━" * max(3, WIDTH - len(q) - 4)))
    print(_c("2", f"  Kai · layers {', '.join(map(str, layers))} · {now}"))
    print()
    print(_section("Layers"))
    for l in layers:
        for line in _wrap(INFO[l], "  " + _c("1", f"{l}  {NAMES[l]:<15}"), " " * 20):
            print(line)


def run_all(question, layers):
    print()
    print(_c("2", f"  Running {len(layers)} layers at the same time. This takes about as long as the slowest one..."),
          flush=True)
    with ThreadPoolExecutor(len(layers)) as pool:
        return list(pool.map(lambda l: run_layer(l, question), layers))


def print_comparison(results):
    print()
    print(_section("Comparison"))
    print(_c("1", f"  {'LAYER':<18}{'TOOLS':>5}{'DRAFTS':>8}{'SECS':>7}   CHECK"))
    print(_c("2", "  " + "─" * 52))
    for r in results:
        name = f"{r['layer']} {NAMES[r['layer']]}"
        if "error" in r:
            print(f"  {name:<18}  " + _c("31", "error: " + r["error"][-200:]))
            continue
        word, color = verdict(r)
        mark = {"32": "✓", "31": "✗", "33": "⛔", "2": "·"}[color]
        print(f"  {name:<18}{len(r['tools']):>5}{r['drafts']:>8}{r['secs']:>7}   {_c(color, mark + ' ' + word)}")


def print_layer(r):
    if "error" in r:
        return
    word, color = verdict(r)
    print()
    print(_section(f"Layer {r['layer']} · {NAMES[r['layer']]}"))
    print(_c("2", f"  {INFO[r['layer']]}"))
    tools = " → ".join(t["tool"] for t in r["tools"]) or "none"
    for l in _wrap(_c('36', tools), "  " + _c('2', 'Tools used: '), " " * 14):
        print(l)
    print(f"  {_c('2', 'Check:')} {_c(color, word)}   {_c('2', 'Time:')} {r['secs']} s")
    if r["layer"] >= 3:
        print_guardrails(r)
    print()
    print_answer(r["reply"])
    for i, p in enumerate(r["revisions"], 1):
        for l in _wrap(f"Draft {i} failed the check: " + "; ".join(p)[:300], "  " + _c("33", "⚠ "), "    "):
            print(l)


def main():
    args = sys.argv[1:]
    layers = [0, 1, 2, 3]
    flag = next((f for f in ("--layer", "--layers") if f in args), None)
    if flag:
        i = args.index(flag)
        layers = [int(x) for x in args[i + 1].split(",")]
        del args[i:i + 2]
    words = [a for a in args if a not in ("--full", "--short")]
    if not words:
        sys.exit(__doc__)
    question = " ".join(words)
    print_header(question, layers)
    results = run_all(question, layers)
    print_comparison(results)
    for r in results:
        print_layer(r)
    print()


if __name__ == "__main__":
    main()
