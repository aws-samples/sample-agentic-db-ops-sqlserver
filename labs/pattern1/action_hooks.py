"""Strands hooks that enforce the Action Agent's safety rules in code, not only in the prompt.

  ApprovalHook   before a write tool runs: classify its risk; MEDIUM or HIGH needs a person to
                 approve exactly this call (tool name + inputs) first. Otherwise the call is cancelled.
  OneActionHook  at most one write tool call per request.
  AuditHook      one audit line per write tool call: tool, inputs, approval ID, outcome, seconds,
                 and exactly one row per call in the approval table (dbops-approval-requests),
                 so every action is tracked: who asked, who (or what) approved or blocked it.
                 It also records a request that the Bedrock guardrail blocked.
  RequestContext who asked: the caller, the OS user and AWS identity, and the user's prompt.

Register them on the Agent:
  Agent(..., hooks=[context, OneActionHook(...), ApprovalHook(...), AuditHook(...)]).
Auditing never blocks or fails an action: if DynamoDB cannot be reached, one warning line is printed.
"""
import asyncio
import getpass
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

import boto3
from strands.hooks import (
    AfterInvocationEvent,
    AfterToolCallEvent,
    BeforeInvocationEvent,
    BeforeToolCallEvent,
    HookOrder,
    HookProvider,
    HookRegistry,
)

# The input that holds the SQL a tool runs, for tools that take SQL.
SQL_INPUTS = {'apply_procedure_fix': 'fix_sql', 'create_index': 'create_index_statement'}
# Inputs that are notes for people, not part of what runs.
NOTE_INPUTS = {'reason'}


def inputs_hash(tool_input: Dict[str, Any]) -> str:
    """Hash of what will run: the tool inputs without the notes."""
    run = {k: v for k, v in (tool_input or {}).items() if k not in NOTE_INPUTS}
    return hashlib.sha256(json.dumps(run, sort_keys=True, default=str).encode()).hexdigest()


def _norm_sql(sql: str) -> str:
    return ' '.join((sql or '').split()).rstrip(';').upper()


def describe_call(tool_name: str, tool_input: Dict[str, Any]) -> str:
    """Exactly what will run, for the approver."""
    lines = [f'Tool: {tool_name}']
    for k, v in (tool_input or {}).items():
        lines.append(f'{k}: {v}')
    return '\n'.join(lines)


def result_payload(result: Dict[str, Any]) -> Dict[str, Any]:
    """The dict a tool returned (Strands sends it to the model as JSON text)."""
    for block in (result or {}).get('content') or []:
        if 'json' in block and isinstance(block['json'], dict):
            return block['json']
        if 'text' in block:
            try:
                value = json.loads(block['text'])
                if isinstance(value, dict):
                    return value
            except (TypeError, ValueError):
                pass
            return {'text': block['text']}
    return {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_IDENTITY: Optional[Dict[str, str]] = None


def caller_identity() -> Dict[str, str]:
    """The OS user and the AWS caller ARN of this process, looked up once. Missing parts are left out."""
    global _IDENTITY
    if _IDENTITY is None:
        ident = {}
        try:
            ident['os_user'] = getpass.getuser()
        except Exception:
            pass
        try:
            region = os.getenv('AWS_REGION', 'us-west-2')
            ident['aws_arn'] = boto3.client('sts', region_name=region).get_caller_identity()['Arn']
        except Exception:
            pass
        _IDENTITY = ident
    return _IDENTITY


class RequestContext(HookProvider):
    """Who asked for the current request: caller (a name, or a function returning one), identity
    and prompt. user_prompt() may return the person's original prompt when another agent passes
    the request on (the Supervisor); otherwise the prompt this agent received is used."""

    def __init__(self, caller: Union[str, Callable[[], str]],
                 user_prompt: Optional[Callable[[], str]] = None):
        self.caller = caller
        self.user_prompt = user_prompt
        self.prompt = ''

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._capture, order=HookOrder.SDK_FIRST)

    def _capture(self, event: BeforeInvocationEvent) -> None:
        text = ''
        for m in reversed(event.messages or []):
            if m.get('role') == 'user':
                text = ' '.join(b['text'] for b in m.get('content') or [] if isinstance(b, dict) and 'text' in b)
                if text:
                    break
        original = ''
        if self.user_prompt:
            try:
                original = self.user_prompt() or ''
            except Exception:
                original = ''
        self.prompt = (original or text).strip()

    def fields(self) -> Dict[str, str]:
        caller = self.caller() if callable(self.caller) else self.caller
        ident = caller_identity()
        who = ident.get('os_user')
        return {
            'requested_by': f'{caller} ({who})' if who else caller,
            'requested_identity': '; '.join(f'{k}={v}' for k, v in ident.items()),
            'request_prompt': self.prompt[:300],
        }


class AuditTable:
    """Writes audit rows to the approval table. Never raises: a failure prints one warning line."""

    def __init__(self, table_name: Optional[str] = None):
        self._name = table_name
        self._table = None
        self._warned_missing = False

    @property
    def name(self) -> str:
        return self._name if self._name is not None else os.getenv('APPROVAL_TABLE_NAME', '')

    def _get(self):
        if not self.name:
            if not self._warned_missing:
                print('  [Audit] APPROVAL_TABLE_NAME is not set: audit rows are not stored in DynamoDB.', flush=True)
                self._warned_missing = True
            return None
        if self._table is None:
            self._table = boto3.resource('dynamodb', region_name=os.getenv('AWS_REGION', 'us-west-2')).Table(self.name)
        return self._table

    @staticmethod
    def _conditional_failed(e: Exception) -> bool:
        return getattr(e, 'response', {}).get('Error', {}).get('Code') == 'ConditionalCheckFailedException'

    def put(self, item: Dict[str, Any]) -> bool:
        """Write a new row. Writing the same request_id again changes nothing (idempotent)."""
        try:
            table = self._get()
            if table is None:
                return False
            table.put_item(Item=item, ConditionExpression='attribute_not_exists(request_id)')
            return True
        except Exception as e:
            if self._conditional_failed(e):
                return True
            print(f"  [Audit] could not write audit row {item.get('request_id')} to DynamoDB "
                  f"({type(e).__name__}). The action itself is not affected.", flush=True)
            return False

    def update(self, request_id: str, values: Dict[str, Any]) -> bool:
        """Set fields on an existing row (never creates one)."""
        try:
            table = self._get()
            if table is None:
                return False
            names = {f'#k{i}': k for i, k in enumerate(values)}
            table.update_item(
                Key={'request_id': request_id},
                UpdateExpression='SET ' + ', '.join(f'#k{i} = :v{i}' for i in range(len(values))),
                ConditionExpression='attribute_exists(request_id)',
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={f':v{i}': v for i, v in enumerate(values.values())})
            return True
        except Exception as e:
            if self._conditional_failed(e):
                print(f'  [Audit] no row {request_id} to update.', flush=True)
                return False
            print(f'  [Audit] could not update audit row {request_id} in DynamoDB '
                  f'({type(e).__name__}). The action itself is not affected.', flush=True)
            return False


def audit_row(context: Optional[RequestContext], request_id: str, status: str, action: str,
              risk_level: str, description: str, sql_statement: str, decided_via: str,
              decided_by: str, result: str = '', executed: bool = False) -> Dict[str, Any]:
    """A row in the same shape as an approval request, for an action that needed no approval
    (or was blocked before one). It is already decided, so it has no token and no expiry."""
    now = _now()
    item = {
        'request_id': request_id, 'status': status, 'action': action, 'risk_level': risk_level,
        'description': description[:2000], 'sql_statement': sql_statement,
        'created_at': now, 'decided_at': now, 'decided_via': decided_via, 'decided_by': decided_by,
    }
    item.update(context.fields() if context else {'requested_by': 'Action Agent'})
    if status in ('approved', 'auto_approved'):
        item['approval_id'] = new_approval_id()  # every approval gets an ID, also the risk policy's
    if executed:
        item['executed_at'] = now
    if result:
        item['result'] = result[:500]
    return item


def new_approval_id() -> str:
    """An approval ID in the same APR- form as the SRE dashboard and the email approval page."""
    return 'APR-' + uuid.uuid4().hex[:16].upper()


def row_id(key: str) -> str:
    """A stable REQ- ID for one tool call, so a repeated write is a no-op."""
    return 'REQ-' + hashlib.sha256(key.encode()).hexdigest()[:12].upper()


class ApprovalHook(HookProvider):
    """MEDIUM and HIGH risk write tools run only after a person approves that exact call.

    risk_of(tool_name) returns 'LOW', 'MEDIUM' or 'HIGH'.
    request_approval(action_name, risk_level, description, sql_statement) is the approval flow
    and returns a dict with 'status' ('approved', 'rejected', 'expired', 'timeout', ...) and,
    for the email/SRE dashboard flow, 'request_id'.
    """

    def __init__(self, write_tools: Iterable[str], risk_of: Callable[[str], str],
                 request_approval: Callable[..., Dict[str, Any]], timeout_minutes: int = 30,
                 approval_tool: str = 'request_human_approval'):
        self.write_tools = set(write_tools)
        self.risk_of = risk_of
        self.request_approval = request_approval
        self.timeout_minutes = timeout_minutes
        self.approval_tool = approval_tool
        self._lock = threading.Lock()
        self._model_approvals: List[Dict[str, Any]] = []   # approved by the model's own request this request
        # toolUseId -> {'id': approval ID, 'status': approval status}, for the audit
        self.approval_for: Dict[str, Dict[str, str]] = {}

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._reset)
        # Run after other BeforeToolCall hooks, so the inputs checked are the inputs that run.
        registry.add_callback(BeforeToolCallEvent, self._before_tool, order=HookOrder.INTERVENTION_INPUT)
        registry.add_callback(AfterToolCallEvent, self._after_tool)

    def _reset(self, event: BeforeInvocationEvent) -> None:
        with self._lock:
            self._model_approvals.clear()
            self.approval_for.clear()

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        # Remember approvals the model asked for itself, so the person is not asked twice.
        if event.tool_use.get('name') != self.approval_tool or event.cancel_message:
            return
        payload = result_payload(event.result)
        if payload.get('status') != 'approved':
            return
        args = event.tool_use.get('input') or {}
        with self._lock:
            self._model_approvals.append({
                'action': args.get('action_name', ''),
                'sql': args.get('sql_statement', '') or '',
                'text': f"{args.get('description', '')}\n{args.get('sql_statement', '')}",
                'request_id': payload.get('request_id') or 'terminal',
            })

    def _match_model_approval(self, name: str, tool_input: Dict[str, Any]):
        """(approval ID, None) to reuse, (approval ID, message) to cancel, or (None, None) to ask a person."""
        with self._lock:
            approvals = [a for a in self._model_approvals if a['action'] == name]
        if not approvals:
            return None, None
        sql_key = SQL_INPUTS.get(name)
        if sql_key:
            for a in approvals:
                if _norm_sql(a['sql']) == _norm_sql(tool_input.get(sql_key, '')):
                    return a['request_id'], None
            rid = approvals[-1]['request_id']
            which = 'the approval in the terminal' if rid == 'terminal' else f'approval {rid}'
            return rid, (f"Not run: the SQL is different from what {which} approved. "
                         f"No change was made. Ask again to approve the new SQL.")
        values = [str(v) for k, v in tool_input.items() if k not in NOTE_INPUTS]
        for a in approvals:
            if all(v in a['text'] for v in values):
                return a['request_id'], None
        return None, None

    async def _before_tool(self, event: BeforeToolCallEvent) -> None:
        name = event.tool_use.get('name')
        if name not in self.write_tools or event.cancel_tool:
            return
        risk = self.risk_of(name)
        if risk == 'LOW':
            return
        tool_input = dict(event.tool_use.get('input') or {})
        approved_hash = inputs_hash(tool_input)

        tool_use_id = event.tool_use.get('toolUseId', '')
        request_id, cancel = self._match_model_approval(name, tool_input)
        if cancel:
            self._remember(tool_use_id, request_id, 'approved')  # approved, then cancelled: SQL changed
            event.cancel_tool = cancel
            return
        if not request_id:
            sql_key = SQL_INPUTS.get(name)
            sql = tool_input.get(sql_key, '') if sql_key else ''
            # The approval flow waits for a person (up to the approval timeout); keep the event loop free.
            details = describe_call(name, tool_input)
            note = PRECHECK_NOTES.pop(tool_use_id, '')
            if note:
                details += '\n' + note
            answer = await asyncio.to_thread(
                self.request_approval, name, risk, details, sql)
            status = (answer or {}).get('status', 'error')
            # No request ID: decided at the terminal prompt, or the request failed before a row existed.
            request_id = (answer or {}).get('request_id') or ('terminal' if status in ('approved', 'rejected') else '')
            if status != 'approved':
                self._remember(tool_use_id, request_id, status)
                event.cancel_tool = self._refusal(status, request_id, answer)
                return

        # The inputs must still be the ones that were approved.
        if inputs_hash(event.tool_use.get('input') or {}) != approved_hash:
            self._remember(tool_use_id, request_id, 'approved')
            event.cancel_tool = (f'Not run: the inputs changed after approval {request_id}. '
                                 f'No change was made.')
            return
        self._remember(tool_use_id, request_id, 'approved')

    def _remember(self, tool_use_id: str, request_id: str, status: str) -> None:
        with self._lock:
            self.approval_for[tool_use_id] = {'id': request_id or '', 'status': status}

    def _refusal(self, status: str, request_id: str, answer: Dict[str, Any]) -> str:
        if not request_id:
            detail = (answer or {}).get('error') or (answer or {}).get('message') or status
            return f'Not run: the approval request failed ({detail}). No change was made.'
        if request_id == 'terminal':
            if status == 'rejected':
                return 'Not run: the operator rejected it in the terminal. No change was made.'
            return f'Not run: it was not approved ({status}). No change was made.'
        if status == 'rejected':
            by = (answer or {}).get('decided_by')
            via = (answer or {}).get('decided_via') or 'email'
            return (f"Not run: approval {request_id} was rejected{' by ' + by if by else ''} "
                    f"{'on the ' + via if via == 'SRE dashboard' else 'via ' + via}. No change was made.")
        if status in ('expired', 'timeout'):
            return (f'Not run: approval {request_id} got no answer within {self.timeout_minutes} '
                    f'minutes and expired. No change was made.')
        detail = (answer or {}).get('error') or (answer or {}).get('message') or status
        return f'Not run: the approval request failed ({detail}). No change was made.'


PRECHECK_PREFIX = 'Pre-check: '
# Pre-check warnings by toolUseId, for the approval request only (see PrecheckHook).
PRECHECK_NOTES: Dict[str, str] = {}


class PrecheckHook(HookProvider):
    """Deterministic checks before a write tool asks anyone to approve it.

    checks maps a tool name to check(tool_input) -> (verdict, message):
      'skip'  no change is needed (for example the index already exists): the call is cancelled
              before approval, so nobody is asked to approve a no-op
      'warn'  the change is allowed but doubtful: the message is added to the approval request,
              so the approver sees it next to the SQL (the model's own inputs are not changed)
      'ok'    nothing to add
    A check that fails (database unreachable) never blocks: the call goes on as before.
    """

    def __init__(self, checks: Dict[str, Callable[[Dict[str, Any]], Any]]):
        self.checks = dict(checks)

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        # After OneActionHook (also SDK_FIRST, registered earlier), before ApprovalHook.
        registry.add_callback(BeforeToolCallEvent, self._before_tool, order=HookOrder.SDK_FIRST)

    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        check = self.checks.get(event.tool_use.get('name'))
        if not check or event.cancel_tool:
            return
        tool_input = event.tool_use.get('input') or {}
        try:
            verdict, message = check(tool_input)
        except Exception as e:
            print(f"  [Pre-check] skipped: {type(e).__name__}", flush=True)
            return
        if verdict == 'skip':
            print(f"  [Pre-check] {message}", flush=True)
            event.cancel_tool = PRECHECK_PREFIX + message
        elif verdict == 'warn':
            print(f"  [Pre-check] {message}", flush=True)
            # Kept out of tool_input: the model would read it in its own call and disown it.
            PRECHECK_NOTES[event.tool_use.get('toolUseId', '')] = 'Pre-check warning: ' + message


class OneActionHook(HookProvider):
    """At most one write tool call per request. The first write call attempted takes the slot."""

    MESSAGE = 'Only one change per request. Ask again for the next change.'

    def __init__(self, write_tools: Iterable[str]):
        self.write_tools = set(write_tools)
        self._lock = threading.Lock()
        self._used: Optional[str] = None

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._reset)
        # Before ApprovalHook, so a second change is refused without asking anyone to approve it.
        registry.add_callback(BeforeToolCallEvent, self._before_tool, order=HookOrder.SDK_FIRST)

    def _reset(self, event: BeforeInvocationEvent) -> None:
        with self._lock:
            self._used = None

    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        if event.tool_use.get('name') not in self.write_tools:
            return
        with self._lock:
            if self._used is None:
                self._used = event.tool_use.get('toolUseId', '')
                return
        event.cancel_tool = self.MESSAGE


class AuditHook(HookProvider):
    """One audit record per write tool call: printed as a short line (unless print_line is False),
    passed to sink(record) if given, and stored as exactly one row in the approval table:

      LOW, ran                      new row, status auto_approved, decided_via 'risk policy (LOW)'
      approved row (REQ-...), ran   that row gets executed_at and result (record_results=True)
      approved, then cancelled      that row gets status cancelled and the reason
      rejected / expired            that row already says so; nothing more to write
      one-change limit              new row, status blocked, decided_via 'one-change hook'
      decided at the terminal       new row, status approved/rejected, decided_via 'terminal'

    If guardrail_id is set, a request the Bedrock guardrail blocked also gets a blocked row.
    """

    def __init__(self, write_tools: Iterable[str], sink: Optional[Callable[[Dict[str, Any]], None]] = None,
                 approval_hook: Optional[ApprovalHook] = None, print_line: bool = True,
                 table: Optional[AuditTable] = None, context: Optional[RequestContext] = None,
                 risk_of: Optional[Callable[[str], str]] = None, record_results: bool = True,
                 guardrail_id: str = ''):
        self.write_tools = set(write_tools)
        self.sink = sink
        self.approval_hook = approval_hook
        self.print_line = print_line
        self.table = table
        self.context = context
        self.risk_of = risk_of or (lambda name: '')
        self.record_results = record_results
        self.guardrail_id = guardrail_id

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterToolCallEvent, self._after_tool)
        registry.add_callback(AfterInvocationEvent, self._after_invocation)

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        name = event.tool_use.get('name')
        if name not in self.write_tools:
            return
        tool_input = event.tool_use.get('input') or {}
        tool_use_id = event.tool_use.get('toolUseId', '')
        approval = {}
        if self.approval_hook:
            approval = self.approval_hook.approval_for.get(tool_use_id, {})
        # A tool that runs an approved request by ID (AgentCore execute_sql) names it in its input.
        approval_id = approval.get('id') or str(tool_input.get('request_id', ''))
        payload = result_payload(event.result)
        if event.cancel_message:
            outcome = 'cancelled'
        elif event.exception is not None or event.result.get('status') == 'error':
            outcome = 'error'
        else:
            outcome = str(payload.get('status') or event.result.get('status') or 'success')
        inputs = ', '.join(f'{k}={str(v)[:60]}' for k, v in tool_input.items())
        record = {
            'tool': name,
            'inputs': inputs[:300],
            'approval_id': approval_id,
            'approval_status': approval.get('status', ''),
            'outcome': outcome,
            'detail': str(event.cancel_message or payload.get('error') or payload.get('message') or '')[:300],
            'seconds': round(event.duration or 0.0, 1),
            'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        }
        if self.print_line:
            print(f"\n  [Audit] {name} | {record['outcome']} | approval {approval_id or '-'} | "
                  f"{record['seconds']}s | {record['inputs'][:120]}", flush=True)
        if self.sink:
            try:
                self.sink(record)
            except Exception as e:  # auditing must never break the action itself
                print(f"  [Audit] could not store the audit record: {e}", flush=True)
        if self.table:
            try:
                self._store(record, event, tool_input, tool_use_id)
            except Exception as e:
                print(f"  [Audit] could not store the audit row: {type(e).__name__}", flush=True)

    @staticmethod
    def _result_text(record: Dict[str, Any]) -> str:
        if record['outcome'] == 'success':
            return 'success'
        return record['outcome'] + (f": {record['detail']}" if record['detail'] else '')

    def _store(self, record: Dict[str, Any], event: AfterToolCallEvent, tool_input: Dict[str, Any],
               tool_use_id: str) -> None:
        name, outcome = record['tool'], record['outcome']
        aid, astatus = record['approval_id'], record['approval_status']
        one_change = event.cancel_message == OneActionHook.MESSAGE
        precheck = str(event.cancel_message or '').startswith(PRECHECK_PREFIX)
        ran = outcome != 'cancelled'

        if aid.startswith('REQ-') and not one_change:
            if ran and self.record_results:
                self.table.update(aid, {'executed_at': _now(), 'result': self._result_text(record)[:500]})
            elif not ran and astatus == 'approved':
                self.table.update(aid, {'status': 'cancelled', 'result': record['detail'][:500],
                                        'cancelled_at': _now()})
            return  # rejected or expired: the row already says so

        sql_key = SQL_INPUTS.get(name)
        sql = str(tool_input.get(sql_key, '')) if sql_key else ''
        risk = self.risk_of(name)
        if precheck:
            status, via, by = 'blocked', 'pre-check (no change needed)', 'pre-check'
        elif one_change:
            status, via, by = 'blocked', 'one-change hook', 'one-change hook'
        elif aid == 'terminal':
            status = 'cancelled' if (not ran and astatus == 'approved') else (astatus or 'approved')
            via, by = 'terminal', caller_identity().get('os_user', 'operator')
        elif not ran:
            status, via, by = 'blocked', 'approval hook', 'approval hook'
        else:
            status, via, by = 'auto_approved', f'risk policy ({risk or "LOW"})', 'risk policy'
        self.table.put(audit_row(
            self.context, row_id(tool_use_id), status, name, risk, describe_call(name, tool_input), sql,
            via, by, result=self._result_text(record) if ran else record['detail'], executed=ran))

    def _after_invocation(self, event: AfterInvocationEvent) -> None:
        if not (self.table and self.guardrail_id):
            return
        if getattr(event.result, 'stop_reason', None) != 'guardrail_intervened':
            return
        prompt = self.context.prompt if self.context else ''
        try:
            self.table.put(audit_row(
                self.context, row_id(f'guardrail-{uuid.uuid4()}'), 'blocked', 'request blocked', '',
                f'Request blocked by Bedrock guardrail {self.guardrail_id}: {prompt[:300]}', '',
                f'Bedrock guardrail {self.guardrail_id}', 'Bedrock guardrail',
                result='blocked by the Bedrock guardrail'))
        except Exception as e:
            print(f"  [Audit] could not store the guardrail audit row: {type(e).__name__}", flush=True)
