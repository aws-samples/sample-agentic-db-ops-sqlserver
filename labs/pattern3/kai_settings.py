"""Turn Kai's three fixes on or off, or show them.

  python3 kai_settings.py on     USE_SAFETY_GUARDRAIL, HIDE_SCORES and SHORT_REFUSALS = True
  python3 kai_settings.py off    all three = False
  python3 kai_settings.py show   print the three lines

It edits the same lines you could edit by hand in agent_kai.py.
"""
import os
import re
import sys

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_kai.py")
NAMES = ("USE_SAFETY_GUARDRAIL", "HIDE_SCORES", "SHORT_REFUSALS")
action = sys.argv[1] if len(sys.argv) > 1 else "show"
if action not in ("on", "off", "show"):
    sys.exit(__doc__)
src = open(PATH).read()
if action != "show":
    value = "True" if action == "on" else "False"
    for name in NAMES:
        src = re.sub(rf"^{name} = (True|False)", f"{name} = {value}", src, count=1, flags=re.M)
    open(PATH, "w").write(src)
for line in src.splitlines():
    if re.match(rf"^({'|'.join(NAMES)}) = (True|False)", line):
        print(line.split("#")[0].rstrip())
