"""Shared helpers for Lab 3 (Agentic Hybrid RAG).

- sql(): run a query against the TravelAI database on Amazon RDS for SQL Server
- sparql() / sparql_update(): query the travel ontology graph in Amazon Neptune
  over HTTPS, signed with SigV4 using the caller's IAM role (no passwords)
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import boto3
import pymssql
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

REGION = os.getenv("AWS_REGION", "us-west-2")
NEPTUNE_ENDPOINT = os.getenv("NEPTUNE_ENDPOINT", "")
DB_SECRET_ID = os.getenv("DB_SECRET_ID", "dbops-infra-sqlserver-secret")
DATABASE = "TravelAI"
GRAPH = "http://atlas.example/graph/travel"

PREFIXES = """PREFIX atl:  <http://atlas.example/ontology#>
PREFIX id:   <http://atlas.example/id/>
PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
"""

_session = boto3.Session(region_name=REGION)
_creds = None


# ---------------------------------------------------------------- SQL Server

def sql(query, params=None, as_dict=True, database=DATABASE):
    """Run one query (on TravelAI unless another database is named) and return the rows."""
    return _run(DB_SECRET_ID, query, params, as_dict, database)


# Agent Kai's least-privilege login, dbops_kai_agent (create_kai_login.py): read the catalog and run the
# search procedures, never dbo.Users. Fails closed: if its secret cannot be read, no query runs; it never
# falls back to the admin login.
KAI_SECRET_ID = "dbops-infra-sqlserver-secret-kai"


def kai_sql(query, params=None, as_dict=True, database=DATABASE):
    """Same as sql(), as Kai's login dbops_kai_agent."""
    return _run(KAI_SECRET_ID, query, params, as_dict, database)


def _run(secret_id, query, params, as_dict, database):
    try:
        secret = json.loads(_session.client("secretsmanager").get_secret_value(SecretId=secret_id)["SecretString"])
    except Exception as e:
        if secret_id == KAI_SECRET_ID:
            raise RuntimeError(f"Kai's login secret {KAI_SECRET_ID} cannot be read ({type(e).__name__}), so Kai will not "
                               "query. Run: python3 /workshop/labs/hybrid_rag/create_kai_login.py") from e
        raise
    conn = pymssql.connect(server=secret["host"], user=secret["username"], password=secret["password"],
                           port=int(secret["port"]), database=database, login_timeout=15, timeout=120)
    try:
        cur = conn.cursor(as_dict=as_dict)
        cur.execute(query, params or ())
        rows = cur.fetchall() if cur.description else []
        conn.commit()
        return rows
    finally:
        conn.close()


# ---------------------------------------------------------------- Neptune (SPARQL)

def _neptune_call(form, path="sparql"):
    global _creds
    if not NEPTUNE_ENDPOINT:
        raise RuntimeError("NEPTUNE_ENDPOINT is not set. Run: source ~/.bashrc")
    _creds = _creds or _session.get_credentials()
    url = f"https://{NEPTUNE_ENDPOINT}:8182/{path}"
    body = urllib.parse.urlencode(form)
    req = AWSRequest(method="POST", url=url, data=body,
                     headers={"Content-Type": "application/x-www-form-urlencoded",
                              "Accept": "application/sparql-results+json" if path == "sparql" else "application/json"})
    SigV4Auth(_creds.get_frozen_credentials(), "neptune-db", REGION).add_auth(req)
    http = urllib.request.Request(url, data=body.encode(), headers=dict(req.headers), method="POST")
    try:
        with urllib.request.urlopen(http, timeout=60) as resp:
            return resp.read().decode()
    except urllib.error.HTTPError as e:
        # Show Neptune's own message (for example a query syntax error), not just "400 Bad Request"
        detail = e.read().decode(errors="replace")
        try:
            detail = json.loads(detail).get("detailedMessage", detail)
        except ValueError:
            pass
        raise RuntimeError(f"Neptune {path} error {e.code}: {detail}") from None


def sparql(query):
    """Run a SPARQL SELECT and return a list of {variable: value} dicts."""
    data = json.loads(_neptune_call({"query": PREFIXES + query}))
    return [{k: v["value"] for k, v in row.items()} for row in data["results"]["bindings"]]


def sparql_update(update):
    """Run a SPARQL UPDATE (INSERT DATA, DROP GRAPH, ...)."""
    return _neptune_call({"update": PREFIXES + update})


def local(uri):
    """Short name of a URI: http://atlas.example/ontology#Family -> Family."""
    return uri.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


# ---------------------------------------------------------------- Neptune (openCypher)
# The same cluster also holds a property graph. RDF data (SPARQL) and property-graph
# data (openCypher, Gremlin) are stored separately and do not see each other.

def opencypher(query, **params):
    """Run an openCypher query with parameters and return the result rows."""
    form = {"query": query}
    if params:
        form["parameters"] = json.dumps(params)
    return json.loads(_neptune_call(form, "openCypher"))["results"]
