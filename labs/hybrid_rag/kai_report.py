"""Print Agent Kai's answer as a readable report: the answer, the tool trace, the records it
cited and the citation check. Used by agent_kai.py (local) and agentcore/ask_kai.py (deployed)."""
import re
import sys
import textwrap

WIDTH = 78
# The database each record prefix comes from
SOURCES = {"Destinations": "TravelAI", "Activities": "TravelAI", "Properties": "TravelAI",
           "Flights": "TravelHub", "Cars": "TravelHub", "Hotels": "TravelHub", "Bookings": "TravelHub",
           "TravelHub.Activities": "TravelHub", "Disruption": "computed by assess_flight_delay"}
RECORD = re.compile(r"\b(?:TravelHub\.)?[A-Z][A-Za-z]+#\d+")


def _rule(title=None, char="-"):
    print(char * WIDTH)
    if title:
        print(title)


def report(prompt, answer, steps, check, where="local", revisions=()):
    """steps: [{"tool", "args", "ms", "state"}]; revisions: why each draft failed the check."""
    _rule(char="=")
    print(f"AGENT KAI ({where})")
    print(textwrap.fill(prompt, WIDTH, initial_indent="  ", subsequent_indent="  "))
    _rule(char="=")

    print("ANSWER")
    for para in answer.replace("**", "").split("\n"):
        print(textwrap.fill(para, WIDTH) if para.strip() else "")

    _rule("TOOL TRACE")
    n = 0
    for step in steps:
        if step.get("tool") == "check_answer":
            continue
        n += 1
        detail = ", ".join(str(v) for v in (step.get("args") or {}).values())
        if len(detail) > 40:
            detail = detail[:39] + "\u2026"
        ms = f"{step['ms']:,} ms" if step.get("ms") else ""
        refused = "  refused" if step.get("state") == "refused" else ""
        print(f"  {n:>2}. {step['tool']:<20} {detail:<40} {ms:>9}{refused}")

    _rule("CITATIONS (records)")
    by_table = {}
    for rid in set(RECORD.findall(answer)):
        table, key = rid.split("#")
        by_table.setdefault(table, []).append(int(key))
    for table in sorted(by_table):
        keys = sorted(by_table[table])
        source = "computed" if table in ("Disruption", "Quote") else SOURCES.get(table, "")
        # TravelHub.Activities shows as Activities; the source column says TravelHub
        prefix = f"  {table.split('.')[-1] + ' (' + str(len(keys)) + ')':<25}{source:<11}"
        print(textwrap.fill(", ".join(f"#{k}" for k in keys), WIDTH, initial_indent=prefix,
                            subsequent_indent=" " * len(prefix)))

    # agent_kai.py on its own runs the citation check; kai_layers.py (Layers 3 and 4) the claim check
    kind = "CLAIM CHECK" if any(s.get("tool") == "check_claims" for s in steps) else "CITATION CHECK"
    failed = sum(1 for s in steps if s.get("tool") in ("check_answer", "check_claims") and s.get("state") == "refused")
    _rule(f"{kind}: {check}" + (f"  (revised {failed}x)" if failed else ""))
    for i, problems in enumerate(revisions, 1):
        print(f"  Draft {i} failed:")
        for p in problems:
            print(textwrap.fill(p, WIDTH, initial_indent="    - ", subsequent_indent="      "))
    _rule()


def progress(step):
    """One status line while Kai works (local runs only)."""
    if not sys.stderr.isatty():
        return
    if step.get("state") == "running":
        args = ", ".join(str(v) for v in (step.get("args") or {}).values())
        sys.stderr.write(f"\r  Kai is working: {step['tool']}({args})"[:WIDTH].ljust(WIDTH))
        sys.stderr.flush()


def clear_progress():
    if sys.stderr.isatty():
        sys.stderr.write("\r" + " " * WIDTH + "\r")
        sys.stderr.flush()
