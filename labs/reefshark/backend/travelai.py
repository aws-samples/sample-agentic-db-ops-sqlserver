"""
TravelAI database access layer for the Agentic Search page (/app/search).

Connects to the private RDS SQL Server (via Secrets Manager creds) and calls the
TravelAI search stored procedures:
  - usp_SearchSQL       (pure WHERE-clause baseline)
  - usp_SearchFreetext  (SQL Server Full-Text Search)
  - usp_SearchVector    (semantic search via VECTOR_DISTANCE + Bedrock embedding)
  - usp_HybridSearch    (RRF fusion of vector + full-text, plus RAG doc chunks)

Configuration via environment variables (with sane lab defaults):
  AWS_REGION      default us-west-2
  DB_SECRET_ID    default dbops-infra-sqlserver-secret
  TRAVELAI_DB     default TravelAI
"""
import os
import json
import time
import functools

import boto3
import pymssql

REGION = os.getenv("AWS_REGION", "us-west-2")
SECRET_ID = os.getenv("DB_SECRET_ID", "dbops-infra-sqlserver-secret")
DB_NAME = os.getenv("TRAVELAI_DB", "TravelAI")
EMBED_MODEL = os.getenv("EMBED_MODEL", "bedrock_embed")


@functools.lru_cache(maxsize=1)
def _creds():
    sm = boto3.client("secretsmanager", region_name=REGION)
    return json.loads(sm.get_secret_value(SecretId=SECRET_ID)["SecretString"])


def get_conn():
    c = _creds()
    return pymssql.connect(
        server=c["host"],
        user=c["username"],
        password=c["password"],
        port=int(c["port"]),
        database=DB_NAME,
        timeout=60,
        login_timeout=15,
    )


def _rows(cur):
    if not cur.description:
        return []
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _run(sql, params=()):
    """Execute a statement, return (first_result_set, [extra_result_sets], elapsed_ms)."""
    conn = get_conn()
    conn.autocommit(True)
    cur = conn.cursor()
    t0 = time.perf_counter()
    cur.execute(sql, params)
    first = _rows(cur)
    extra = []
    while cur.nextset():
        extra.append(_rows(cur))
    ms = int((time.perf_counter() - t0) * 1000)
    cur.close()
    conn.close()
    return first, extra, ms


# --- individual strategies -------------------------------------------------

def search_sql(q, topk=5):
    return _run("EXEC usp_SearchSQL %s, %d", (q, topk))


def search_freetext(q, topk=5):
    return _run("EXEC usp_SearchFreetext %s, %d", (q, topk))


def search_vector(q, topk=5):
    # Generate the query embedding server-side, then run the vector proc.
    sql = (
        "DECLARE @v VECTOR(1024) = AI_GENERATE_EMBEDDINGS(%s USE MODEL " + EMBED_MODEL + "); "
        "EXEC usp_SearchVector @v, %d"
    )
    return _run(sql, (q, topk))


def search_hybrid(q, topk=5):
    return _run("EXEC usp_HybridSearch %s, %d", (q, topk))


# --- normalization ---------------------------------------------------------

def _norm_result(row):
    """Map a destination row (varies slightly by proc) to a stable shape."""
    def g(*names):
        for n in names:
            if n in row and row[n] is not None:
                return row[n]
        return None
    score = g("RRFScore", "RelevanceScore", "popularity_score")
    try:
        score = round(float(score), 4) if score is not None else None
    except (TypeError, ValueError):
        pass
    return {
        "title": g("Title", "name"),
        "country": g("Country", "country_code"),
        "continent": g("Continent", "region"),
        "climate": g("Climate", "climate"),
        "season": g("Season", "best_season"),
        "snippet": g("Snippet", "description"),
        "score": score,
    }


def _norm_chunk(row):
    return {
        "source": row.get("Title") or row.get("section_path") or "Document",
        "snippet": row.get("Snippet") or row.get("content") or "",
    }

