"""
Atlas Adventures - FastAPI backend.

Main-page search is powered entirely by plain TEXT SEARCH over the TravelHub
database on RDS SQL Server (Destinations, Flights, Hotels, Activities). No
semantic search, no TravelAI dependency.

Serving model (matches the original app contract):
  - Everything is served under /app on port 8081, behind the nginx `/app` -> :8081 proxy.
  - API routes are exposed under /app/api/... (matched before the static mount).
  - The Next.js static export (frontend/out) is served at /app for the UI.
"""
import os
import time
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List, Optional

from fastapi import Cookie, Depends, Header, HTTPException, Request, Response

from agent import TravelAgent
from console_auth import require_console_token
import traveler_auth
from traveler_auth import require_traveler
import sre_auth
from sre_auth import require_sre

app = FastAPI(title="Atlas Adventures", version="3.0.0")

# NOTE: open CORS for simple lab testing. Tighten allow_origins beyond a lab.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)



@app.middleware("http")
async def no_store_for_api(request, call_next):
    """Live console data must never be cached (CloudFront or browser).

    Console pages are revalidated on every load so a rebuilt frontend shows up
    without a hard refresh. Next.js hashed assets under /app/_next/static/ never
    change, so they can be cached.
    """
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/app/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif path.startswith("/app/_next/static/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif path.startswith("/app"):
        response.headers["Cache-Control"] = "no-cache"
    return response


agent = TravelAgent()


class ChatTurn(BaseModel):
    q: str = ""
    a: str = ""


class ChatMessage(BaseModel):
    message: str
    session_id: Optional[str] = "default"
    conversation_id: Optional[str] = None  # one per chat conversation; follow-ups reuse it
    history: List[ChatTurn] = []           # earlier turns, used if Kai's session has expired
    new: bool = False                      # first message after "New conversation"


@app.get("/app/status")
def root():
    return {"status": "Atlas Adventures is running"}


@app.get("/app/api/health")
def health():
    """DB connectivity check (TravelHub)."""
    try:
        import db
        return db.health()
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/app/api/metrics")
def api_metrics():
    """Live RDS CPU (CloudWatch) + SQL Server activity (DMVs) for the SRE dashboard."""
    import db, load
    try:
        m = db.metrics()
    except Exception as e:
        m = {"error": str(e), "cpu": {"current": None, "series": []},
             "qps": None, "blocking": None, "workers": None}
    try:
        m["load_running"] = load.running_count()
    except Exception:
        m["load_running"] = None
    try:
        import faresearch
        m["faresearch"] = faresearch.running()
    except Exception:
        m["faresearch"] = []
    return m


class LoadRequest(BaseModel):
    workers: int = 16
    scenarios: Optional[list] = None


@app.post("/app/api/load/start", dependencies=[Depends(require_console_token)])
def load_start(req: LoadRequest):
    import load
    try:
        return load.start(req.workers)
    except Exception as e:
        return {"error": str(e)}


@app.post("/app/api/load/stop", dependencies=[Depends(require_console_token)])
def load_stop():
    import load
    try:
        return load.stop()
    except Exception as e:
        return {"error": str(e)}


@app.get("/app/api/load/status")
def load_status():
    import load
    return {"running": load.running_count()}


@app.post("/app/api/console/session")
def console_session(x_console_token: str = Header(default="")):
    """Verify the Code Editor token once and set an HttpOnly session cookie for /app."""
    from fastapi.responses import JSONResponse
    import console_auth
    if not console_auth.token_valid(x_console_token):
        raise HTTPException(status_code=401, detail="Invalid or missing console token")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(console_auth.COOKIE_NAME, x_console_token, max_age=console_auth.COOKIE_MAX_AGE,
                    path="/app", httponly=True, secure=True, samesite="strict")
    return resp


@app.get("/app/api/console/session")
def console_session_status(request: Request):
    """Whether this browser is authorized for the console buttons (no secrets returned)."""
    import console_auth
    ok = any(console_auth.token_valid(request.cookies.get(n, "")) for n in (console_auth.COOKIE_NAME, "vscode-tkn"))
    return {"authorized": ok}


# ---------------------------------------------------------------------------
# FareSearch API demo: per-scenario traffic and release shipping.
# ---------------------------------------------------------------------------
class FareSearchStart(BaseModel):
    workers: int = 7


class FareSearchRelease(BaseModel):
    kind: str  # "fix", or "regression" to reinstate the buggy release for a rerun


@app.get("/app/api/faresearch/status")
def faresearch_status():
    import db
    import faresearch
    return faresearch.status()


@app.post("/app/api/faresearch/{scenario}/start", dependencies=[Depends(require_console_token)])
def faresearch_start(scenario: str, req: FareSearchStart):
    import db
    import faresearch
    try:
        return faresearch.start(scenario, req.workers)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/app/api/faresearch/{scenario}/stop", dependencies=[Depends(require_console_token)])
def faresearch_stop(scenario: str):
    import db
    import faresearch
    try:
        return faresearch.stop(None if scenario == "all" else scenario)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/app/api/faresearch/{scenario}/release", dependencies=[Depends(require_console_token)])
def faresearch_release(scenario: str, req: FareSearchRelease):
    import db
    import faresearch
    try:
        return faresearch.ship(scenario, req.kind)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        return {"error": str(e)}


@app.post("/app/api/approvals/generate", dependencies=[Depends(require_console_token)])
def api_approvals_generate():
    import agentops
    try:
        return agentops.generate_approval_id()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# SRE (DBA) sign-in (Amazon Cognito, sre_auth.py): who approves. Viewing the dashboard takes the
# console token; approving and rejecting also take a signed-in DBA,
# whose username is recorded as decided_by. The SRE cookies are on /app/api/sre only.
class SRESignIn(BaseModel):
    username: str = ""
    password: str = ""
    demo: Optional[str] = None  # "alice": the demo DBA that setup created


@app.post("/app/api/sre/sign-in", dependencies=[Depends(require_console_token)])
def sre_sign_in(body: SRESignIn, response: Response):
    if body.demo:
        who = sre_auth.demo_sign_in(response, body.demo)
    else:
        who = sre_auth.sign_in(response, body.username.strip(), body.password)
    return {"username": who["username"], "name": who["name"]}


@app.get("/app/api/sre/me", dependencies=[Depends(require_console_token)])
def sre_me(operator: dict = Depends(require_sre)):
    return {"username": operator["username"], "name": operator["name"]}


@app.post("/app/api/sre/sign-out", dependencies=[Depends(require_console_token)])
def sre_sign_out(response: Response, access: str = Cookie(default="", alias=sre_auth.ACCESS_COOKIE)):
    sre_auth.sign_out(response, access)
    return {"ok": True}


# Approve or reject a pending request from the dashboard: console token and a signed-in operator,
# one time, not after expiry.
@app.post("/app/api/sre/approvals/{request_id}/{decision}", dependencies=[Depends(require_console_token)])
def api_approvals_decide(request_id: str, decision: str, operator: dict = Depends(require_sre)):
    import agentops
    try:
        return agentops.decide(request_id, decision, operator)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# Approval records and their SQL: console-token only, like the other record endpoints.
@app.get("/app/api/approvals", dependencies=[Depends(require_console_token)])
def api_approvals():
    import agentops
    try:
        return {"approvals": agentops.audit()}
    except Exception as e:
        return {"approvals": [], "error": str(e)}


@app.get("/app/api/alerts")
def api_alerts():
    import agentops
    try:
        return {"alerts": agentops.alerts()}
    except Exception as e:
        return {"alerts": [], "error": str(e)}


@app.get("/app/api/remediation")
def api_remediation():
    import agentops
    try:
        return agentops.remediation()
    except Exception as e:
        return {"steps": [], "error": str(e)}


# ---------------------------------------------------------------------------
# Search tabs - all four backed by TravelHub text search.
# ---------------------------------------------------------------------------
@app.get("/app/api/search")
def api_search(q: str = "", topk: int = 8):
    """Destinations tab: text search over enriched TravelHub.Destinations."""
    import db
    try:
        results, ms = db.search_destinations(q, topk)
        return {"query": q, "results": results, "count": len(results),
                "latency_ms": ms, "source": "TravelAI.usp_App_SearchDestinations (fuzzy + full-text + vector, RRF)"}
    except Exception as e:
        return {"query": q, "results": [], "count": 0, "error": str(e)}


@app.get("/app/api/flights")
def search_flights(origin: str = "", destination: str = "",
                   date: str = "", return_date: str = "",
                   cabin_class: str = "", passengers: int = 1, topk: int = 8):
    """Flights tab: text search over TravelHub.Flights. Round-trip when return_date is set;
    optional cabin_class (Economy/Business/First) and passenger-count filtering."""
    import db
    try:
        results, ms = db.th_flights(origin, destination, date, return_date,
                                    cabin_class, passengers, topk)
        return {"results": results, "count": len(results),
                "latency_ms": ms, "source": "TravelHub.Flights"}
    except Exception as e:
        return {"results": [], "count": 0, "error": str(e)}


@app.get("/app/api/hotels")
def search_hotels(destination: str = "", checkin: str = "",
                  checkout: str = "", rooms: int = 1, guests: int = 1, topk: int = 8):
    """Hotels tab: text search over TravelHub.Hotels, filtered by room/guest capacity."""
    import db
    try:
        results, ms = db.th_hotels(destination, checkin, checkout, rooms, guests, topk)
        return {"results": results, "count": len(results),
                "latency_ms": ms, "source": "TravelHub.Hotels"}
    except Exception as e:
        return {"results": [], "count": 0, "error": str(e)}


@app.get("/app/api/activities")
def search_activities(q: str = "", topk: int = 8):
    """Activities tab: text search over TravelHub.Activities."""
    import db
    try:
        results, ms = db.th_activities(q, topk)
        return {"results": results, "count": len(results),
                "latency_ms": ms, "source": "TravelHub.Activities"}
    except Exception as e:
        return {"results": [], "count": 0, "error": str(e)}


# Agentic Search page (/app/search): the four TravelAI strategies, live.
# The main-page search above stays on TravelHub text search.
_STRATEGY_META = {
    "sql":      {"name": "SQL Baseline (WHERE)", "color": "slate",
                 "desc": "Pure WHERE clause on persisted JSON climate column"},
    "freetext": {"name": "Lexical (FREETEXT)", "color": "amber",
                 "desc": "SQL Server Full-Text Search with word stemming"},
    "semantic": {"name": "Semantic (VECTOR_DISTANCE)", "color": "purple",
                 "desc": "Cosine similarity via Bedrock Titan V2 1024-dim embeddings"},
    "hybrid":   {"name": "Hybrid (FTS + RAG)", "color": "emerald",
                 "desc": "FREETEXT + vector + DocumentChunks retrieval, RRF fusion"},
}


# Hybrid Search page: the Lab 3 pipeline (retrieve, fuse, rerank). It calls Amazon Bedrock
# (embeddings and Cohere Rerank), so it takes the console token like the chat.
@app.get("/app/api/hybrid-search", dependencies=[Depends(require_console_token)])
def hybrid_search(q: str = Query(..., min_length=1, max_length=500)):
    import hybrid_view
    return hybrid_view.run(q)


@app.get("/app/api/graph-neighborhood", dependencies=[Depends(require_console_token)])
def graph_neighborhood(destination: str = Query(..., max_length=100), q: str = Query("", max_length=500)):
    """One destination's corner of the Lab 3 travel graph, for the picture on Hybrid Search."""
    import hybrid_view
    if destination not in hybrid_view.rank.destination_descriptions():
        # The list is cached on first use; destinations seeded later (Pattern 4 adds
        # Mallorca, Crete...) are missing until it is reloaded.
        hybrid_view.rank._descriptions = None
        if destination not in hybrid_view.rank.destination_descriptions():
            raise HTTPException(status_code=404, detail="Unknown destination")
    return hybrid_view.neighborhood(destination, q)


@app.get("/app/api/record/{record_id}", dependencies=[Depends(require_console_token)])
def read_record(record_id: str):
    """One record that Kai cited, for example Properties#15."""
    import hybrid_view
    rec = hybrid_view.record(record_id[:40])
    if rec is None:
        raise HTTPException(status_code=404, detail="Unknown record")
    return rec


@app.get("/app/api/disruption", dependencies=[Depends(require_console_token)])
def disruption():
    import hybrid_view
    return hybrid_view.disruption()


@app.post("/app/api/eval", dependencies=[Depends(require_console_token)])
def start_eval():
    """Score each retrieval setting on the judged queries (runs in the background)."""
    import hybrid_view
    return hybrid_view.start_eval()


@app.get("/app/api/eval", dependencies=[Depends(require_console_token)])
def eval_status():
    import hybrid_view
    return hybrid_view.eval_status()


@app.get("/app/api/agentic-search")
def api_agentic_search(q: str = Query(..., min_length=1), topk: int = 6):
    """Run the four TravelAI retrieval strategies, with per-strategy latency and counts,
    the hybrid result set and the supporting document chunks."""
    import travelai

    strategies, results, rag_chunks, errors = {}, [], [], {}
    runners = [("sql", travelai.search_sql), ("freetext", travelai.search_freetext),
               ("semantic", travelai.search_vector), ("hybrid", travelai.search_hybrid)]
    t_total = time.perf_counter()
    for key, fn in runners:
        meta = _STRATEGY_META[key]
        try:
            first, extra, ms = fn(q, topk)
            strategies[key] = {**meta, "latency": ms, "count": len(first)}
            if key == "hybrid":
                results = [travelai._norm_result(r) for r in first]
                if extra:
                    rag_chunks = [travelai._norm_chunk(r) for r in extra[0]]
        except Exception as e:  # show the failing strategy on the page instead of failing the request
            errors[key] = str(e)
            strategies[key] = {**meta, "latency": None, "count": 0}
    total_ms = int((time.perf_counter() - t_total) * 1000)
    winner = "hybrid" if strategies.get("hybrid", {}).get("count") else None
    return {"query": q, "strategies": strategies, "winner": winner, "results": results,
            "ragChunks": rag_chunks, "total_latency_ms": total_ms, "errors": errors}


# Traveler sign-in (Amazon Cognito, traveler_auth.py): who is chatting, so each traveler has
# their own Kai memory and can delete it. Behind the console token like the rest of the chat.
class TravelerSignIn(BaseModel):
    username: str = ""
    password: str = ""
    demo: Optional[str] = None  # "bob": the demo traveler that setup created


@app.post("/app/api/traveler/sign-in", dependencies=[Depends(require_console_token)])
def traveler_sign_in(body: TravelerSignIn, response: Response):
    if body.demo:
        return traveler_auth.demo_sign_in(response, body.demo)
    return traveler_auth.sign_in(response, body.username.strip(), body.password)


@app.get("/app/api/traveler/me", dependencies=[Depends(require_console_token)])
def traveler_me(traveler: dict = Depends(require_traveler)):
    return {"username": traveler["username"]}


@app.post("/app/api/traveler/sign-out", dependencies=[Depends(require_console_token)])
def traveler_sign_out(response: Response, access: str = Cookie(default="", alias=traveler_auth.ACCESS_COOKIE)):
    traveler_auth.sign_out(response, access)
    return {"ok": True}


@app.delete("/app/api/traveler/data", dependencies=[Depends(require_console_token)])
def traveler_delete_data(traveler: dict = Depends(require_traveler)):
    """Delete my data: this traveler's Kai conversations (AgentCore Memory), answer audit rows and saved answers."""
    import kai_client
    return {"deleted": kai_client.delete_traveler_data(traveler["traveler_id"])}


# The chat invokes Kai (and so Amazon Bedrock) in the participant's account, so it takes the
# same Code Editor token as the console controls (AtlasAdventuresURL carries it as ?tkn=),
# and a signed-in traveler.
@app.post("/app/api/chat", dependencies=[Depends(require_console_token)])
def chat(msg: ChatMessage, traveler: dict = Depends(require_traveler)):
    """Meet Your Travel Planner: Agent Kai on AgentCore Runtime (agent_kai, deployed when the environment starts).
    Returns the greeting at once, or a job ID that the page polls."""
    import kai_client
    return kai_client.chat(traveler["traveler_id"], msg.message, msg.conversation_id,
                           [t.model_dump() for t in msg.history], msg.new)


@app.get("/app/api/chat/{job_id}", dependencies=[Depends(require_console_token)])
def chat_result(job_id: str, traveler: dict = Depends(require_traveler)):
    import kai_client
    return kai_client.result(traveler["traveler_id"], job_id)


# Pattern 4: Kai's ranked packages for the saved trip request (labs/pattern4/ask_kai.py). Same gate as
# the chat: it calls Amazon Bedrock in the participant's account, so it takes the Code Editor token and a
# signed-in traveler, and each job belongs to that traveler.
class KaiPackagesStart(BaseModel):
    request_id: Optional[int] = None   # a Search history row; none: the newest saved request


@app.post("/app/api/kai-packages", dependencies=[Depends(require_console_token)])
def kai_packages_start(body: Optional[KaiPackagesStart] = None, traveler: dict = Depends(require_traveler)):
    import kai_packages
    return kai_packages.start(traveler["traveler_id"], body.request_id if body else None)


# Search history: the signed-in traveler's saved trip requests and the lab's, read as Kai's login
@app.get("/app/api/kai-saved-trips", dependencies=[Depends(require_console_token)])
def kai_saved_trips(traveler: dict = Depends(require_traveler)):
    import kai_packages
    try:
        return kai_packages.saved_trips(traveler["traveler_id"])
    except Exception as e:
        return {"mine": [], "lab": [], "error": f"{type(e).__name__}: {str(e)[:300]}"}


@app.get("/app/api/kai-packages/{job_id}", dependencies=[Depends(require_console_token)])
def kai_packages_result(job_id: str, traveler: dict = Depends(require_traveler)):
    import kai_packages
    return kai_packages.result(traveler["traveler_id"], job_id[:64])


# Pattern 4 intent mapping (kai_intent.py, the steps of labs/pattern4/prepare_request.py): Kai asks
# before it searches, the traveler agrees a contract, and "Search with this" saves the request and starts
# the packages above for it. Same gate as the packages. The Claude steps are background jobs.
class KaiIntentStart(BaseModel):
    request: str = ""


class KaiIntentAnswers(BaseModel):
    intent_id: str = ""        # the job ID from POST /app/api/kai-intent
    answers: List[str] = []    # one per question, in order
    extra: List[str] = []      # "Add something to my trip": added to the request


class KaiIntentConfirm(BaseModel):
    draft_id: str = ""         # from the contract job's result


@app.post("/app/api/kai-intent", dependencies=[Depends(require_console_token)])
def kai_intent_start(body: KaiIntentStart, traveler: dict = Depends(require_traveler)):
    import kai_intent
    return kai_intent.clarify(traveler["traveler_id"], body.request)


@app.post("/app/api/kai-intent/contract", dependencies=[Depends(require_console_token)])
def kai_intent_contract(body: KaiIntentAnswers, traveler: dict = Depends(require_traveler)):
    import kai_intent
    return kai_intent.contract(traveler["traveler_id"], body.intent_id[:64], body.answers[:3], body.extra[:3])


@app.post("/app/api/kai-intent/confirm", dependencies=[Depends(require_console_token)])
def kai_intent_confirm(body: KaiIntentConfirm, traveler: dict = Depends(require_traveler)):
    """Saves the agreed request and returns a package job: poll GET /app/api/kai-packages/{job_id}."""
    import kai_intent
    return kai_intent.confirm(traveler["traveler_id"], body.draft_id[:64])


@app.get("/app/api/kai-intent/{job_id}", dependencies=[Depends(require_console_token)])
def kai_intent_result(job_id: str, traveler: dict = Depends(require_traveler)):
    import kai_intent
    return kai_intent.result(traveler["traveler_id"], job_id[:64])


# InvestigationURL (Event dashboard): redirect to the newest Flight lookup investigation
# (dbops-flightlookup-alarm, the first one Pattern 2 opens) in the Ops Agent web app. The investigation id only exists once the alarm fires, so a stack
# output can't hold it; this looks it up on each click. Read-only Ops Agent calls.
# Gated by the Code Editor token: ?tkn= from the output, or the console/Code Editor cookie.
INVESTIGATION_SPACE = "sql-server-dbops"
INVESTIGATION_ALARM = "dbops-flightlookup-alarm"  # titles are "Alarm HH:MM UTC: <alarm>"


@app.get("/app/investigation")
def open_investigation(request: Request, tkn: str = ""):
    import html
    import console_auth
    import kai_client
    from starlette.responses import HTMLResponse, RedirectResponse
    if not any(console_auth.token_valid(t) for t in (
            tkn, request.cookies.get(console_auth.COOKIE_NAME, ""), request.cookies.get("vscode-tkn", ""))):
        raise HTTPException(status_code=401, detail="Open this link from the Event dashboard (InvestigationURL)")
    space, err = None, None
    try:
        c = kai_client._client("devops-agent")
        space = next((s["agentSpaceId"] for s in c.list_agent_spaces().get("agentSpaces", [])
                      if s.get("name") == INVESTIGATION_SPACE), None)
        tasks = []
        if space:
            tasks = [t for t in c.list_backlog_tasks(agentSpaceId=space).get("tasks", [])
                     if t.get("taskType") == "INVESTIGATION" and str(t.get("title", "")).endswith(": " + INVESTIGATION_ALARM)]
        if tasks:
            task = max(tasks, key=lambda t: str(t.get("createdAt", "")))["taskId"]
            return RedirectResponse(f"https://{space}.aidevops.global.app.aws/investigation/{task}",
                                    status_code=302, headers={"Cache-Control": "no-store"})
    except Exception as e:  # noqa: BLE001
        err = str(e) or type(e).__name__
    if err:
        msg = f"Could not look up the investigation: {err}"
    elif not space:
        msg = f"The {INVESTIGATION_SPACE} Agent Space isn't created yet. Refresh this page in a minute."
    else:
        msg = ("The investigation isn't created yet. It starts a few minutes after the "
               f"{INVESTIGATION_ALARM} alarm fires. Refresh this page in a minute.")
    link = (f'<p><a href="https://{space}.aidevops.global.app.aws/dashboard">Open the {INVESTIGATION_SPACE} '
            f'web app</a></p>') if space else ""
    body = (f"<!doctype html><meta charset=utf-8><title>Investigation</title>"
            f"<body style='font:15px system-ui;margin:2rem'><p>{html.escape(msg)}</p>{link}")
    return HTMLResponse(body, status_code=503 if err else 200, headers={"Cache-Control": "no-store"})


@app.get("/app/api/cars")
def search_cars(location: str = "", car_type: str = "", seats: int = 1,
                days: int = 0, topk: int = 8):
    """Cars tab: rental-car text search over TravelHub.Cars, filtered by type/seats."""
    import db
    try:
        results, ms = db.th_cars(location, car_type, seats, days or None, topk)
        return {"results": results, "count": len(results),
                "latency_ms": ms, "source": "TravelHub.Cars"}
    except Exception as e:
        return {"results": [], "count": 0, "error": str(e)}


# ---------------------------------------------------------------------------
# Serve the Next.js static export under /app (mounted last so API wins).
# ---------------------------------------------------------------------------
from starlette.responses import JSONResponse

_FRONTEND_OUT = os.getenv(
    "FRONTEND_OUT",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend", "out")),
)


@app.get("/")
def _root_redirect():
    return JSONResponse({"status": "Atlas Adventures - open /app/"})


if os.path.isdir(_FRONTEND_OUT):
    app.mount("/app", StaticFiles(directory=_FRONTEND_OUT, html=True), name="ui")


@app.on_event("startup")
def _default_load():
    import threading
    import db
    import faresearch
    threading.Thread(target=faresearch.start_default_load_on_boot, daemon=True).start()
    threading.Thread(target=db.sample_cpu_forever, daemon=True).start()  # SRE chart history


if __name__ == "__main__":
    import uvicorn
    # Loopback only: nginx on this host proxies /app from CloudFront to this port.
    uvicorn.run(app, host=os.getenv("APP_HOST", "127.0.0.1"), port=int(os.getenv("APP_PORT", "8081")))
