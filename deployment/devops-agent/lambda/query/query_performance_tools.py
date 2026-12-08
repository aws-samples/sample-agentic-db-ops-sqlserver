import re
import boto3
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Any
def tool(fn): return fn  # stub for Lambda
from config.settings import DB_INSTANCE_ID, DB_SECRET_ID, AWS_REGION, SNS_TOPIC_NAME
from shared_utils import db_cursor, fetch_all, send_notification


def _validate_int(value, name, min_val=1, max_val=10000):
    """Validate and clamp an integer parameter to a safe range."""
    val = int(value)
    if val < min_val or val > max_val:
        raise ValueError(f"{name} must be between {min_val} and {max_val}")
    return val


_ORDER_BY_METRICS = {
    "cpu": "qrs.avg_cpu_time DESC",
    "duration": "qrs.avg_duration DESC",
    "io": "qrs.avg_logical_io_reads DESC",
    "memory": "qrs.avg_query_max_used_memory DESC",
}

_CACHE_ORDER_BY_METRICS = {
    "cpu": "qs.total_worker_time DESC",
    "duration": "qs.total_elapsed_time DESC",
    "reads": "qs.total_logical_reads DESC",
    "writes": "qs.total_logical_writes DESC",
}


# ===== QUERY STORE TOOLS =====

@tool
def check_query_store_enabled() -> Dict[str, Any]:
    """Check if Query Store is enabled and get configuration"""
    try:
        with db_cursor() as cursor:
            cursor.execute("""
                SELECT actual_state_desc, readonly_reason, desired_state_desc,
                       current_storage_size_mb, max_storage_size_mb, query_capture_mode_desc
                FROM sys.database_query_store_options
            """)
            row = cursor.fetchone()
        if row:
            return {
                'enabled': row[0] in ('READ_WRITE', 'READ_ONLY'), 'state': row[0],
                'readonly_reason': row[1], 'desired_state': row[2],
                'storage_used_mb': row[3], 'storage_max_mb': row[4], 'capture_mode': row[5]
            }
        return {'enabled': False, 'error': 'Query Store not configured'}
    except Exception as e:
        return {'enabled': False, 'error': str(e)}


@tool
def get_query_store_top_queries(hours_back: int = 24, top_n: int = 10, metric: str = "cpu") -> Dict[str, Any]:
    """Get top resource-consuming queries from Query Store. Metric: cpu, duration, io, memory"""
    try:
        hours_back = _validate_int(hours_back, "hours_back", 1, 8760)
        top_n = _validate_int(top_n, "top_n", 1, 100)
        order_by = _ORDER_BY_METRICS.get(metric, _ORDER_BY_METRICS["cpu"])
        with db_cursor() as cursor:
            cursor.execute(
                """
                SELECT TOP %d
                    qsq.query_id, SUBSTRING(CAST(qst.query_sql_text AS NVARCHAR(MAX)), 1, 500) as query_text,
                    qrs.avg_cpu_time / 1000 as avg_cpu_ms, qrs.avg_duration / 1000 as avg_duration_ms,
                    qrs.avg_logical_io_reads, qrs.avg_query_max_used_memory * 8 / 1024 as avg_memory_mb,
                    qrs.count_executions, qrs.last_execution_time
                FROM sys.query_store_query qsq
                JOIN sys.query_store_query_text qst ON qsq.query_text_id = qst.query_text_id
                JOIN sys.query_store_plan qp ON qsq.query_id = qp.query_id
                JOIN sys.query_store_runtime_stats qrs ON qp.plan_id = qrs.plan_id
                JOIN sys.query_store_runtime_stats_interval qrsi ON qrs.runtime_stats_interval_id = qrsi.runtime_stats_interval_id
                WHERE qrsi.start_time >= DATEADD(hour, -%d, GETUTCDATE())
                ORDER BY """
                + order_by,
                (top_n, hours_back),
            )
            results = fetch_all(cursor)
        return {'queries': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_query_store_regressed_queries(hours_back: int = 24, recent_minutes: int = 60, metric: str = "cpu") -> Dict[str, Any]:
    """Detect queries and stored procedures whose recent cost per execution regressed versus their baseline.

    Stored procedures are compared at object level, so a changed procedure definition
    (new statement text, which Query Store tracks as a new query_id) is still detected.
    Reports when the current statement was first compiled and the plan operators before and after.
    """
    try:
        hours_back = _validate_int(hours_back, "hours_back", 1, 8760)
        recent_minutes = _validate_int(recent_minutes, "recent_minutes", 15, 1440)
        col = {"cpu": "avg_cpu_time", "duration": "avg_duration", "io": "avg_logical_io_reads",
               "reads": "avg_logical_io_reads"}.get(str(metric or "cpu").lower(), "avg_cpu_time")
        scale = 1.0 if col == "avg_logical_io_reads" else 1000.0
        with db_cursor() as cursor:
            cursor.execute(
                f"""
                WITH rs AS (
                    SELECT CASE WHEN q.object_id > 0 THEN -q.object_id ELSE q.query_id END AS grp,
                           q.object_id, q.query_id, p.plan_id,
                           CASE WHEN i.start_time >= DATEADD(minute, -%d, SYSUTCDATETIME()) THEN 1 ELSE 0 END AS is_recent,
                           r.count_executions AS n, CAST(r.{col} AS FLOAT) AS v
                    FROM sys.query_store_runtime_stats r
                    JOIN sys.query_store_runtime_stats_interval i ON i.runtime_stats_interval_id = r.runtime_stats_interval_id
                    JOIN sys.query_store_plan p ON p.plan_id = r.plan_id
                    JOIN sys.query_store_query q ON q.query_id = p.query_id
                    WHERE i.start_time >= DATEADD(hour, -%d, SYSUTCDATETIME())
                ), agg AS (
                    SELECT grp, MAX(object_id) AS object_id,
                           SUM(CASE WHEN is_recent = 1 THEN n ELSE 0 END) AS recent_execs,
                           SUM(CASE WHEN is_recent = 0 THEN n ELSE 0 END) AS baseline_execs,
                           SUM(CASE WHEN is_recent = 1 THEN v * n ELSE 0 END) / NULLIF(SUM(CASE WHEN is_recent = 1 THEN n ELSE 0 END), 0) AS recent_avg,
                           SUM(CASE WHEN is_recent = 0 THEN v * n ELSE 0 END) / NULLIF(SUM(CASE WHEN is_recent = 0 THEN n ELSE 0 END), 0) AS baseline_avg,
                           COUNT(DISTINCT plan_id) AS plan_count
                    FROM rs GROUP BY grp
                )
                SELECT TOP 10 grp, object_id,
                       OBJECT_SCHEMA_NAME(object_id) + '.' + OBJECT_NAME(object_id) AS object_name,
                       recent_execs, baseline_execs, recent_avg, baseline_avg, plan_count
                FROM agg
                WHERE recent_execs > 0 AND baseline_execs > 0 AND recent_avg > baseline_avg * 1.5
                ORDER BY (recent_avg - baseline_avg) * recent_execs DESC
                """,
                (recent_minutes, hours_back),
            )
            rows = fetch_all(cursor)
            results = []
            for r in rows:
                where = "q.object_id = %d" % int(r["object_id"]) if r["object_id"] else "q.query_id = %d" % int(r["grp"])
                cursor.execute(
                    f"""
                    SELECT q.query_id, q.initial_compile_start_time, q.last_execution_time, p.plan_id,
                           SUBSTRING(qt.query_sql_text, 1, 700) AS query_text, p.query_plan
                    FROM sys.query_store_query q
                    JOIN sys.query_store_query_text qt ON qt.query_text_id = q.query_text_id
                    JOIN sys.query_store_plan p ON p.query_id = q.query_id
                    WHERE {where}
                    ORDER BY q.initial_compile_start_time
                    """
                )
                versions = fetch_all(cursor)
                first, last = versions[0], versions[-1]

                def ops(plan_xml):
                    found = re.findall(r'PhysicalOp="([^"]+)"[^>]*>(?:(?!<RelOp).)*?Index="\[([^\]]+)\]"', plan_xml or "", re.S)
                    return sorted({f"{op} ({ix})" for op, ix in found}) or sorted(set(re.findall(r'PhysicalOp="([^"]+)"', plan_xml or "")))

                unit = "reads" if scale == 1.0 else "ms"
                results.append({
                    "object_name": r["object_name"],
                    "metric": metric,
                    f"baseline_avg_{unit}": round(r["baseline_avg"] / scale, 3),
                    f"recent_avg_{unit}": round(r["recent_avg"] / scale, 3),
                    "regression_factor": round(r["recent_avg"] / r["baseline_avg"], 1) if r["baseline_avg"] else None,
                    "baseline_executions": r["baseline_execs"],
                    "recent_executions": r["recent_execs"],
                    "statement_changed": len({v["query_id"] for v in versions}) > 1,
                    "current_statement_first_compiled": last["initial_compile_start_time"],
                    "current_query_id": last["query_id"],
                    "current_plan_id": last["plan_id"],
                    "current_statement": last["query_text"],
                    "plan_operators_before": ops(first["query_plan"]),
                    "plan_operators_now": ops(last["query_plan"]),
                })
        return {"regressed_queries": results, "count": len(results),
                "window": {"recent_minutes": recent_minutes, "baseline_hours": hours_back}}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_query_store_wait_stats(query_id: int = None, hours_back: int = 24) -> Dict[str, Any]:
    """Get wait statistics from Query Store for specific query or all queries"""
    try:
        hours_back = _validate_int(hours_back, "hours_back", 1, 8760)
        with db_cursor() as cursor:
            if query_id is not None:
                query_id = _validate_int(query_id, "query_id", 0, 2**31)
                cursor.execute(
                    """
                    SELECT TOP 20 qp.query_id, qsws.wait_category_desc, qsws.avg_query_wait_time_ms,
                           qsws.total_query_wait_time_ms, qsws.execution_type_desc
                    FROM sys.query_store_wait_stats qsws
                    JOIN sys.query_store_plan qp ON qsws.plan_id = qp.plan_id
                    JOIN sys.query_store_runtime_stats_interval qrsi ON qsws.runtime_stats_interval_id = qrsi.runtime_stats_interval_id
                    WHERE qrsi.start_time >= DATEADD(hour, -%d, GETUTCDATE()) AND qp.query_id = %d
                    ORDER BY qsws.avg_query_wait_time_ms DESC
                    """,
                    (hours_back, query_id),
                )
            else:
                cursor.execute(
                    """
                    SELECT TOP 20 qp.query_id, qsws.wait_category_desc, qsws.avg_query_wait_time_ms,
                           qsws.total_query_wait_time_ms, qsws.execution_type_desc
                    FROM sys.query_store_wait_stats qsws
                    JOIN sys.query_store_plan qp ON qsws.plan_id = qp.plan_id
                    JOIN sys.query_store_runtime_stats_interval qrsi ON qsws.runtime_stats_interval_id = qrsi.runtime_stats_interval_id
                    WHERE qrsi.start_time >= DATEADD(hour, -%d, GETUTCDATE())
                    ORDER BY qsws.avg_query_wait_time_ms DESC
                    """,
                    (hours_back,),
                )
            results = fetch_all(cursor)
        return {'wait_stats': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_query_execution_history(query_id: int, hours_back: int = 168) -> Dict[str, Any]:
    """Get execution history timeline for a specific query (up to 7 days)"""
    try:
        query_id = _validate_int(query_id, "query_id", 0, 2**31)
        hours_back = _validate_int(hours_back, "hours_back", 1, 8760)
        with db_cursor() as cursor:
            cursor.execute(
                """
                SELECT qrsi.start_time, qrsi.end_time, qrs.count_executions,
                       qrs.avg_cpu_time / 1000 as avg_cpu_ms, qrs.avg_duration / 1000 as avg_duration_ms,
                       qrs.avg_logical_io_reads, qrs.avg_query_max_used_memory * 8 / 1024 as avg_memory_mb
                FROM sys.query_store_runtime_stats qrs
                JOIN sys.query_store_runtime_stats_interval qrsi ON qrs.runtime_stats_interval_id = qrsi.runtime_stats_interval_id
                JOIN sys.query_store_plan qp ON qrs.plan_id = qp.plan_id
                WHERE qp.query_id = %d AND qrsi.start_time >= DATEADD(hour, -%d, GETUTCDATE())
                ORDER BY qrsi.start_time
                """,
                (query_id, hours_back),
            )
            results = fetch_all(cursor)
        return {'timeline': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_query_store_plan_summary(query_id: int) -> Dict[str, Any]:
    """Get execution plan summary for a specific query"""
    try:
        query_id = _validate_int(query_id, "query_id", 0, 2**31)
        with db_cursor() as cursor:
            cursor.execute(
                """
                SELECT qp.plan_id, qp.is_forced_plan, qrs.avg_cpu_time / 1000 as avg_cpu_ms,
                       qrs.avg_duration / 1000 as avg_duration_ms, qrs.count_executions,
                       qrs.first_execution_time, qrs.last_execution_time
                FROM sys.query_store_plan qp
                JOIN sys.query_store_runtime_stats qrs ON qp.plan_id = qrs.plan_id
                WHERE qp.query_id = %d
                ORDER BY qrs.avg_cpu_time DESC
                """,
                (query_id,),
            )
            results = fetch_all(cursor)
        return {'plans': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


# ===== DMV TOOLS =====

@tool
def get_slow_queries(threshold_seconds: int = 5) -> Dict[str, Any]:
    """Get currently running slow queries from sys.dm_exec_requests"""
    try:
        threshold_seconds = _validate_int(threshold_seconds, "threshold_seconds", 0, 86400)
        with db_cursor() as cursor:
            cursor.execute(
                """
                SELECT TOP 10 r.session_id, r.status, r.command, r.cpu_time,
                       r.total_elapsed_time / 1000 as elapsed_seconds, r.logical_reads, r.writes, r.blocking_session_id,
                       SUBSTRING(st.text, (r.statement_start_offset/2)+1,
                           ((CASE r.statement_end_offset WHEN -1 THEN DATALENGTH(st.text) ELSE r.statement_end_offset END - r.statement_start_offset)/2) + 1) AS query_text
                FROM sys.dm_exec_requests r
                CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) st
                WHERE r.session_id > 50 AND r.total_elapsed_time / 1000 > %d
                ORDER BY r.total_elapsed_time DESC
                """,
                (threshold_seconds,),
            )
            results = fetch_all(cursor)
        return {'slow_queries': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_blocking_sessions() -> Dict[str, Any]:
    """Get blocking sessions and what they're blocking"""
    try:
        with db_cursor() as cursor:
            cursor.execute("""
            SELECT blocking.session_id AS blocking_session_id, blocked.session_id AS blocked_session_id,
                   blocking_text.text AS blocking_query, blocked_text.text AS blocked_query,
                   blocked.wait_time / 1000 AS wait_seconds, blocked.wait_type
            FROM sys.dm_exec_requests blocked
            INNER JOIN sys.dm_exec_requests blocking ON blocked.blocking_session_id = blocking.session_id
            CROSS APPLY sys.dm_exec_sql_text(blocking.sql_handle) blocking_text
            CROSS APPLY sys.dm_exec_sql_text(blocked.sql_handle) blocked_text
            WHERE blocked.blocking_session_id > 0
            """)
            results = fetch_all(cursor)
        return {'blocking_sessions': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_query_plan_from_cache(query_fragment: str) -> Dict[str, Any]:
    """Get execution plan from plan cache for queries matching the fragment"""
    try:
        with db_cursor() as cursor:
            cursor.execute(
                """
                SELECT TOP 5 SUBSTRING(st.text, 1, 500) as query_text, qs.execution_count,
                       qs.total_worker_time / 1000 as total_cpu_ms, qs.total_elapsed_time / 1000 as total_duration_ms,
                       qs.total_logical_reads, qs.total_logical_writes,
                       CAST(qp.query_plan AS NVARCHAR(MAX)) as execution_plan_xml
                FROM sys.dm_exec_query_stats qs
                CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
                CROSS APPLY sys.dm_exec_query_plan(qs.plan_handle) qp
                WHERE st.text LIKE %s
                ORDER BY qs.total_worker_time DESC
                """,
                ('%' + query_fragment + '%',),
            )
            results = fetch_all(cursor)
        for result in results:
            if result.get('execution_plan_xml'):
                result['execution_plan_xml'] = result['execution_plan_xml'][:1000] + '...(truncated)'
        return {'plans': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_expensive_queries_from_cache(top_n: int = 10, metric: str = "cpu") -> Dict[str, Any]:
    """Get top expensive queries from plan cache (since last restart). Metric: cpu, duration, reads, writes"""
    try:
        top_n = _validate_int(top_n, "top_n", 1, 100)
        order_by = _CACHE_ORDER_BY_METRICS.get(metric, _CACHE_ORDER_BY_METRICS["cpu"])
        with db_cursor() as cursor:
            cursor.execute(
                """
                SELECT TOP %d SUBSTRING(st.text, 1, 500) as query_text, qs.execution_count,
                       qs.total_worker_time / 1000 as total_cpu_ms, qs.total_elapsed_time / 1000 as total_duration_ms,
                       qs.total_logical_reads, qs.total_logical_writes, qs.creation_time, qs.last_execution_time
                FROM sys.dm_exec_query_stats qs
                CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
                ORDER BY """
                + order_by,
                (top_n,),
            )
            results = fetch_all(cursor)
        return {'queries': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def suggest_indexes(table_name: str = None) -> Dict[str, Any]:
    """Get missing index recommendations from DMVs with CREATE INDEX statements"""
    try:
        with db_cursor() as cursor:
            if table_name is not None:
                cursor.execute(
                    """
                    SELECT TOP 10 OBJECT_NAME(d.object_id, d.database_id) AS table_name,
                           d.equality_columns, d.inequality_columns, d.included_columns,
                           s.avg_total_user_cost * s.avg_user_impact * (s.user_seeks + s.user_scans) AS improvement_measure,
                           'CREATE INDEX IX_' + OBJECT_NAME(d.object_id, d.database_id) + '_' +
                               REPLACE(REPLACE(REPLACE(ISNULL(d.equality_columns, ''), ', ', '_'), '[', ''), ']', '') +
                               CASE WHEN d.inequality_columns IS NOT NULL THEN '_' +
                                   REPLACE(REPLACE(REPLACE(d.inequality_columns, ', ', '_'), '[', ''), ']', '') ELSE '' END +
                           ' ON ' + d.statement + ' (' +
                               ISNULL(d.equality_columns, '') +
                               CASE WHEN d.equality_columns IS NOT NULL AND d.inequality_columns IS NOT NULL THEN ', ' ELSE '' END +
                               ISNULL(d.inequality_columns, '') + ')' +
                               CASE WHEN d.included_columns IS NOT NULL THEN ' INCLUDE (' + d.included_columns + ')' ELSE '' END
                           AS create_index_statement,
                           s.user_seeks, s.user_scans, s.last_user_seek, s.last_user_scan
                    FROM sys.dm_db_missing_index_details d
                    INNER JOIN sys.dm_db_missing_index_groups g ON d.index_handle = g.index_handle
                    INNER JOIN sys.dm_db_missing_index_group_stats s ON g.index_group_handle = s.group_handle
                    WHERE d.database_id = DB_ID() AND OBJECT_NAME(d.object_id, d.database_id) = %s
                    ORDER BY improvement_measure DESC
                    """,
                    (table_name,),
                )
            else:
                cursor.execute("""
                    SELECT TOP 10 OBJECT_NAME(d.object_id, d.database_id) AS table_name,
                           d.equality_columns, d.inequality_columns, d.included_columns,
                           s.avg_total_user_cost * s.avg_user_impact * (s.user_seeks + s.user_scans) AS improvement_measure,
                           'CREATE INDEX IX_' + OBJECT_NAME(d.object_id, d.database_id) + '_' +
                               REPLACE(REPLACE(REPLACE(ISNULL(d.equality_columns, ''), ', ', '_'), '[', ''), ']', '') +
                               CASE WHEN d.inequality_columns IS NOT NULL THEN '_' +
                                   REPLACE(REPLACE(REPLACE(d.inequality_columns, ', ', '_'), '[', ''), ']', '') ELSE '' END +
                           ' ON ' + d.statement + ' (' +
                               ISNULL(d.equality_columns, '') +
                               CASE WHEN d.equality_columns IS NOT NULL AND d.inequality_columns IS NOT NULL THEN ', ' ELSE '' END +
                               ISNULL(d.inequality_columns, '') + ')' +
                               CASE WHEN d.included_columns IS NOT NULL THEN ' INCLUDE (' + d.included_columns + ')' ELSE '' END
                           AS create_index_statement,
                           s.user_seeks, s.user_scans, s.last_user_seek, s.last_user_scan
                    FROM sys.dm_db_missing_index_details d
                    INNER JOIN sys.dm_db_missing_index_groups g ON d.index_handle = g.index_handle
                    INNER JOIN sys.dm_db_missing_index_group_stats s ON g.index_group_handle = s.group_handle
                    WHERE d.database_id = DB_ID()
                    ORDER BY improvement_measure DESC
                """)
            results = fetch_all(cursor)
        return {'missing_indexes': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_index_usage() -> Dict[str, Any]:
    """Get index usage statistics to identify unused indexes"""
    try:
        with db_cursor() as cursor:
            cursor.execute("""
            SELECT TOP 20 OBJECT_NAME(s.object_id) AS table_name, i.name AS index_name,
                   s.user_seeks, s.user_scans, s.user_lookups, s.user_updates,
                   CASE WHEN s.user_seeks + s.user_scans + s.user_lookups = 0 THEN 'UNUSED'
                        WHEN s.user_updates > (s.user_seeks + s.user_scans + s.user_lookups) * 10 THEN 'EXPENSIVE'
                        ELSE 'USED' END AS usage_status
            FROM sys.dm_db_index_usage_stats s
            INNER JOIN sys.indexes i ON s.object_id = i.object_id AND s.index_id = i.index_id
            WHERE s.database_id = DB_ID() AND OBJECTPROPERTY(s.object_id, 'IsUserTable') = 1
            ORDER BY s.user_updates DESC
            """)
            results = fetch_all(cursor)
        return {'index_usage': results, 'count': len(results)}
    except Exception as e:
        return {'error': str(e)}


# ===== CODE CHANGES =====

@tool
def get_recent_code_changes(hours_back: int = 24) -> Dict[str, Any]:
    """List stored procedures modified recently and the SQL Server Agent jobs that ran in the
    same window, so a plan or performance change can be tied to the deployment that caused it."""
    try:
        hours_back = _validate_int(hours_back, 'hours_back', 1, 720)
        with db_cursor() as cursor:
            cursor.execute("""
            SELECT SCHEMA_NAME(schema_id) + '.' + name AS object_name, type_desc,
                   create_date, modify_date
            FROM sys.objects
            WHERE type IN ('P', 'FN', 'IF', 'TF', 'V', 'TR')
              AND is_ms_shipped = 0
              AND modify_date >= DATEADD(HOUR, -%d, GETDATE())
            ORDER BY modify_date DESC
            """ % hours_back)
            objects = fetch_all(cursor)
            cursor.execute("""
            SELECT TOP 50 j.name AS job_name, j.description,
                   DATEADD(SECOND, (h.run_time / 10000) * 3600 + ((h.run_time / 100) %% 100) * 60 + (h.run_time %% 100), CONVERT(DATETIME, CONVERT(CHAR(8), h.run_date), 112)) AS run_at,
                   CASE h.run_status WHEN 1 THEN 'succeeded' WHEN 0 THEN 'failed'
                        WHEN 3 THEN 'canceled' ELSE 'other' END AS outcome,
                   LEFT(s.command, 400) AS step_command
            FROM msdb.dbo.sysjobs j
            JOIN msdb.dbo.sysjobhistory h ON h.job_id = j.job_id AND h.step_id = 0
            LEFT JOIN msdb.dbo.sysjobsteps s ON s.job_id = j.job_id AND s.step_id = 1
            WHERE DATEADD(SECOND, (h.run_time / 10000) * 3600 + ((h.run_time / 100) %% 100) * 60 + (h.run_time %% 100), CONVERT(DATETIME, CONVERT(CHAR(8), h.run_date), 112)) >= DATEADD(HOUR, -%d, GETDATE())
            ORDER BY run_at DESC
            """ % hours_back)
            jobs = fetch_all(cursor)
        return {'hours_back': hours_back, 'modified_objects': objects, 'agent_jobs': jobs,
                'note': 'Server times are SQL Server local time (UTC on RDS).'}
    except Exception as e:
        return {'error': str(e)}


@tool
def get_procedure_definition(procedure_name: str) -> Dict[str, Any]:
    """Return the current T-SQL definition and modify date of a stored procedure or function,
    for example dbo.usp_GetSeatMap, to find non-sargable predicates or type mismatches."""
    try:
        name = (procedure_name or '').strip()
        if not name or len(name) > 256:
            return {'error': 'procedure_name is required'}
        with db_cursor() as cursor:
            cursor.execute("""
            SELECT SCHEMA_NAME(o.schema_id) + '.' + o.name AS object_name, o.type_desc,
                   o.modify_date, OBJECT_DEFINITION(o.object_id) AS definition
            FROM sys.objects o WHERE o.object_id = OBJECT_ID(%s)
            """, (name,))
            rows = fetch_all(cursor)
        if not rows:
            return {'error': f'object not found: {name}'}
        return rows[0]
    except Exception as e:
        return {'error': str(e)}


# ===== SNS =====

@tool
def send_email_notification(subject: str, message: str, severity: str = "INFO") -> Dict[str, Any]:
    """Send an email notification via SNS. Severity: INFO, WARNING, CRITICAL"""
    return send_notification(subject, message, severity, agent_name="Query Performance Agent")
