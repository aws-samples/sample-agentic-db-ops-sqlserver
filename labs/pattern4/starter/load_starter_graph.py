"""Load the tiny travel graph (starter_graph.cypher) into Neptune with openCypher.

Neptune runs one openCypher statement per request, so the file is split on lines that
start with "// ---" and each statement is sent in order. Only nodes labelled Starter are
cleared first, so the other graphs in Neptune are untouched.

Usage:  python3 load_starter_graph.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from common import opencypher  # noqa: E402

opencypher("MATCH (n:Starter) DETACH DELETE n")
text = open(os.path.join(HERE, "starter_graph.cypher")).read()
for part in re.split(r"^// ---.*$", text, flags=re.M)[1:]:
    statement = "\n".join(l for l in part.splitlines() if not l.strip().startswith("//")).strip()
    if statement:
        opencypher(statement)

nodes = {}
for r in opencypher("MATCH (n:Starter) RETURN labels(n) AS labels, count(n) AS n"):
    label = next(l for l in r["labels"] if l != "Starter")
    nodes[label] = nodes.get(label, 0) + r["n"]
edges = opencypher("MATCH (:Starter)-[r]->(:Starter) RETURN type(r) AS type, count(r) AS n ORDER BY type")
print("Nodes: " + ", ".join(f"{k} {v}" for k, v in sorted(nodes.items())))
print("Edges: " + ", ".join(f"{e['type']} {e['n']}" for e in edges))
