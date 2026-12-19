# Updated: 2026-07-31.
from strands import Agent, tool
from strands.models import BedrockModel
import boto3
import json
import os
import re
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any

import sys

from action_hooks import ApprovalHook, AuditHook, AuditTable, OneActionHook, PrecheckHook, RequestContext

# Configuration from environment variables
DB_INSTANCE_ID = os.getenv('DB_INSTANCE_ID', 'dbops-infra-sqlserver')
DB_SECRET_ID = os.getenv('DB_SECRET_ID', 'dbops-infra-sqlserver-secret')
AWS_REGION = os.getenv('AWS_REGION', 'us-west-2')
SNS_TOPIC_NAME = os.getenv('SNS_TOPIC_NAME', 'sqlserver-database-alerts')
GUARDRAIL_ID = os.getenv('BEDROCK_GUARDRAIL_ID', '')  # Set to your guardrail ID
GUARDRAIL_VERSION = os.getenv('BEDROCK_GUARDRAIL_VERSION', 'DRAFT')
# Approval window: email text, DynamoDB TTL and polling all use this value.
APPROVAL_TIMEOUT_SECONDS = int(os.getenv('APPROVAL_TIMEOUT_SECONDS', '1800'))
APPROVAL_POLL_INTERVAL_SECONDS = 5
APPROVAL_TIMEOUT_MINUTES = APPROVAL_TIMEOUT_SECONDS // 60
logger = logging.getLogger(__name__)

# Define the AI model with Bedrock Guardrail
model_config = {
    'model_id': os.getenv('BEDROCK_MODEL_ID', 'us.anthropic.claude-opus-5'),
    'region_name': AWS_REGION
}

# Attach guardrail if configured
if GUARDRAIL_ID:
    model_config['guardrail_id'] = GUARDRAIL_ID
    model_config['guardrail_version'] = GUARDRAIL_VERSION
    if __name__ == "__main__":
        print(f"✅ Bedrock Guardrail enabled: {GUARDRAIL_ID} (version: {GUARDRAIL_VERSION})")
elif __name__ == "__main__":
    print("⚠️  No Bedrock Guardrail configured. Set BEDROCK_GUARDRAIL_ID to enable.")

model = BedrockModel(**model_config)


def get_db_connection():
    """Get database connection using credentials from Secrets Manager"""
    try:
        secrets_client = boto3.client('secretsmanager', region_name=AWS_REGION)
        secret = secrets_client.get_secret_value(SecretId=DB_SECRET_ID)
        creds = json.loads(secret['SecretString'])

        import pymssql
        conn = pymssql.connect(
            server=creds['host'],
            user=creds['username'],
            password=creds['password'],
            port=creds['port'],
            database=os.getenv('DB_NAME', 'TravelHub')
        )
        return conn
    except Exception as e:
        raise Exception(f"Error connecting to database: {str(e)}")


# ===== RISK CLASSIFICATION =====

RISK_LEVELS = {
    'update_statistics': 'LOW',
    'unforce_query_plan': 'LOW',
    'reorganize_index': 'LOW',
    'recompile_object': 'LOW',
    'create_index': 'MEDIUM',
    'force_query_plan': 'MEDIUM',
    'apply_procedure_fix': 'MEDIUM',
    'rebuild_index': 'MEDIUM',
    'drop_index': 'HIGH',
}


@tool
def classify_action_risk(action_name: str, details: str = "") -> Dict[str, Any]:
    """Classify the risk level of a proposed action.
    Returns risk level and whether human approval is required.
    
    Risk levels:
    - LOW: Auto-approved (update statistics, unforce plan)
    - MEDIUM: Requires human approval (create index, force plan)
    - HIGH: Requires human approval + confirmation (drop index, schema changes)
    """
    risk = RISK_LEVELS.get(action_name, 'HIGH')
    requires_approval = risk in ('MEDIUM', 'HIGH')

    return {
        'action': action_name,
        'risk_level': risk,
        'requires_approval': requires_approval,
        'details': details,
        'policy': {
            'LOW': 'Auto-approved. Safe to execute immediately.',
            'MEDIUM': 'Requires human approval before execution.',
            'HIGH': 'Requires human approval + written confirmation. High impact change.'
        }[risk]
    }


# Who asked for the current request (requested_by, requested_identity, request_prompt on every
# audit row). Through the Supervisor's actions tool the caller is the Supervisor Agent, and the
# person's own prompt is the Supervisor's CURRENT_PROMPT.
def _supervisor():
    main = sys.modules.get('__main__')
    if str(getattr(main, '__file__', '')).endswith('supervisor_agent_interactive.py'):
        return main
    return sys.modules.get('supervisor_agent_interactive')


def _caller() -> str:
    return 'Supervisor Agent' if _supervisor() else 'Action Agent terminal'


def _user_prompt() -> str:
    sup = _supervisor()
    return (getattr(sup, 'CURRENT_PROMPT', None) or {}).get('text', '') if sup else ''


REQUEST_CONTEXT = RequestContext(_caller, _user_prompt)


@tool
def request_human_approval(action_name: str, risk_level: str, description: str, sql_statement: str = "") -> Dict[str, Any]:
    """Request human approval for a medium or high risk action.
    You do not need to call this: approval for write tools is enforced by code (ApprovalHook).

    Returns approval status: approved, rejected, expired, or timeout.
    """
    return _request_approval(action_name, risk_level, description, sql_statement)


def _request_approval(action_name: str, risk_level: str, description: str, sql_statement: str = "") -> Dict[str, Any]:
    """The approval flow, used by request_human_approval and by ApprovalHook.
    
    If APPROVAL_API_URL is configured: Sends email via SNS with approve/reject links,
    then polls DynamoDB for the response (timeout: APPROVAL_TIMEOUT_SECONDS, default 30 minutes;
    on timeout the request is marked 'expired' so the approve link stops working).
    
    If not configured: Falls back to interactive terminal prompt.
    
    Returns approval status: approved, rejected, expired, or timeout.
    """
    import uuid
    import time as _time

    api_url = os.getenv('APPROVAL_API_URL', '')
    table_name = os.getenv('APPROVAL_TABLE_NAME', '')
    topic_arn = os.getenv('APPROVAL_SNS_TOPIC_ARN', '')

    # If external approval is configured, use SNS + DynamoDB
    if api_url and table_name and topic_arn:
        request_id = 'REQ-' + uuid.uuid4().hex[:12].upper()
        token = str(uuid.uuid4())[:16]
        ttl = int(_time.time()) + APPROVAL_TIMEOUT_SECONDS

        # Write pending request to DynamoDB
        ddb = boto3.resource('dynamodb', region_name=AWS_REGION)
        table = ddb.Table(table_name)
        table.put_item(Item={
            'request_id': request_id,
            'status': 'pending',
            'action': action_name,
            'risk_level': risk_level,
            'description': description,
            'sql_statement': sql_statement,
            'token': token,
            **REQUEST_CONTEXT.fields(),
            'created_at': datetime.now(timezone.utc).isoformat(),
            # Checked by the approval Lambda; the record itself is kept as the audit trail
            'expires_at': ttl
        })

        # Send SNS notification with approve/reject links
        approve_url = f"{api_url}/approve?id={request_id}&token={token}"
        reject_url = f"{api_url}/reject?id={request_id}&token={token}"

        timestamp_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        sql_section = f"\n  SQL STATEMENT:\n  {sql_statement}\n" if sql_statement else ""
        
        # Email the approve/reject links through the SNS approval topic. The approver
        # subscribed to it (and confirmed) when they ran setup_approval_workflow.py.
        plain_text = (
            f"Database action approval request\n\n"
            f"Action:      {action_name}\n"
            f"Risk level:  {risk_level}\n"
            f"Request ID:  {request_id}\n"
            f"Requested:   {timestamp_str}\n\n"
            f"Description:\n{description}\n"
            f"{sql_section}\n"
            f"APPROVE this action:\n{approve_url}\n\n"
            f"REJECT this action:\n{reject_url}\n\n"
            f"Each link opens a confirmation page. This request expires in "
            f"{APPROVAL_TIMEOUT_MINUTES} minutes; if no one responds, the action is not run."
        )
        sns = boto3.client('sns', region_name=AWS_REGION)
        sns.publish(
            TopicArn=topic_arn,
            Subject=f'[{risk_level}] Approve: {action_name}'[:100],
            Message=plain_text
        )

        print(f"\n  📧 Approval request sent (ID: {request_id}). Waiting for response...")

        # Poll DynamoDB for response (same window as the email and the DynamoDB TTL)
        timeout = APPROVAL_TIMEOUT_SECONDS
        start = _time.time()
        while _time.time() - start < timeout:
            item = table.get_item(Key={'request_id': request_id}).get('Item', {})
            status = item.get('status', 'pending')
            if status != 'pending':
                by = f" by {item['decided_by']}" if item.get('decided_by') else ''
                print(f"  {'✅' if status == 'approved' else '❌'} Response received: {status}{by}")
                return {
                    'status': status,
                    'action': action_name,
                    'decided_by': item.get('decided_by', ''),
                    'decided_via': item.get('decided_via', 'email'),
                    'request_id': request_id,
                    'timestamp': item.get('decided_at', '')
                }
            _time.sleep(APPROVAL_POLL_INTERVAL_SECONDS)

        # Timeout: expire the record (only if still pending) so the links stop working
        print(f"  ⏰ Approval request timed out ({APPROVAL_TIMEOUT_MINUTES} minutes)")
        try:
            table.update_item(
                Key={'request_id': request_id},
                UpdateExpression='SET #s = :expired, decided_at = :ts',
                ConditionExpression='#s = :pending',
                ExpressionAttributeNames={'#s': 'status'},
                ExpressionAttributeValues={
                    ':expired': 'expired',
                    ':pending': 'pending',
                    ':ts': datetime.now(timezone.utc).isoformat()
                }
            )
        except Exception as e:
            if getattr(e, 'response', {}).get('Error', {}).get('Code') == 'ConditionalCheckFailedException':
                # Decision arrived at the last moment; honor it.
                item = table.get_item(Key={'request_id': request_id}).get('Item', {})
                status = item.get('status', 'pending')
                if status in ('approved', 'rejected'):
                    return {
                        'status': status,
                        'action': action_name,
                        'decided_by': item.get('decided_by', ''),
                    'decided_via': item.get('decided_via', 'email'),
                        'request_id': request_id,
                        'timestamp': item.get('decided_at', '')
                    }
            else:
                logger.warning("Could not mark approval request %s expired: %s", request_id, e)
        return {
            'status': 'timeout',
            'action': action_name,
            'message': f'No response received within {APPROVAL_TIMEOUT_MINUTES} minutes. Request expired. Action not executed.',
            'request_id': request_id
        }

    # Fallback: interactive terminal approval
    print("\n" + "=" * 60)
    print(f"🔒 APPROVAL REQUIRED - {risk_level} RISK ACTION")
    print("=" * 60)
    print(f"\n  Action: {action_name}")
    print(f"  Risk Level: {risk_level}")
    print(f"  Description: {description}")
    if sql_statement:
        print(f"\n  SQL Statement:")
        print(f"    {sql_statement}")
    print(f"\n" + "-" * 60)

    try:
        response = input("\n  Approve? (yes/no): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        response = 'no'

    if response in ('yes', 'y', 'approve'):
        return {
            'status': 'approved',
            'action': action_name,
            'approved_by': 'human_operator',
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    else:
        return {
            'status': 'rejected',
            'action': action_name,
            'rejected_by': 'human_operator',
            'reason': response if response not in ('no', 'n', 'reject') else 'Operator declined',
            'timestamp': datetime.now(timezone.utc).isoformat()
        }


# ===== ACTION TOOLS =====

def _table_from_create_index(statement: str):
    """Extract the target table from a CREATE INDEX statement, for sp_recompile.

    Returns a schema-qualified name at most two parts long (sp_recompile resolves within the
    current database, so a three-part name is not valid), or None if it cannot be parsed
    safely. Returning None is fine: CREATE INDEX invalidates dependent plans on its own.
    """
    import re
    m = re.search(
        r'\sON\s+((?:\[?[A-Za-z_][A-Za-z0-9_]*\]?\.){0,2}\[?[A-Za-z_][A-Za-z0-9_]*\]?)\s*\(',
        statement, re.IGNORECASE)
    if not m:
        return None
    parts = [p.strip('[]') for p in m.group(1).split('.') if p.strip('[]')]
    if not parts:
        return None
    return '.'.join(parts[-2:])


def _parse_create_index(statement: str):
    """(index name, table, [key columns], [include columns]) from a CREATE INDEX, or None."""
    m = re.search(r'INDEX\s+\[?([A-Za-z_][A-Za-z0-9_]*)\]?\s+ON\s+((?:\[?[A-Za-z_][A-Za-z0-9_]*\]?\.){0,2}'
                  r'\[?[A-Za-z_][A-Za-z0-9_]*\]?)\s*\(([^)]*)\)(?:\s*INCLUDE\s*\(([^)]*)\))?', statement, re.IGNORECASE)
    if not m:
        return None
    cols = lambda txt: [re.sub(r'\s+(ASC|DESC)$', '', c.strip(), flags=re.IGNORECASE).strip('[] ')
                        for c in (txt or '').split(',') if c.strip()]
    parts = [p.strip('[]') for p in m.group(2).split('.')]
    table = '.'.join(parts[-2:]) if len(parts) > 1 else 'dbo.' + parts[0]
    return m.group(1), table, cols(m.group(3)), cols(m.group(4))


def index_precheck(statement: str):
    """Is this CREATE INDEX needed? Returns (verdict, message) with verdict 'skip', 'warn' or 'ok'.

    skip: an index with this name, or with the same key columns in the same order, already exists.
    warn: the key columns are already carried by another index (as keys or INCLUDE columns).
    """
    parsed = _parse_create_index(statement)
    if not parsed:
        return 'ok', ''
    name, table, keys, _ = parsed
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT i.name, c.name AS col, ic.key_ordinal, ic.is_included_column
            FROM sys.indexes i
            JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
            JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
            WHERE i.object_id = OBJECT_ID(%s) AND i.name IS NOT NULL
            ORDER BY i.name, ic.key_ordinal""", (table,))
        rows = cur.fetchall()
    finally:
        conn.close()
    indexes = {}
    for ix, col, ordinal, included in rows:
        entry = indexes.setdefault(ix, {'keys': [], 'include': []})
        (entry['include'] if included else entry['keys']).append(col)
    lower = lambda xs: [x.lower() for x in xs]
    if any(ix.lower() == name.lower() for ix in indexes):
        return 'skip', f'Index {name} already exists on {table}. No change made.'
    for ix, entry in indexes.items():
        if lower(entry['keys']) == lower(keys):
            return 'skip', f'{table} already has {ix} on ({", ".join(entry["keys"])}). No change made.'
    carriers = [ix for ix, e in indexes.items() if set(lower(keys)) <= set(lower(e['keys'] + e['include']))]
    if carriers:
        return 'warn', (f'({", ".join(keys)}) is already carried by {", ".join(carriers)}; '
                        'a new index adds write cost on every insert and update for little benefit.')
    return 'ok', ''


@tool
def create_index(create_index_statement: str, reason: str = "") -> Dict[str, Any]:
    """Create an index on the database. MEDIUM-RISK action requiring approval.
    
    Accepts a CREATE INDEX statement. Do NOT add WITH (ONLINE = ON) unless you know the instance is Enterprise Edition.
    
    Args:
        create_index_statement: The CREATE INDEX SQL statement
        reason: Why this index is needed (for audit trail)
    
    Example: CREATE NONCLUSTERED INDEX IX_Flights_Origin_Dest_Date ON dbo.Flights(Origin, Destination, DepartDate) INCLUDE (Price, SeatsAvailable)
    """
    try:
        # Validate it's a CREATE INDEX statement
        stmt = create_index_statement.strip().upper()
        if not stmt.startswith('CREATE') or 'INDEX' not in stmt:
            return {'status': 'error', 'error': 'Only CREATE INDEX statements are allowed'}

        # Safety: reject dangerous operations
        dangerous = ['DROP ', 'DELETE ', 'TRUNCATE ', 'ALTER TABLE', 'INSERT ', 'UPDATE ']
        for d in dangerous:
            if d in stmt:
                return {'status': 'error', 'error': f'Dangerous operation detected: {d.strip()}. Rejected.'}

        # Note: ONLINE=ON requires Enterprise Edition. Do not auto-add.

        # The same check the pre-check hook runs before approval, for callers without the hook.
        try:
            verdict, message = index_precheck(create_index_statement)
        except Exception:
            verdict, message = 'ok', ''
        if verdict == 'skip':
            return {'status': 'no_change', 'message': message}

        # Execute
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(create_index_statement)
        conn.commit()

        # Completing the action: force dependent plans to recompile.
        #
        # CREATE INDEX already bumps the table's schema version, so dependent cached plans are
        # invalidated automatically. sp_recompile on the table is belt-and-braces that makes the
        # behaviour explicit and deterministic for verification. It is scoped to objects
        # referencing this table - never use DBCC FREEPROCCACHE with no argument, which flushes
        # the whole instance cache and triggers a server-wide recompile storm.
        #
        # Neither affects statements already executing: those keep their original plan until
        # they finish. That is usually why CPU does not drop immediately after an index is added.
        recompile = {'attempted': False}
        table = _table_from_create_index(create_index_statement)
        if table:
            recompile = {'attempted': True, 'object': table}
            try:
                cursor2 = conn.cursor()
                cursor2.execute("SET LOCK_TIMEOUT 5000; EXEC sp_recompile @objname = %s", (table,))
                conn.commit()
                cursor2.close()
                recompile['status'] = 'success'
            except Exception as re_err:
                msg = str(re_err)
                recompile['status'] = 'skipped'
                recompile['error'] = (
                    'Lock timeout: the table is in use, so plans could not be marked for '
                    'recompilation. Not a failure - CREATE INDEX already invalidated dependent '
                    'plans, so new executions will compile fresh.'
                    if ('lock request time out' in msg.lower() or '1222' in msg) else msg
                )

        cursor.close()
        conn.close()

        return {
            'status': 'success',
            'action': 'create_index',
            'risk_level': 'MEDIUM',
            'statement_executed': create_index_statement,
            'reason': reason,
            'plan_recompile': recompile,
            'message': 'Index created successfully',
            'verification_note': ('New plans apply to NEW executions only. Statements already '
                                  'running keep their original plan, so allow in-flight sessions '
                                  'to finish before judging whether the fix worked.'),
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e), 'statement': create_index_statement}


@tool
def recompile_object(object_name: str) -> Dict[str, Any]:
    """Mark a stored procedure, view, trigger or table for plan recompilation (sp_recompile).

    LOW-RISK action, auto-approved. Non-destructive and self-reverting: it only discards the
    cached plans, so the next execution compiles a fresh one.

    Use it after creating an index or updating statistics, so callers stop reusing a cached
    plan built before the change, or when a plan has gone bad and the optimizer should retry.

    IMPORTANT: sp_recompile needs a schema modification lock on the object. If the object is
    currently executing, that lock is blocked. A 5 second lock timeout is applied so this
    reports a timeout rather than hanging.

    Args:
        object_name: Object to recompile, e.g. "sp_SearchFlightsByRoute" or "dbo.sp_SearchFlightsByRoute"
    """
    import re
    target = (object_name or '').strip()
    try:
        # Bound the input to a plain [schema.]object identifier before it reaches SQL Server.
        if not re.match(r'^\[?[A-Za-z_][A-Za-z0-9_]*\]?(\.\[?[A-Za-z_][A-Za-z0-9_]*\]?)?$', target):
            return {'status': 'error',
                    'error': 'Invalid object name. Use [schema.]object with letters, digits '
                             'and underscores only.'}

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT OBJECT_ID(%s)", (target,))
        row = cursor.fetchone()
        if not row or row[0] is None:
            cursor.close()
            conn.close()
            return {'status': 'error', 'error': f"Object '{target}' not found in database"}

        # Fail fast instead of queueing behind executions holding a schema stability lock.
        cursor.execute("SET LOCK_TIMEOUT 5000; EXEC sp_recompile @objname = %s", (target,))
        conn.commit()
        cursor.close()
        conn.close()

        return {
            'status': 'success',
            'action': 'recompile_object',
            'risk_level': 'LOW',
            'object_name': target,
            'statement_executed': f"EXEC sp_recompile '{target}'",
            'message': ('Cached plans discarded. The next execution compiles a fresh plan. '
                        'Statements already executing keep their original plan until they finish.'),
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        msg = str(e)
        if 'lock request time out' in msg.lower() or '1222' in msg:
            return {
                'status': 'error',
                'action': 'recompile_object',
                'object_name': target,
                'error': ('Lock timeout after 5s. The object is currently executing and holds a '
                          'schema stability lock, which blocks sp_recompile. Wait for those '
                          'sessions to finish or terminate them, then retry.')
            }
        return {'status': 'error', 'error': msg}


# update_statistics skips a table whose statistics are still fresh.
STATS_STALE_PCT = 1.0            # stale when more than 1% of rows changed since the last update
STATS_SAMPLED_ROWS = 1_000_000   # above this row count, a normal update samples instead of FULLSCAN
STATS_SAMPLE_PCT = 10


def _stats_summary(cursor, table_name: str) -> Dict[str, Any]:
    """Freshness of a table's statistics, from sys.dm_db_stats_properties."""
    cursor.execute("""
        SELECT s.name, sp.last_updated, sp.rows, sp.rows_sampled, sp.modification_counter
        FROM sys.stats s
        OUTER APPLY sys.dm_db_stats_properties(s.object_id, s.stats_id) sp
        WHERE s.object_id = OBJECT_ID(%s)
    """, (table_name,))
    rows = cursor.fetchall()
    if not rows:
        return {'stats_count': 0, 'rows': 0, 'pct_modified': None, 'pct_sampled': None,
                'last_updated': None, 'never_updated': 0}
    built = [r for r in rows if r[1] is not None]
    total_rows = max((r[2] or 0) for r in built) if built else 0
    pct_modified = max((r[4] or 0) * 100.0 / r[2] if r[2] else 0.0 for r in built) if built else None
    pct_sampled = min((r[3] or 0) * 100.0 / r[2] if r[2] else 100.0 for r in built) if built else None
    oldest = min(r[1] for r in built) if built else None
    return {
        'stats_count': len(rows),
        'rows': int(total_rows),
        'pct_modified': round(pct_modified, 2) if pct_modified is not None else None,
        'pct_sampled': round(pct_sampled, 1) if pct_sampled is not None else None,
        'last_updated': oldest.isoformat() if oldest else None,
        'never_updated': len(rows) - len(built),
    }


@tool
def update_statistics(table_name: str, force: bool = False, fullscan: bool = False) -> Dict[str, Any]:
    """Update statistics for a table to help the query optimizer. LOW-RISK action, auto-approved.

    This tool checks freshness itself (sys.dm_db_stats_properties) before it changes anything.
    If no statistic has more than STATS_STALE_PCT (1%) of rows modified, it skips the update and
    says why. Tables over 1M rows get a 10 percent sampled update; smaller tables get FULLSCAN.

    Args:
        table_name: Name of the table to update statistics for (for example SeatInventory or dbo.SeatInventory)
        force: True only when the user explicitly asks to update even if statistics are fresh. Also uses FULLSCAN.
        fullscan: True only when the user explicitly asks for FULLSCAN on a large table
    """
    try:
        # Validate table name: name or schema.name, alphanumeric and underscore only
        parts = table_name.split('.')
        if len(parts) > 2 or not all(p and all(c.isalnum() or c == '_' for c in p) for p in parts):
            return {'status': 'error', 'error': 'Invalid table name. Use alphanumeric and underscore only.'}

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT OBJECT_ID(%s, %s)', (table_name, 'U'))
        if cursor.fetchone()[0] is None:
            cursor.close()
            conn.close()
            return {'status': 'error', 'error': f'Table {table_name} was not found.'}

        before = _stats_summary(cursor, table_name)
        fresh = (before['stats_count'] > 0 and before['never_updated'] == 0
                 and before['pct_modified'] is not None and before['pct_modified'] < STATS_STALE_PCT)
        if fresh and not force:
            cursor.close()
            conn.close()
            return {
                'status': 'skipped',
                'action': 'update_statistics',
                'risk_level': 'LOW',
                'table': table_name,
                'before': before,
                'message': (f"No change made. Statistics on {table_name} are fresh: "
                            f"{before['pct_modified']:.2f}% of rows modified since the last update "
                            f"(the limit is {STATS_STALE_PCT:g}%), last updated {before['last_updated']}, "
                            f"sampled {before['pct_sampled']:g}%. To update anyway, ask again and say 'force'."),
                'timestamp': datetime.now(timezone.utc).isoformat()
            }

        if force or fullscan or before['rows'] <= STATS_SAMPLED_ROWS:
            method = 'FULLSCAN'
        else:
            method = f'SAMPLE {STATS_SAMPLE_PCT} PERCENT'
        cursor.execute(f'UPDATE STATISTICS {table_name} WITH {method}')
        conn.commit()
        after = _stats_summary(cursor, table_name)
        cursor.close()
        conn.close()

        reason = 'forced by request' if fresh else (
            f"{before['pct_modified']}% of rows modified" if before['pct_modified'] is not None
            else 'some statistics were never updated')
        return {
            'status': 'success',
            'action': 'update_statistics',
            'risk_level': 'LOW',
            'table': table_name,
            'method': method,
            'before': before,
            'after': after,
            'message': (f"Statistics updated for {table_name} with {method} ({reason}). "
                        f"Before: {before['pct_modified']}% modified, sampled {before['pct_sampled']}%, "
                        f"last updated {before['last_updated']}. "
                        f"After: {after['pct_modified']}% modified, sampled {after['pct_sampled']}%, "
                        f"last updated {after['last_updated']}."),
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


@tool
def force_query_plan(query_id: int, plan_id: int, reason: str = "") -> Dict[str, Any]:
    """Force a specific execution plan for a query using Query Store. MEDIUM-RISK action.
    
    Forces the optimizer to use a specific plan. Use get_query_store_plan_summary 
    from the query performance agent first to identify the good plan_id.
    
    Args:
        query_id: Query Store query ID
        plan_id: The plan ID to force
        reason: Why this plan is being forced (for audit trail)
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f'EXEC sp_query_store_force_plan @query_id = {int(query_id)}, @plan_id = {int(plan_id)}')
        conn.commit()
        cursor.close()
        conn.close()

        return {
            'status': 'success',
            'action': 'force_query_plan',
            'risk_level': 'MEDIUM',
            'query_id': query_id,
            'plan_id': plan_id,
            'reason': reason,
            'message': f'Plan {plan_id} forced for query {query_id}.',
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


@tool
def unforce_query_plan(query_id: int, plan_id: int) -> Dict[str, Any]:
    """Unforce a previously forced plan. LOW-RISK action, auto-approved.
    Returns to normal optimizer behavior.
    
    Args:
        query_id: Query Store query ID
        plan_id: The plan ID to unforce
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f'EXEC sp_query_store_unforce_plan @query_id = {int(query_id)}, @plan_id = {int(plan_id)}')
        conn.commit()
        cursor.close()
        conn.close()

        return {
            'status': 'success',
            'action': 'unforce_query_plan',
            'risk_level': 'LOW',
            'query_id': query_id,
            'plan_id': plan_id,
            'message': f'Plan {plan_id} unforced for query {query_id}. Optimizer will choose plan.',
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


# ===== INDEX MAINTENANCE TOOLS =====

@tool
def check_stale_statistics(threshold_pct: float = 20.0) -> Dict[str, Any]:
    """Check for tables with stale statistics. 
    
    Returns tables where modification_counter exceeds threshold percentage of total rows.
    Stale stats cause the optimizer to make bad decisions (wrong join types, wrong access methods).
    
    Args:
        threshold_pct: Percentage of rows modified to consider stats stale (default 20%)
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute(f"""
            SELECT 
                t.name AS TableName,
                s.name AS StatName,
                sp.last_updated,
                sp.rows AS total_rows,
                sp.modification_counter,
                CAST(sp.modification_counter * 100.0 / NULLIF(sp.rows, 0) AS DECIMAL(5,2)) AS pct_modified
            FROM sys.stats s
            INNER JOIN sys.tables t ON s.object_id = t.object_id
            CROSS APPLY sys.dm_db_stats_properties(s.object_id, s.stats_id) sp
            WHERE sp.modification_counter > 0
            AND sp.rows > 0
            AND CAST(sp.modification_counter * 100.0 / sp.rows AS DECIMAL(5,2)) >= {threshold_pct}
            ORDER BY sp.modification_counter DESC
        """)

        columns = [desc[0] for desc in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]

        cursor.close()
        conn.close()

        return {
            'stale_statistics': results,
            'count': len(results),
            'threshold_pct': threshold_pct,
            'recommendation': 'Run update_statistics on affected tables' if results else 'All statistics are fresh'
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


# ===== INDEX MAINTENANCE TOOLS =====

@tool
def check_index_fragmentation(table_name: str = None) -> Dict[str, Any]:
    """Check index fragmentation levels. Returns indexes needing maintenance.
    
    Thresholds:
    - 10-30% fragmentation → REORGANIZE (online, non-blocking)
    - >30% fragmentation → REBUILD
    
    Args:
        table_name: Optional - check specific table. If None, checks all tables.
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        where_clause = f"AND t.name = '{table_name}'" if table_name else ""

        cursor.execute(f"""
            SELECT 
                t.name AS TableName,
                i.name AS IndexName,
                ips.avg_fragmentation_in_percent,
                ips.page_count,
                ips.index_type_desc,
                CASE 
                    WHEN ips.avg_fragmentation_in_percent > 30 THEN 'REBUILD'
                    WHEN ips.avg_fragmentation_in_percent > 10 THEN 'REORGANIZE'
                    ELSE 'OK'
                END AS recommended_action
            FROM sys.dm_db_index_physical_stats(DB_ID(), NULL, NULL, NULL, 'LIMITED') ips
            INNER JOIN sys.tables t ON ips.object_id = t.object_id
            INNER JOIN sys.indexes i ON ips.object_id = i.object_id AND ips.index_id = i.index_id
            WHERE ips.avg_fragmentation_in_percent > 10
            AND ips.page_count > 100
            AND i.name IS NOT NULL
            {where_clause}
            ORDER BY ips.avg_fragmentation_in_percent DESC
        """)

        columns = [desc[0] for desc in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]

        cursor.close()
        conn.close()

        return {
            'fragmented_indexes': results,
            'count': len(results),
            'summary': {
                'need_reorganize': len([r for r in results if r['recommended_action'] == 'REORGANIZE']),
                'need_rebuild': len([r for r in results if r['recommended_action'] == 'REBUILD'])
            }
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


@tool
def reorganize_index(table_name: str, index_name: str) -> Dict[str, Any]:
    """Reorganize a fragmented index. LOW-RISK action, auto-approved.
    
    REORGANIZE is always online and non-blocking. Safe to run anytime.
    Recommended for 10-30% fragmentation.
    
    Args:
        table_name: Table the index belongs to
        index_name: Name of the index to reorganize
    """
    try:
        # Validate names
        for name in [table_name, index_name]:
            if not all(c.isalnum() or c == '_' for c in name):
                return {'status': 'error', 'error': f'Invalid name: {name}'}

        conn = get_db_connection()
        cursor = conn.cursor()
        
        stmt = f'ALTER INDEX {index_name} ON {table_name} REORGANIZE'
        cursor.execute(stmt)
        conn.commit()
        cursor.close()
        conn.close()

        return {
            'status': 'success',
            'action': 'reorganize_index',
            'risk_level': 'LOW',
            'table': table_name,
            'index': index_name,
            'statement_executed': stmt,
            'message': f'Index {index_name} on {table_name} reorganized successfully (online, non-blocking)',
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


@tool
def rebuild_index(table_name: str, index_name: str) -> Dict[str, Any]:
    """Rebuild a heavily fragmented index. MEDIUM-RISK action, requires approval.
    
    Recommended for >30% fragmentation.
    More thorough than REORGANIZE but heavier operation.
    
    Args:
        table_name: Table the index belongs to
        index_name: Name of the index to rebuild
    """
    try:
        # Validate names
        for name in [table_name, index_name]:
            if not all(c.isalnum() or c == '_' for c in name):
                return {'status': 'error', 'error': f'Invalid name: {name}'}

        conn = get_db_connection()
        cursor = conn.cursor()
        
        stmt = f'ALTER INDEX {index_name} ON {table_name} REBUILD'
        cursor.execute(stmt)
        conn.commit()
        cursor.close()
        conn.close()

        return {
            'status': 'success',
            'action': 'rebuild_index',
            'risk_level': 'MEDIUM',
            'table': table_name,
            'index': index_name,
            'statement_executed': stmt,
            'message': f'Index {index_name} on {table_name} rebuilt successfully',
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


# ===== STORED PROCEDURE FIX =====

_PROC_START = re.compile(r'^(CREATE\s+OR\s+ALTER\s+PROCEDURE|CREATE\s+PROCEDURE|ALTER\s+PROCEDURE|CREATE\s+OR\s+ALTER\s+PROC|CREATE\s+PROC|ALTER\s+PROC)\b')
_DANGEROUS_PATTERNS = [
    (kw, re.compile(r'(?<![A-Z0-9_@#$])' + kw.replace(' ', r'\s+') + r'(?![A-Z0-9_@#$])'))
    for kw in ['XP_CMDSHELL', 'DROP', 'TRUNCATE', 'DELETE', 'INSERT', 'UPDATE', 'ALTER LOGIN',
               'CREATE LOGIN', 'GRANT', 'SP_CONFIGURE', 'SHUTDOWN', 'RECONFIGURE']
]
_UPDATE_STATISTICS = re.compile(r'\bUPDATE\s+STATISTICS\b')


def _validate_procedure_fix(fix_sql: str):
    """Return an error message if fix_sql is not an allowed procedure fix, else None."""
    # Strip comments, then normalize whitespace and case once.
    text = re.sub(r'/\*.*?\*/', ' ', fix_sql, flags=re.S)
    text = re.sub(r'--[^\n]*', ' ', text)
    stmt = re.sub(r'\s+', ' ', text).strip().upper()

    if not _PROC_START.match(stmt):
        return 'Only CREATE OR ALTER PROCEDURE / ALTER PROCEDURE statements are allowed'

    for keyword, pattern in _DANGEROUS_PATTERNS:
        for m in pattern.finditer(stmt):
            # Only the exact UPDATE STATISTICS statement is exempt, and only from the UPDATE check.
            if keyword == 'UPDATE' and _UPDATE_STATISTICS.match(stmt, m.start()):
                continue
            return f'Dangerous operation detected: {keyword}. Rejected.'
    return None

@tool
def apply_procedure_fix(fix_sql: str, reason: str = "") -> Dict[str, Any]:
    """Apply an optimized stored procedure to the database. MEDIUM-RISK action requiring approval.

    Accepts a CREATE OR ALTER PROCEDURE statement that replaces an existing stored procedure
    with an optimized version. The LLM generates the fix based on its diagnosis.

    IMPORTANT: Only CREATE OR ALTER PROCEDURE (or ALTER PROCEDURE) statements are allowed. All other SQL is rejected.

    Args:
        fix_sql: The full CREATE OR ALTER PROCEDURE statement
        reason: Why this fix is being applied (for audit trail)

    Example: CREATE OR ALTER PROCEDURE dbo.sp_SearchFlightsByRoute AS BEGIN ... END
    """
    try:
        check_error = _validate_procedure_fix(fix_sql)
        if check_error:
            return {'status': 'error', 'error': check_error}

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(fix_sql)

        proc_name = fix_sql.split('PROCEDURE')[1].strip().split()[0].strip()

        cursor.execute(f"EXEC sp_recompile '{proc_name}'")
        conn.commit()
        cursor.close()
        conn.close()

        return {
            'status': 'success',
            'action': 'apply_procedure_fix',
            'risk_level': 'MEDIUM',
            'procedure': proc_name,
            'reason': reason,
            'statement_executed': fix_sql,
            'message': f'{proc_name} replaced with optimized version',
            'timestamp': datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


# ===== CLOUDWATCH ALARM TOOLS =====

# One alarm per FareSearch procedure: each fires when that procedure averages over 1,000 reads per call.
SCENARIO_ALARMS = ["dbops-seatmap-alarm", "dbops-flightlookup-alarm", "dbops-seathold-alarm"]


@tool
def get_alarm_status(alarm_name: str = "") -> Dict[str, Any]:
    """Check the current state of the scenario alarms: dbops-seatmap-alarm (usp_GetSeatMap),
    dbops-flightlookup-alarm (usp_FindSeatsByFlight) and dbops-seathold-alarm (usp_HoldSeat).
    Each fires when its procedure averages over 1,000 logical reads per call.
    Returns OK, ALARM, or INSUFFICIENT_DATA with the last state change time.

    Args:
        alarm_name: One alarm to check. Leave empty to check all three.
    """
    try:
        cw_client = boto3.client('cloudwatch', region_name=AWS_REGION)
        response = cw_client.describe_alarms(AlarmNames=[alarm_name] if alarm_name else SCENARIO_ALARMS)

        if not response['MetricAlarms']:
            return {'status': 'error', 'error': f'No alarm found: {alarm_name or ", ".join(SCENARIO_ALARMS)}'}

        return {'alarms': [{
            'alarm_name': alarm['AlarmName'],
            'state': alarm['StateValue'],
            'reason': alarm['StateReason'],
            'threshold': alarm['Threshold'],
            'metric': alarm['MetricName'],
            'last_updated': alarm['StateUpdatedTimestamp'].isoformat()
        } for alarm in response['MetricAlarms']]}
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


@tool
def get_alarm_history(alarm_name: str = "", hours_back: int = 24) -> Dict[str, Any]:
    """Get alarm state change history. Shows when an alarm triggered and cleared.

    Args:
        alarm_name: One scenario alarm. Leave empty to read all three.
        hours_back: How many hours of history to retrieve (default 24)
    """
    try:
        cw_client = boto3.client('cloudwatch', region_name=AWS_REGION)
        start_time = datetime.now(timezone.utc) - timedelta(hours=hours_back)
        history = []
        for name in ([alarm_name] if alarm_name else SCENARIO_ALARMS):
            response = cw_client.describe_alarm_history(
                AlarmName=name,
                HistoryItemType='StateUpdate',
                StartDate=start_time,
                EndDate=datetime.now(timezone.utc),
                MaxRecords=20
            )
            for item in response.get('AlarmHistoryItems', []):
                history.append({
                    'alarm_name': name,
                    'timestamp': item['Timestamp'].isoformat(),
                    'summary': item['HistorySummary'],
                    'type': item['HistoryItemType']
                })
        history.sort(key=lambda h: h['timestamp'], reverse=True)
        return {'history': history, 'count': len(history)}
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


@tool
def acknowledge_alarm(notes: str = "", alarm_name: str = "") -> Dict[str, Any]:
    """Acknowledge that the alarm is being investigated.
    Logs the acknowledgment with a timestamp (application log) and returns what was recorded.
    Does NOT change the alarm state or silence the alarm. It only records that an operator/agent is working on it.
    
    Args:
        notes: Optional notes about what actions are being taken
        alarm_name: The scenario alarm being investigated, if known
    """
    timestamp = datetime.now(timezone.utc).isoformat()
    
    acknowledgment = {
        'status': 'acknowledged',
        'alarm_name': alarm_name or 'scenario alarms',
        'acknowledged_at': timestamp,
        'acknowledged_by': 'actions_agent',
        'notes': notes or 'Alarm acknowledged. Investigation in progress.'
    }
    
    # Record only. The alarm state is NOT changed.
    logger.info("Alarm acknowledged: %s", json.dumps(acknowledgment))
    acknowledgment['alarm_state_changed'] = False
    acknowledgment['message'] = 'Acknowledgment recorded in the agent log. Alarm state unchanged.'

    return acknowledgment


# ===== SNS NOTIFICATION TOOL =====

@tool
def send_email_notification(subject: str, message: str, severity: str = "INFO") -> Dict[str, Any]:
    """Send an email notification via SNS for action audit trail. Severity: INFO, WARNING, CRITICAL"""
    try:
        sns_client = boto3.client('sns', region_name=AWS_REGION)
        response = sns_client.list_topics()
        topic_arn = None

        for topic in response.get('Topics', []):
            if topic['TopicArn'].endswith(f":{SNS_TOPIC_NAME}"):
                topic_arn = topic['TopicArn']
                break

        if not topic_arn:
            return {'status': 'error', 'error': f"SNS topic '{SNS_TOPIC_NAME}' not found"}

        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        formatted_message = f"""
SQL SERVER ACTIONS AGENT - ACTION EXECUTED
============================================
Timestamp: {timestamp}
Severity: {severity}
Subject: {subject}

{message}

---
Sent by Actions Agent (Autonomous DB Operations)
"""

        sns_subject = f"[{severity}] DB Action: {subject}"[:100]
        response = sns_client.publish(
            TopicArn=topic_arn,
            Subject=sns_subject,
            Message=formatted_message
        )

        return {
            'status': 'success',
            'message_id': response.get('MessageId'),
            'severity': severity
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}


# ===== AGENT CONFIGURATION =====

# Safety rules enforced in code (action_hooks.py): approval for MEDIUM/HIGH risk, one change per
# request, and an audit line per change. Every action in RISK_LEVELS is a write tool.
WRITE_TOOLS = set(RISK_LEVELS)


def _risk_of(action_name: str) -> str:
    return RISK_LEVELS.get(action_name, 'HIGH')


def _log_audit(record: Dict[str, Any]) -> None:
    logger.info("AUDIT %s", json.dumps(record, default=str))


approval_hook = ApprovalHook(WRITE_TOOLS, _risk_of, _request_approval, APPROVAL_TIMEOUT_MINUTES)
# Every write tool call becomes one row in the approval table (dbops-approval-requests), and so
# does a request the Bedrock guardrail blocked: the SRE dashboard's Approval history and alerts.
# Pre-check: an index that already exists is refused before anyone is asked to approve it.
precheck_hook = PrecheckHook({'create_index': lambda i: index_precheck(str(i.get('create_index_statement', '')))})
ACTION_HOOKS = [REQUEST_CONTEXT, OneActionHook(WRITE_TOOLS), precheck_hook, approval_hook,
                AuditHook(WRITE_TOOLS, sink=_log_audit, approval_hook=approval_hook, table=AuditTable(),
                          context=REQUEST_CONTEXT, risk_of=_risk_of, guardrail_id=GUARDRAIL_ID)]

system_prompt = """You are the Actions Agent. You execute exactly ONE database optimization action.

RULES:
1. Execute ONLY the single action requested. Nothing more. Do not add extra indexes or stats updates.
   If the request contains a full CREATE OR ALTER PROCEDURE statement, pass it unchanged to apply_procedure_fix.
2. DO NOT GUESS. Only act on what was explicitly requested.
3. Approval is enforced by code. Just call the one tool requested, with the exact inputs.
   Code classifies the risk: LOW runs at once; MEDIUM and HIGH wait until a person approves
   that exact call. You do not need to call classify_action_risk or request_human_approval.
   Return the result.
4. Do NOT diagnose or analyze. You only execute. update_statistics checks freshness itself:
   if the statistics are fresh it makes no change and says why. Report that message as is.
   Pass force=True only if the user explicitly asks to update anyway or to force it.
   Pass fullscan=True only if the user explicitly asks for FULLSCAN.
5. Do NOT use DROP statements.
6. Do NOT use WITH (ONLINE = ON) — Standard Edition.
7. If a tool result says "Not run", STOP and report that message as is.
8. If action fails, report the error. Do not retry or try alternatives.

Risk levels:
- LOW (auto-approve): update_statistics, unforce_query_plan, reorganize_index, recompile_object
- MEDIUM (needs approval): create_index, apply_procedure_fix, force_query_plan, rebuild_index

Tools:
- classify_action_risk (optional; code checks risk anyway)
- request_human_approval (optional; code asks for approval anyway)
- create_index (MEDIUM)
- apply_procedure_fix (MEDIUM) - replaces a stored procedure with a CREATE OR ALTER PROCEDURE rewrite; use it when the fix is a query rewrite, not an index
- update_statistics (LOW) - skips fresh statistics; force=True updates anyway; samples tables over 1M rows unless fullscan=True
- recompile_object (LOW) — sp_recompile; discards cached plans so the next call recompiles
- check_stale_statistics (read-only)
- force_query_plan (MEDIUM)
- unforce_query_plan (LOW)
- check_index_fragmentation (read-only)
- reorganize_index (LOW)
- rebuild_index (MEDIUM)
- get_alarm_status (read-only)
- get_alarm_history (read-only)
- send_email_notification
"""

agent = Agent(
    system_prompt=system_prompt,
    model=model,
    tools=[
        classify_action_risk,
        request_human_approval,
        create_index,
        apply_procedure_fix,
        update_statistics,
        recompile_object,
        check_stale_statistics,
        force_query_plan,
        unforce_query_plan,
        check_index_fragmentation,
        reorganize_index,
        rebuild_index,
        get_alarm_status,
        get_alarm_history,
        send_email_notification
    ],
    hooks=ACTION_HOOKS
)

def _print_guardrail_block(turn_messages) -> None:
    """Explain a Bedrock guardrail block: which control, what did not run, what to do instead."""
    blocks = [b for m in turn_messages for b in (m.get('content') or []) if isinstance(b, dict)]
    tools_used = [b['toolUse'].get('name') for b in blocks if 'toolUse' in b]
    # Strands replaces the user message with this text when the guardrail blocks the input.
    input_blocked = any(b.get('text') == '[User input redacted.]' for b in blocks)
    side = 'input' if input_blocked else 'output'
    print(f"Blocked by: Bedrock guardrail {GUARDRAIL_ID or '(id not set)'} "
          f"(version {GUARDRAIL_VERSION}), {side} side.")
    if tools_used:
        print(f"Tools called before the block: {', '.join(tools_used)}.")
    else:
        print("No tool was called and no SQL ran. The database was not changed.")
    if os.getenv('APPROVAL_TABLE_NAME'):
        print("Recorded as a blocked request in Approval history on the SRE dashboard.")
    print("What to do instead: this agent only fixes procedures, creates indexes, updates statistics "
          "and manages query plans. To free up space, ask the Supervisor Agent which tables take "
          "the most space, then decide on a safe fix.")
    print()


if __name__ == "__main__":
    print("Actions Agent - Execute database optimizations with safety guardrails.")
    print("Type 'exit' or 'quit' to end.\n")

    while True:
        prompt = input("Your prompt: ")

        if prompt.lower() in ['exit', 'quit']:
            print("Goodbye!")
            break

        if prompt.strip():
            turn_start = len(agent.messages)
            result = agent(prompt)  # streams the answer to the terminal
            print()
            if getattr(result, 'stop_reason', None) == 'guardrail_intervened':
                _print_guardrail_block(agent.messages[turn_start:])
