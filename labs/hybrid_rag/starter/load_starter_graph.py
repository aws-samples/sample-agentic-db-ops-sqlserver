"""Load the tiny travel graph (starter_graph.cypher) into Neptune with openCypher.

Clears only nodes labelled Starter, so the operations graph and the RDF travel
graph are untouched.

Usage:  python3 load_starter_graph.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from common import opencypher  # noqa: E402

opencypher("MATCH (n:Starter) DETACH DELETE n")
opencypher(open(os.path.join(HERE, "starter_graph.cypher")).read())
rows = opencypher("MATCH (n:Starter) RETURN labels(n) AS labels, count(n) AS n")
counts = {}
for r in rows:
    label = next(l for l in r["labels"] if l != "Starter")
    counts[label] = counts.get(label, 0) + r["n"]
edges = opencypher("MATCH (:Starter)-[r]->(:Starter) RETURN type(r) AS type, count(r) AS n ORDER BY type")
print("Nodes: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
print("Edges: " + ", ".join(f"{e['type']} {e['n']}" for e in edges))
