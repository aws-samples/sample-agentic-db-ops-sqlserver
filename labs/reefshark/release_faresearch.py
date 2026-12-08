"""Ship the FareSearch releases that contain the T-SQL anti-patterns.

Run by setup_travelhub.sh after 07_faresearch_schema.sql so the buggy
procedures are already live, and their SQL Server Agent release jobs are in
msdb history, before participants start traffic. Safe to re-run: a procedure
whose latest release is a fix is left alone. 07_faresearch_schema.sql puts the
baseline code back on every run, so a regression is shipped again otherwise.

Usage: python3 release_faresearch.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
import db           # noqa: E402
import faresearch   # noqa: E402


def latest_kind(proc):
    rows, _ = db._run_db(
        "SELECT TOP 1 Kind FROM dbo.FareSearchReleaseLog WHERE ProcName = %s ORDER BY LogID DESC", (proc,))
    return rows[0]["Kind"] if rows else None


def main():
    for key, sc in faresearch.SCENARIOS.items():
        kind = latest_kind(sc["proc"])
        if kind == "fix":
            print(f"{sc['proc']}: latest release is a fix; leaving it alone")
            continue
        rel = sc["regression"]
        job = f"FareSearch release {rel['version']} - {sc['proc']}"
        faresearch._create_and_start_job(sc, "regression", rel, job)
        print(f"{sc['proc']}: shipped release {rel['version']} ({rel['ticket']}) via SQL Server Agent job '{job}'")


if __name__ == "__main__":
    main()
