"""Run a SPARQL query file against the travel graph in Neptune and print the results.

Usage:  python3 sparql.py queries/water-activities.rq
"""
import re
import sys

from common import local, sparql

query = open(sys.argv[1]).read()
rows = sparql(query)
if not rows:
    print("(no results)")
    sys.exit(0)
select = re.search(r"SELECT\s+(.*?)\s+(?:FROM|WHERE)", query, re.S | re.I)
cols = re.findall(r"\?(\w+)", select.group(1)) if select else list(rows[0].keys())
cells = [[local(r.get(c, "")) if r.get(c, "").startswith("http") else r.get(c, "") for c in cols] for r in rows]
widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
print("  ".join("-" * w for w in widths))
for row in cells:
    print("  ".join(v.ljust(w) for v, w in zip(row, widths)))
print(f"({len(rows)} rows)")
