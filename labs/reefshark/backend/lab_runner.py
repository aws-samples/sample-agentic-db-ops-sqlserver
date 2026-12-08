"""Lab console: run the workshop's lab steps from the ReefShark console.

Safety model (same rules as a terminal, fewer ways to get them wrong):
- Fixed allowlist. The browser sends only a step id from STEPS; it never sends a
  command, path, file name, or argument.
- Each step runs a constant command as the Code Editor user (`participant`),
  with the same environment the terminal has (exports from ~/.bashrc and
  ~/.dbops_env). Nothing from the request is interpolated into the command.
- One job at a time. A lock covers both the "is anything running?" check and the
  launch; a second request gets HTTP 409.
- Output goes to a log file per step; the status endpoint returns its tail.
- Jobs run in their own process group, survive console restarts
  (load-runner.service uses KillMode=process), and are killed after MAX_RUNTIME.
"""
import json
import os
import pwd
import signal
import subprocess
import threading
import time

LAB_USER = os.getenv("LAB_USER", "participant")
HOME = f"/home/{LAB_USER}"
WORKSHOP = os.getenv("WORKSHOP_DIR", "/workshop")
STATE_DIR = "/tmp/lab-console"
STATE_FILE = os.path.join(STATE_DIR, "state.json")
MAX_RUNTIME = 30 * 60
LOG_TAIL_LINES = 80

REEFSHARK = f"{WORKSHOP}/labs/reefshark"
DEVOPS = f"{WORKSHOP}/deployment/devops-agent"
REMEDIATION = f"{WORKSHOP}/labs/remediation"

# id -> (lab, title, working directory, constant command, note shown in the UI)
STEPS = {
    "rag-01-database": ("Agentic RAG search", "Create the TravelAI database", REEFSHARK,
                        "python3 run_sql_file.py load_generator/travelai/01_create_database.sql",
                        "Creates TravelAI tables, full-text catalog, and seed data."),
    "rag-02-search-procs": ("Agentic RAG search", "Create the search procedures", REEFSHARK,
                            "python3 run_sql_file.py load_generator/travelai/02_create_search_procedures.sql",
                            "usp_SearchSQL, usp_SearchLIKE, usp_SearchFreetext, usp_TravelSearch, usp_SearchVector."),
    "rag-03-embedding-proxy": ("Agentic RAG search", "Deploy the embedding proxy", REEFSHARK,
                               "python3 load_generator/travelai/03_deploy_embedding_proxy.py",
                               "Lambda behind a private API Gateway; registers the external model in TravelAI."),
    "rag-04-populate-vectors": ("Agentic RAG search", "Populate vectors", REEFSHARK,
                                "python3 run_sql_file.py load_generator/travelai/04_populate_vectors.sql",
                                "Generates embeddings with AI_GENERATE_EMBEDDINGS."),
    "rag-05-vector-index": ("Agentic RAG search", "Create the vector index", REEFSHARK,
                            "python3 run_sql_file.py load_generator/travelai/05_create_vector_index.sql", ""),
    "rag-06-semantic-test": ("Agentic RAG search", "Test semantic search", REEFSHARK,
                             "python3 run_sql_file.py load_generator/travelai/06_test_semantic_search.sql", ""),
    "rag-07-hybrid-search": ("Agentic RAG search", "Create hybrid search", REEFSHARK,
                             "python3 run_sql_file.py load_generator/travelai/07_create_hybrid_search.sql", ""),
    "ops-agent-space": ("AWS Ops Agent", "Set up the Agent Space", DEVOPS,
                        "./setup_agent_space.sh",
                        "Creates the sql-server-dbops Agent Space with the pre-provisioned roles."),
    "ops-gateway": ("AWS Ops Agent", "Deploy the AgentCore Gateway and tool Lambdas", DEVOPS,
                    "./deploy_gateway.sh",
                    "Deploys dbops-health-tools and dbops-query-tools behind dbops-mcp-gateway."),
    "remediation-guardrail": ("Autonomous remediation", "Create the Bedrock guardrail", REMEDIATION,
                              "python3 setup_guardrail.py",
                              "Writes the guardrail id to ~/.dbops_env."),
    "remediation-approval": ("Autonomous remediation", "Set up the approval workflow", REMEDIATION,
                             "python3 setup_approval_workflow.py",
                             "DynamoDB table, approval Lambda, HTTP API, and SNS topic; writes ~/.dbops_env."),
}

# Fixed preamble: load the terminal's exported variables (no command substitution).
_PREAMBLE = (
    "set -a; "
    "source <(grep -E '^export [A-Za-z_][A-Za-z0-9_]*=' \"$HOME/.bashrc\" 2>/dev/null); "
    "[ -f \"$HOME/.dbops_env\" ] && source \"$HOME/.dbops_env\"; "
    "set +a; "
)

_lock = threading.Lock()
_state = {"current": None, "history": {}}   # history: step -> last run record


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError, TypeError):
        return False


def _watch_orphan(rec):
    """Track a job started before a console restart until its process exits."""
    while _pid_alive(rec["pid"]):
        time.sleep(3)
    with _lock:
        rec["status"] = "finished (exit code unknown: console restarted)"
        rec["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _state["current"] = None
        _save_state()


def _load_state():
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        _state["history"] = data.get("history", {})
    except (OSError, ValueError):
        return
    for rec in _state["history"].values():
        if rec.get("status") == "running":
            if _pid_alive(rec.get("pid")):
                _state["current"] = rec        # still running: keep the one-job guard
                threading.Thread(target=_watch_orphan, args=(rec,), daemon=True).start()
            else:
                rec["status"] = "finished (exit code unknown: console restarted)"


def _save_state():
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"history": _state["history"]}, f)
    os.replace(tmp, STATE_FILE)


def _log_path(step_id):
    return os.path.join(STATE_DIR, f"{step_id}.log")


def _tail(path, n=LOG_TAIL_LINES):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            lines = f.read().decode("utf-8", "replace").splitlines()
        return "\n".join(lines[-n:])
    except OSError:
        return ""


def list_steps():
    out = []
    for sid, (lab, title, _cwd, _cmd, note) in STEPS.items():
        last = _state["history"].get(sid)
        out.append({"id": sid, "lab": lab, "title": title, "note": note,
                    "last": {k: last.get(k) for k in ("status", "exit_code", "started", "finished")} if last else None})
    cur = _state["current"]
    return {"steps": out, "running": cur["step"] if cur else None}


def run(step_id):
    """Start a step. Returns (http_status, body)."""
    if step_id not in STEPS:
        return 404, {"error": "unknown step"}
    with _lock:
        cur = _state["current"]
        if cur is not None:
            return 409, {"error": f"'{STEPS[cur['step']][1]}' is still running; wait for it to finish."}
        lab, title, cwd, cmd, _note = STEPS[step_id]
        if not os.path.isdir(cwd):
            return 409, {"error": f"working directory {cwd} does not exist on this host"}
        os.makedirs(STATE_DIR, exist_ok=True)
        log = open(_log_path(step_id), "w")
        log.write(f"$ cd {cwd} && {cmd}\n\n")
        log.flush()
        env = {"HOME": HOME, "USER": LAB_USER, "LOGNAME": LAB_USER, "SHELL": "/bin/bash",
               "PATH": f"/usr/local/bin:/usr/bin:/bin:{HOME}/.local/bin",
               "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1"}
        for k in ("AWS_REGION", "AWSREGION", "AWS_DEFAULT_REGION", "DB_SECRET_ID", "DB_INSTANCE_ID"):
            if os.environ.get(k):
                env[k] = os.environ[k]
        # Drop to the lab user (the console service runs as root).
        drop = {}
        if os.geteuid() == 0:
            pw = pwd.getpwnam(LAB_USER)
            drop = {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}
        try:
            proc = subprocess.Popen(
                ["/bin/bash", "-c", _PREAMBLE + "exec " + cmd],
                cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True, **drop)
        except OSError as e:
            log.write(f"failed to start: {e}\n")
            log.close()
            return 500, {"error": "failed to start the step; see the step log"}
        rec = {"step": step_id, "pid": proc.pid, "status": "running", "exit_code": None,
               "started": time.strftime("%Y-%m-%d %H:%M:%S"), "finished": None}
        _state["current"] = rec
        _state["history"][step_id] = rec
        _save_state()
        threading.Thread(target=_wait, args=(proc, rec, log), daemon=True).start()
    return 202, {"started": step_id, "title": title}


def _wait(proc, rec, log):
    try:
        rc = proc.wait(timeout=MAX_RUNTIME)
        rec["status"] = "succeeded" if rc == 0 else "failed"
        rec["exit_code"] = rc
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        proc.wait()
        rec["status"] = "timed out"
        rec["exit_code"] = proc.returncode
    finally:
        rec["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        log.close()
        with _lock:
            _state["current"] = None
            _save_state()


def status(step_id=None):
    """Current job plus the log tail of the requested (or running) step."""
    cur = _state["current"]
    sid = step_id if step_id in STEPS else (cur["step"] if cur else None)
    return {"running": cur["step"] if cur else None,
            "step": sid,
            "last": _state["history"].get(sid) if sid else None,
            "log": _tail(_log_path(sid)) if sid else ""}


_load_state()
