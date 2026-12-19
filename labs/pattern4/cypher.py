"""Run an openCypher query file against the operations graph in Neptune and print the results.

Usage:  python3 cypher.py queries/ripple.cypher flight=268578 delay=120
Parameters are name=value pairs; whole numbers are passed as integers.
A query can ask for client-side sorting with a comment line: // sort: <column>
"""
import re
import sys

from common import opencypher

query = open(sys.argv[1]).read()
params = {}
for arg in sys.argv[2:]:
    k, v = arg.split("=", 1)
    params[k] = int(v) if re.fullmatch(r"-?\d+", v) else v
rows = opencypher(query, **params)
if not rows:
    print("(no results)")
    sys.exit(0)
ret = re.search(r"RETURN\s+(.*?)(?:\s+ORDER BY|\s+LIMIT|\s+UNION|$)", query, re.S | re.I)
cols = [c.strip().split(" AS ")[-1].strip() for c in ret.group(1).split(",")] if ret else list(rows[0].keys())
cols = [c for c in cols if c in rows[0]] or list(rows[0].keys())
sort = re.search(r"//\s*sort:\s*(\w+)", query)
if sort:
    rows.sort(key=lambda r: r.get(sort.group(1)) or 0)
    cols = [c for c in cols if c != sort.group(1)]
fmt = lambda v: "" if v is None else (", ".join(map(str, v)) if isinstance(v, list) else str(v))
cells = [[fmt(r.get(c)) for c in cols] for r in rows]
widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
print("  ".join("-" * w for w in widths))
for row in cells:
    print("  ".join(v.ljust(w) for v, w in zip(row, widths)))
print(f"({len(rows)} rows)")
