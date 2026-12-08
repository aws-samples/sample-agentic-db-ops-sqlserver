"""FareSearch API demo: traffic control and release shipping for the console.

Three scenarios run against TravelHub (objects created by
load_generator/travelhub/07_faresearch_schema.sql):

  seatmap  usp_GetSeatMap         app FareSearch-SeatMap       regression 4.12: UPPER() on the column
  lookup   usp_FindSeatsByFlight  app FareSearch-FlightLookup  regression 4.13: LIKE '%' + @Flight
  hold     usp_HoldSeat           app FareSearchAPI            regression 4.16: NVARCHAR parameters

Traffic: each scenario runs its own pool of tagged worker processes. Each worker
connects with the scenario's application name so Database Insights and Ops
Agent attribute the load to the right app.

Releases: shipping a regression or a fix creates a SQL Server Agent job named
"FareSearch release <version> - <proc>" that recreates the procedure and
records the release in dbo.FareSearchReleaseLog, then starts the job. The
investigation can then trace the plan change back to a real release job.
"""
import logging
import os
import threading
import time
import subprocess

import db

WORKER_PATH = "/tmp/faresearch_worker.py"
LOG = "/tmp/faresearch_load.log"
TAG = "faresearch_worker.py"
MAX_WORKERS_PER_SCENARIO = 40
DB = db.TRAVELHUB_DB

_GOOD_SEATMAP = """CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap
    @FlightNumber VARCHAR(8), @DepartureDate DATE
AS
BEGIN
    SET NOCOUNT ON;
    -- Release 4.12.1 (FS-2291 fix): the column collation is case-insensitive, so '='
    -- already matches regardless of case. Do NOT wrap the column in a function.
    SELECT s.SeatNumber, s.CabinClass, s.FareClass, s.Price, s.Status
    FROM dbo.SeatInventory AS s
    WHERE s.FlightNumber = @FlightNumber
      AND s.DepartureTime >= @DepartureDate
      AND s.DepartureTime <  DATEADD(DAY, 1, @DepartureDate)
      AND s.Status = 'Available'
    ORDER BY s.CabinClass, s.SeatNumber;
END"""

_BAD_SEATMAP = """CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap
    @FlightNumber VARCHAR(8), @DepartureDate DATE
AS
BEGIN
    SET NOCOUNT ON;
    -- Release 4.12 (FS-2291): seat map must match the flight number regardless of case.
    SELECT s.SeatNumber, s.CabinClass, s.FareClass, s.Price, s.Status
    FROM dbo.SeatInventory AS s
    WHERE UPPER(s.FlightNumber) = UPPER(@FlightNumber)
      AND s.DepartureTime >= @DepartureDate
      AND s.DepartureTime <  DATEADD(DAY, 1, @DepartureDate)
      AND s.Status = 'Available'
    ORDER BY s.CabinClass, s.SeatNumber;
END"""

_GOOD_LOOKUP = """CREATE OR ALTER PROCEDURE dbo.usp_FindSeatsByFlight
    @Flight VARCHAR(8), @DepartureDate DATE
AS
BEGIN
    SET NOCOUNT ON;
    -- Release 4.13.1 (FS-2318 fix): build the full flight number from the digits
    -- ('1042' becomes 'RA1042') and compare with '=' so the index can seek.
    DECLARE @FlightNumber VARCHAR(8) =
        CASE WHEN @Flight LIKE '[0-9]%' THEN 'RA' + @Flight ELSE @Flight END;
    SELECT TOP (60) s.FlightNumber, s.SeatNumber, s.CabinClass, s.FareClass, s.Price
    FROM dbo.SeatInventory AS s
    WHERE s.FlightNumber = @FlightNumber
      AND s.DepartureTime >= @DepartureDate
      AND s.DepartureTime <  DATEADD(DAY, 1, @DepartureDate)
      AND s.Status = 'Available'
    ORDER BY s.Price;
END"""

_BAD_LOOKUP = """CREATE OR ALTER PROCEDURE dbo.usp_FindSeatsByFlight
    @Flight VARCHAR(8), @DepartureDate DATE
AS
BEGIN
    SET NOCOUNT ON;
    -- Release 4.13 (FS-2318): let travelers find a flight by its number without the
    -- airline code ('1042').
    SELECT TOP (60) s.FlightNumber, s.SeatNumber, s.CabinClass, s.FareClass, s.Price
    FROM dbo.SeatInventory AS s
    WHERE s.FlightNumber LIKE '%' + @Flight
      AND s.DepartureTime >= @DepartureDate
      AND s.DepartureTime <  DATEADD(DAY, 1, @DepartureDate)
      AND s.Status = 'Available'
    ORDER BY s.Price;
END"""

_GOOD_HOLD = """CREATE OR ALTER PROCEDURE dbo.usp_HoldSeat
    @FlightNumber VARCHAR(8), @DepartureTime DATETIME2(0), @SeatNumber VARCHAR(4)
AS
BEGIN
    SET NOCOUNT ON;
    -- Release 4.16.1 (FS-2355 fix): parameter types match the VARCHAR columns, so
    -- there is no CONVERT_IMPLICIT on the column and the UPDATE seeks.
    UPDATE dbo.SeatInventory SET Status = 'Held'
    WHERE FlightNumber = @FlightNumber
      AND DepartureTime = @DepartureTime
      AND SeatNumber = @SeatNumber
      AND Status = 'Available';
    SELECT @@ROWCOUNT AS SeatsHeld;
END"""

_BAD_HOLD = """CREATE OR ALTER PROCEDURE dbo.usp_HoldSeat
    @FlightNumber NVARCHAR(8), @DepartureTime DATETIME2(0), @SeatNumber NVARCHAR(4)
AS
BEGIN
    SET NOCOUNT ON;
    -- Release 4.16 (FS-2355): accept Unicode flight and seat codes from the partner API.
    UPDATE dbo.SeatInventory SET Status = 'Held'
    WHERE FlightNumber = @FlightNumber
      AND DepartureTime = @DepartureTime
      AND SeatNumber = @SeatNumber
      AND Status = 'Available';
    SELECT @@ROWCOUNT AS SeatsHeld;
END"""

SCENARIOS = {
    "seatmap": {
        "name": "Seat map", "proc": "usp_GetSeatMap", "app": "FareSearch-SeatMap",
        "endpoint": "GET /api/v1/seatmap?flight=ra1042",
        "situation": "A traveler types the flight number in lowercase, for example ra1042.",
        "anti_pattern": "Function on an indexed column",
        "change": "A release wraps the indexed column in UPPER(), and CPU crosses the 80% alarm during a fare sale.",
        "regression": {"version": "4.12", "ticket": "FS-2291", "sql": _BAD_SEATMAP},
        "fix": {"version": "4.12.1", "ticket": "FS-2291", "sql": _GOOD_SEATMAP},
    },
    "lookup": {
        "name": "Flight lookup", "proc": "usp_FindSeatsByFlight", "app": "FareSearch-FlightLookup",
        "endpoint": "GET /api/v1/flights?flight=1042",
        "situation": "A traveler searches by flight number without the airline code, for example 1042.",
        "anti_pattern": "Leading wildcard",
        "change": "A release matches it with LIKE '%' + @Flight, so every call scans the index.",
        "regression": {"version": "4.13", "ticket": "FS-2318", "sql": _BAD_LOOKUP},
        "fix": {"version": "4.13.1", "ticket": "FS-2318", "sql": _GOOD_LOOKUP},
    },
    "hold": {
        "name": "Seat hold", "proc": "usp_HoldSeat", "app": "FareSearchAPI",
        "endpoint": "POST /api/v1/holds {flight, seat}",
        "situation": "A partner holds a seat through the booking API, for example RA1042/14C.",
        "anti_pattern": "Implicit conversion",
        "change": "A release changes the parameters to NVARCHAR while the columns are VARCHAR, so the UPDATE scans the index and seat holds start failing with deadlocks.",
        "regression": {"version": "4.16", "ticket": "FS-2355", "sql": _BAD_HOLD},
        "fix": {"version": "4.16.1", "ticket": "FS-2355", "sql": _GOOD_HOLD},
    },
}

WORKER_SRC = r'''
import os, sys, time, random, pymssql
scenario = sys.argv[1]
app = os.environ["FS_APP"]
end_time = int(os.environ["END_TIME"])
tmin = float(os.environ.get("THINK_MIN", "0.05")); tmax = float(os.environ.get("THINK_MAX", "0.2"))

def connect():
    return pymssql.connect(server=os.environ["DB_HOST"], user=os.environ["DB_USER"],
                           password=os.environ["DB_PASS"], port=int(os.environ["DB_PORT"]),
                           database=os.environ["DB_NAME"], appname=app, autocommit=True)

conn = connect(); cur = conn.cursor()
SAMPLE = ("SELECT TOP (500) FlightNumber, CONVERT(VARCHAR(19), DepartureTime, 120) FROM dbo.FlightSchedule %s ORDER BY NEWID()")
cur.execute(SAMPLE % "WHERE DepartureTime >= SYSUTCDATETIME()")
flights = cur.fetchall()
if not flights:
    cur.execute(SAMPLE % "")
    flights = cur.fetchall()

# Open a new connection for every call. SQL Server keeps running a connection's
# requests on the scheduler it started on, so a few long-lived connections can
# pile onto one or two of the four CPUs and leave the others idle (seen as about
# 50% CPU with 6 workers). A new connection is placed on the least-loaded
# scheduler, which spreads the work across all CPUs.
while time.time() < end_time:
    try:
        try:
            conn.close()
        except Exception:
            pass
        conn = connect(); cur = conn.cursor()
        fn, dep = random.choice(flights)
        if scenario == "seatmap":
            cur.execute("EXEC dbo.usp_GetSeatMap @FlightNumber=%s, @DepartureDate=%s", (fn.lower(), dep[:10]))
        elif scenario == "lookup":
            cur.execute("EXEC dbo.usp_FindSeatsByFlight @Flight=%s, @DepartureDate=%s", (fn[2:], dep[:10]))
        else:
            seat = "%d%s" % (random.randint(1, 43), random.choice("ABCD"))
            cur.execute("EXEC dbo.usp_HoldSeat @FlightNumber=%s, @DepartureTime=%s, @SeatNumber=%s", (fn, dep, seat))
        while True:
            if cur.description:
                cur.fetchall()
            if not cur.nextset():
                break
        time.sleep(random.uniform(tmin, tmax))
    except Exception as e:
        print("worker %s error: %s" % (scenario, e), flush=True)
        time.sleep(2)
        try:
            conn.close()
        except Exception:
            pass
        try:
            conn = connect(); cur = conn.cursor()
        except Exception:
            pass
try:
    conn.close()
except Exception:
    pass
'''


def _scenario(key):
    if key not in SCENARIOS:
        raise ValueError(f"unknown scenario '{key}'")
    return SCENARIOS[key]


def _count(key):
    r = subprocess.run(["pgrep", "-fc", f"{TAG} {key}"], capture_output=True, text=True)
    try:
        return int(r.stdout.strip())
    except ValueError:
        return 0


def start(key, workers=7, think_min=0.05, think_max=0.2, duration_min=120):
    sc = _scenario(key)
    workers = max(1, min(int(workers), MAX_WORKERS_PER_SCENARIO))
    with open(WORKER_PATH, "w") as f:
        f.write(WORKER_SRC)
    c = db._creds()
    env = dict(os.environ)
    env.update({
        "DB_HOST": c["host"], "DB_USER": c["username"], "DB_PASS": c["password"],
        "DB_PORT": str(c["port"]), "DB_NAME": DB, "FS_APP": sc["app"],
        "END_TIME": str(int(time.time()) + duration_min * 60),
        "THINK_MIN": str(think_min), "THINK_MAX": str(think_max),
    })
    logf = open(LOG, "a")
    for _ in range(workers):
        subprocess.Popen(["python3.11", WORKER_PATH, key], env=env,
                         stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(1)
    return {"scenario": key, "started": workers, "running": _count(key),
            "capped_at": MAX_WORKERS_PER_SCENARIO}


def running():
    """FareSearch worker processes per scenario that has any running."""
    out = []
    for k, sc in SCENARIOS.items():
        n = _count(k)
        if n:
            out.append({"key": k, "name": sc["name"], "proc": sc["proc"], "app": sc["app"], "workers": n})
    return out


def stop(key=None):
    keys = [key] if key else list(SCENARIOS)
    for k in keys:
        _scenario(k)
        subprocess.run(["pkill", "-f", f"{TAG} {k}"])
    time.sleep(1)
    return {k: _count(k) for k in keys}


log = logging.getLogger("faresearch")


def ship(key, kind):
    """Ship a regression or fix as a SQL Server Agent job, in the background.

    Creating the job can take longer than CloudFront's origin timeout when the
    instance is CPU-saturated (exactly when a participant clicks Apply fix), so
    the request returns at once and the status card shows the job outcome.
    """
    sc = _scenario(key)
    if kind not in ("regression", "fix"):
        raise ValueError("kind must be 'regression' or 'fix'")
    rel = sc[kind]
    job = f"FareSearch release {rel['version']} - {sc['proc']}"
    threading.Thread(target=_ship_job, args=(sc, kind, rel, job), daemon=True).start()
    return {"scenario": key, "job": job, "version": rel["version"], "kind": kind, "started": True}


def _ship_job(sc, kind, rel, job):
    try:
        _create_and_start_job(sc, kind, rel, job)
    except Exception:
        log.exception("release job %s failed to start", job)


def _create_and_start_job(sc, kind, rel, job):
    definition = rel["sql"].replace("'", "''")
    command = (
        f"EXEC (N'{definition}');\n"
        "INSERT INTO dbo.FareSearchReleaseLog (ProcName, Version, Ticket, Kind) "
        f"VALUES (N'{sc['proc']}', '{rel['version']}', '{rel['ticket']}', '{kind}');"
    )
    conn = db.get_conn_named("msdb")
    conn.autocommit(True)
    cur = conn.cursor()
    try:
        cur.execute("IF EXISTS (SELECT 1 FROM msdb.dbo.sysjobs WHERE name = %s) "
                    "EXEC msdb.dbo.sp_delete_job @job_name = %s", (job, job))
        cur.execute("EXEC msdb.dbo.sp_add_job @job_name = %s, @description = %s",
                    (job, f"{rel['ticket']}: {sc['anti_pattern'] if kind == 'regression' else 'fix'} for {sc['proc']}"))
        cur.execute("EXEC msdb.dbo.sp_add_jobstep @job_name = %s, @step_name = N'Deploy procedure', "
                    "@subsystem = N'TSQL', @database_name = %s, @command = %s", (job, DB, command))
        cur.execute("EXEC msdb.dbo.sp_add_jobserver @job_name = %s", (job,))
        cur.execute("EXEC msdb.dbo.sp_start_job @job_name = %s", (job,))
    finally:
        cur.close()
        conn.close()


def status():
    procs = [sc["proc"] for sc in SCENARIOS.values()]
    releases, stats, jobs = {}, {}, {}
    err = None
    try:
        rows, _ = db._run_db(
            "SELECT ProcName, Version, Ticket, Kind, CONVERT(VARCHAR(19), AppliedAt, 120) AS AppliedAt FROM ("
            " SELECT *, ROW_NUMBER() OVER (PARTITION BY ProcName ORDER BY LogID DESC) rn"
            " FROM dbo.FareSearchReleaseLog) x WHERE rn = 1")
        releases = {r["ProcName"]: r for r in rows}
        rows, _ = db._run_db(
            "SELECT OBJECT_NAME(object_id) AS ProcName, execution_count,"
            " total_logical_reads / NULLIF(execution_count, 0) AS avg_reads,"
            " CAST(total_worker_time / NULLIF(execution_count, 0) / 1000.0 AS DECIMAL(12,2)) AS avg_cpu_ms,"
            " CONVERT(VARCHAR(19), cached_time, 120) AS cached_time"
            " FROM sys.dm_exec_procedure_stats WHERE database_id = DB_ID()"
            " AND OBJECT_NAME(object_id) IN (%s, %s, %s)", tuple(procs))
        stats = {r["ProcName"]: r for r in rows}
        rows, _ = db._run_db(
            "SELECT j.name, h.run_status, CONVERT(VARCHAR(8), h.run_date) AS run_date, h.run_time, h.message"
            " FROM msdb.dbo.sysjobs j OUTER APPLY (SELECT TOP 1 run_status, run_date, run_time, message"
            " FROM msdb.dbo.sysjobhistory WHERE job_id = j.job_id AND step_id = 0"
            " ORDER BY instance_id DESC) h WHERE j.name LIKE 'FareSearch release %'")
        jobs = {r["name"]: r for r in rows}
    except Exception as e:
        err = str(e)
    out = []
    for key, sc in SCENARIOS.items():
        last_job = None
        for kind in ("fix", "regression"):
            name = f"FareSearch release {sc[kind]['version']} - {sc['proc']}"
            if name in jobs:
                j = jobs[name]
                outcome = {1: "succeeded", 0: "failed", 3: "canceled"}.get(j.get("run_status"), "running")
                if last_job is None or (j.get("run_date") or "", j.get("run_time") or 0) > (last_job["run_date"] or "", last_job["run_time"] or 0):
                    last_job = {"job": name, "outcome": outcome, "run_date": j.get("run_date"),
                                "run_time": j.get("run_time"), "message": j.get("message")}
        out.append({
            "key": key, "name": sc["name"], "proc": sc["proc"], "app": sc["app"],
            "endpoint": sc["endpoint"], "situation": sc["situation"], "change": sc["change"], "anti_pattern": sc["anti_pattern"],
            "regression_version": sc["regression"]["version"], "fix_version": sc["fix"]["version"],
            "workers": _count(key), "release": releases.get(sc["proc"]),
            "stats": stats.get(sc["proc"]), "last_job": last_job,
        })
    return {"scenarios": out, "error": err}
