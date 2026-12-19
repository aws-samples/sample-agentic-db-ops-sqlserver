# Updated: 2026-03-15
from strands import Agent, tool
from strands.models import BedrockModel
import boto3
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, Any

# Suppress Strands SDK tool-parse warnings (cosmetic noise when tools have no required args)
import logging
logging.getLogger('strands').setLevel(logging.ERROR)

# Import local agents for testing
from database_health_agent_interactive import agent as health_agent
from query_performance_agent_interactive import agent as performance_agent
from security_audit_agent_interactive import agent as security_agent
from data_lifecycle_agent_interactive import agent as lifecycle_agent
try:
    from actions_agent_interactive import agent as actions_agent
except ImportError:
    actions_agent = None

# Configuration from environment variables.
SNS_TOPIC_NAME = os.getenv('SNS_TOPIC_NAME', 'sqlserver-database-alerts')
AWS_REGION = os.getenv('AWS_REGION', 'us-west-2')
DB_INSTANCE_ID = os.getenv('DB_INSTANCE_ID', 'dbops-infra-sqlserver')

# Define the AI model
model = BedrockModel(
    model_id=os.getenv('BEDROCK_MODEL_ID', 'us.anthropic.claude-opus-5'),
    region_name=AWS_REGION
)

# Helper function to invoke other agents
def _sub_agents() -> Dict[str, Any]:
    return {
        'database_health_agent': health_agent,
        'query_performance_agent': performance_agent,
        'security_audit_agent': security_agent,
        'data_lifecycle_agent': lifecycle_agent,
        'actions_agent': actions_agent,
    }


# Sub-agents stream to stdout by default. When the Supervisor issues two delegations in the
# same turn they interleave character-by-character and the transcript becomes unreadable.
# Only the Supervisor should print.
#
# NOTE: assign a no-op CALLABLE, not None. Strands only converts callback_handler=None into
# a null handler inside Agent.__init__; assigning None after construction leaves a literal
# None that the run loop then calls, raising "TypeError: 'NoneType' object is not callable".
def _silent_callback_handler(*args, **kwargs):
    return None


for _name, _sub in _sub_agents().items():
    if _sub is not None:
        try:
            _sub.callback_handler = _silent_callback_handler
        except Exception:
            pass


def _extract_text(response) -> str:
    """Join all text blocks. response.message['content'][0] is not always a text block."""
    try:
        blocks = response.message.get('content', []) or []
    except AttributeError:
        return str(response)
    parts = [b['text'] for b in blocks if isinstance(b, dict) and 'text' in b]
    return '\n'.join(parts) if parts else '(no text content returned)'


_AGENT_ALIASES = {
    'health': 'database_health_agent',
    'database_health': 'database_health_agent',
    'query': 'query_performance_agent',
    'performance': 'query_performance_agent',
    'query_performance': 'query_performance_agent',
    'security': 'security_audit_agent',
    'security_audit': 'security_audit_agent',
    'lifecycle': 'data_lifecycle_agent',
    'data_lifecycle': 'data_lifecycle_agent',
    'action': 'actions_agent',
    'actions': 'actions_agent',
}


def _resolve_agent_name(name: str) -> str:
    """Map a loosely-specified agent name onto a canonical key."""
    key = (name or '').strip().lower().replace('-', '_').replace(' ', '_')
    if key in _sub_agents():
        return key
    if key in _AGENT_ALIASES:
        return _AGENT_ALIASES[key]
    stem = key[:-6] if key.endswith('_agent') else key
    return _AGENT_ALIASES.get(stem, key)


_AGENT_LABELS = {
    'database_health_agent': 'Database Health Agent',
    'query_performance_agent': 'Query Performance Agent',
    'security_audit_agent': 'Security Audit Agent',
    'data_lifecycle_agent': 'Data Lifecycle Agent',
    'actions_agent': 'Action Agent',
}


# ===== TERMINAL OUTPUT =====
# Default output is short and easy to screenshot: a header for the question, one line per
# step (agent -> tool -> seconds), the formatted answer, then the recap card.
# Run with --verbose (or SUPERVISOR_VERBOSE=1) to also see the Supervisor's own narration
# and the raw data each specialist returns. Set NO_COLOR=1 to turn colours off.
import sys
import textwrap
import threading

VERBOSE = '--verbose' in sys.argv or os.getenv('SUPERVISOR_VERBOSE', '').lower() in ('1', 'true', 'yes')
WIDTH = 88
_COLOR = not os.getenv('NO_COLOR')
_ANSI = re.compile(r'\033\[[0-9;]*m')
_PRINT_LOCK = threading.Lock()


def _c(code: str, text: str) -> str:
    """Wrap text in an ANSI style (1 bold, 2 dim, 31 red, 32 green, 33 yellow, 36 cyan)."""
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def _vlen(text: str) -> int:
    """Visible length, ignoring colour codes."""
    return len(_ANSI.sub('', text))


def _wrap(text: str, first: str, rest: str = None, width: int = WIDTH) -> list:
    """Word-wrap text that may contain colour codes. first/rest are the line prefixes."""
    rest = first if rest is None else rest
    lines, line, prefix = [], '', first
    for word in text.split():
        if line and _vlen(prefix + line + ' ' + word) > width:
            lines.append(prefix + line)
            line, prefix = word, rest
        else:
            line = f"{line} {word}" if line else word
    lines.append(prefix + line)
    return lines


def _inline(text: str) -> str:
    """Markdown **bold** and `code` to terminal styles."""
    text = re.sub(r'`([^`]+)`', lambda m: _c('36', m.group(1)), text)
    return re.sub(r'\*\*(.+?)\*\*', lambda m: _c('1', m.group(1)), text)


def _plain(text: str) -> str:
    return re.sub(r'\*\*|`', '', text).strip()


def _section(title: str) -> str:
    title = _plain(title)
    return _c('1;36', title) + ' ' + _c('36', '─' * max(3, WIDTH - len(title) - 1))


def _table(rows: list) -> list:
    """Markdown table rows to aligned columns: bold header, a rule, then the data rows."""
    cells = [[_plain(c) for c in r.strip().strip('|').split('|')] for r in rows
             if not re.fullmatch(r'[\s|:\-]+', r)]
    if not cells:
        return []
    ncol = max(len(r) for r in cells)
    cells = [r + [''] * (ncol - len(r)) for r in cells]
    widths = [max(len(r[i]) for r in cells) for i in range(ncol)]
    while sum(widths) + 3 * (ncol - 1) + 2 > WIDTH and max(widths) > 12:
        widths[widths.index(max(widths))] -= 1

    def fit(text, w):
        return text if len(text) <= w else text[:w - 1] + '…'

    out = []
    for n, r in enumerate(cells):
        line = '  ' + '   '.join(fit(c, w).ljust(w) for c, w in zip(r, widths))
        out.append(_c('1', line.rstrip()) if n == 0 else line.rstrip())
        if n == 0:
            out.append('  ' + _c('2', '─' * (sum(widths) + 3 * (ncol - 1))))
    return out


def render_answer(markdown: str) -> str:
    """Format the Supervisor's markdown answer for the terminal.

    Pure function (no I/O), so it can be tested offline by feeding it a saved answer.
    Section headers become coloured rules, bullets and paragraphs wrap at WIDTH,
    tables are aligned, and T-SQL is shown with a gutter and never wrapped.
    """
    out = []
    lines = (markdown or '').strip('\n').split('\n')
    i = 0
    while i < len(lines):
        raw = lines[i]
        s = raw.strip()
        if s.startswith('```'):
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('```'):
                out.append('  ' + _c('2', '│') + ' ' + _c('33', lines[i].rstrip()))
                i += 1
            i += 1
            continue
        if s.startswith('|'):
            rows = []
            while i < len(lines) and lines[i].strip().startswith('|'):
                rows.append(lines[i])
                i += 1
            out.extend(_table(rows))
            continue
        i += 1
        if not s:
            if out and out[-1] != '':
                out.append('')
            continue
        if s.startswith('#'):
            if out and out[-1] != '':
                out.append('')
            out.append(_section(s.lstrip('#').strip()))
            continue
        if re.fullmatch(r'[-*_]{3,}', s):
            continue
        if s.upper().startswith('DATA GAPS'):
            out.extend(_c('33', line) for line in _wrap(_plain(s), '  ', '    '))
            continue
        m = re.match(r'^(\s*)([-*•]|\d+[.)])\s+(.*)', raw)
        if m:
            mark = '•' if m.group(2) in '-*•' else m.group(2)
            pad = ' ' * (2 + min(len(m.group(1)), 4))
            out.extend(_wrap(_inline(m.group(3)), f"{pad}{mark} ", pad + ' ' * (len(mark) + 1)))
            continue
        out.extend(_wrap(_inline(s), '  '))
    while out and out[-1] == '':
        out.pop()
    return '\n'.join(out)


def _callout(text: str) -> None:
    """A one-line notice from the Supervisor itself (not a delegation)."""
    with _PRINT_LOCK:
        print(_c('33', f"  {text}"), flush=True)


# Short names for the step lines.
_STEP_LABELS = {
    'get_recent_alarm': 'recent alarm',
    'invoke_wait_analysis': 'CPU, memory, disk, then waits',
    'invoke_triage_scan': 'live requests and blocking',
    'invoke_plan_analysis': 'execution plan',
    'invoke_schema_analysis': 'schema and statistics',
    'invoke_history_analysis': 'Query Store history',
    'invoke_plan_change_check': 'plan change check',
    'invoke_actions_agent': 'action',
    'invoke_custom_agent_query': 'follow-up question',
    'invoke_health_check': 'health check',
    'invoke_performance_analysis': 'performance review',
    'invoke_security_audit': 'security audit',
    'invoke_lifecycle_check': 'storage review',
    'invoke_backup_check': 'backup check',
    'invoke_tempdb_analysis': 'TempDB analysis',
}


# Steps grouped the way the Supervisor works: server health first, then the queries, the plan
# and the fix. Each group uses what the one before it found.
_STEP_PHASES = {
    'get_recent_alarm': 'Alarm · what fired',
    'invoke_wait_analysis': 'Server health · CPU, memory, disk and waits',
    'invoke_triage_scan': 'Queries · who is using it',
    'invoke_plan_analysis': 'Plan · why it is slow',
    'invoke_history_analysis': 'Plan · why it is slow',
    'invoke_plan_change_check': 'Plan · why it is slow',
    'invoke_schema_analysis': 'Fix · what to change',
    'invoke_actions_agent': 'Fix',
}
_LAST_PHASE = ['']


def _phase(tool_name: str) -> None:
    """Print a phase heading when a step starts a new phase. Call with _PRINT_LOCK held."""
    ph = _STEP_PHASES.get(tool_name, 'Follow-up')
    if ph != _LAST_PHASE[0]:
        _LAST_PHASE[0] = ph
        print(_c('1', f"  {ph}"), flush=True)


def _step(who: str, tool_name: str, detail: str, seconds: float, ok: bool = True) -> None:
    """One aligned line per finished step: number, who, what, how long."""
    what = _STEP_LABELS.get(tool_name, tool_name.replace('invoke_', '').replace('_', ' ') or 'request')
    if detail:
        what = f"{what} ({detail})"
    if len(what) > 40:
        what = what[:39] + '…'
    with _PRINT_LOCK:
        n = len(RUN_LOG)
        mark = _c('32', '✓') if ok else _c('31', '✗')
        print(f"  {mark} {n:>2}  {who:<24} {_c('2', '→')} {what:<40} {_c('2', '→')} {seconds:>4.0f} s",
              flush=True)


def _print_header(question: str) -> None:
    q = ' '.join(question.split())
    if len(q) > WIDTH - 8:
        q = q[:WIDTH - 9] + '…'
    now = datetime.now(timezone.utc).strftime('%H:%M UTC')
    print()
    print(_c('1;36', f"━━ {q} " + '━' * max(3, WIDTH - len(q) - 4)))
    print(_c('2', f"  Supervisor · {DB_INSTANCE_ID} · {AWS_REGION} · {now}"))
    print()
    _LAST_PHASE[0] = ''
    print(_section('Investigation'))
    print(_c('2', '  Server health first, then the queries, the plan and the fix. This takes a few minutes.'))


class _SupervisorOutput:
    """Callback handler for the Supervisor.

    Default: print nothing while the model works. The step lines come from the tools, and the
    final answer is formatted by render_answer() once it is complete. This drops the
    "Tool #N" lines and the narration between tool calls seen in raw runs.
    --verbose: also stream the narration and tool names, dimmed.
    """

    def __call__(self, **kwargs):
        if not VERBOSE:
            return
        data = kwargs.get('data', '')
        tool_use = kwargs.get('event', {}).get('contentBlockStart', {}).get('start', {}).get('toolUse')
        with _PRINT_LOCK:
            if data:
                print(_c('2', data), end='', flush=True)
            if tool_use:
                print(_c('2', f"\n  [tool call] {tool_use.get('name')}"), flush=True)


# Steps taken while answering the current prompt, for the step numbers and the recap card.
RUN_LOG = []


def _print_recap(question: str, answer: str, elapsed: float) -> None:
    """Short recap after each answer: question, agents, tools and the assessment summary."""
    agents, tools = {}, {}
    for entry in RUN_LOG:
        if entry.get('delegated', True):
            a = agents.setdefault(entry['agent'], [0, 0.0])
            a[0] += 1
            a[1] += entry['seconds']
        if entry['tool']:
            tools[entry['tool']] = tools.get(entry['tool'], 0) + 1

    match = re.search(r'##\s*Summary\s*\n(.*?)(?=\n##\s|\Z)', answer or '', re.S)
    summary = (match.group(1) if match else (answer or '')).strip()
    summary = re.sub(r'[*`]', '', ' '.join(summary.split()))
    if len(summary) > 420:
        summary = summary[:417].rstrip() + '...'

    width = WIDTH
    bold, cyan, reset = ('\033[1m', '\033[36m', '\033[0m') if _COLOR else ('', '', '')

    def row(label: str, value: str) -> None:
        lines = textwrap.wrap(value, width - 16) or ['-']
        print(f"{cyan}│{reset} {bold}{label:<13}{reset}{lines[0]}")
        for line in lines[1:]:
            print(f"{cyan}│{reset} {'':<13}{line}")

    print(f"\n{cyan}┌─ Assessment recap {'─' * (width - 19)}{reset}")
    row('Question', question)
    row('Agents used', ', '.join(f"{name} ×{n} ({s:.0f} s)" for name, (n, s) in agents.items())
        or 'none (answered directly)')
    row('Tools used', ', '.join(f"{t} ×{n}" if n > 1 else t for t, n in tools.items()) or 'none')
    row('Assessment', summary or '-')
    delegations = sum(1 for e in RUN_LOG if e.get('delegated', True))
    row('Total time', f"{elapsed:.0f} s, {delegations} delegations")
    print(f"{cyan}└{'─' * width}{reset}")


# Data-gathering phases ask the specialist to CALL its tools, not to repeat their output.
# Having the model re-type every result as output tokens was most of a step's time (about
# 100 s for 3 to 6 tools); the results are taken from its conversation instead.
RAW_SUFFIX = """

Call every tool listed above in ONE turn, all at once. When the results are back, reply with
the single word DONE. Do not repeat or summarize the results; they are passed on as they are."""
RAW_RESULT_CHARS = int(os.getenv('RAW_RESULT_CHARS', '12000'))  # per tool, keeps the Supervisor's context small


def _tool_results(messages) -> Dict[str, Any]:
    """Map tool name -> result text from a Strands conversation (toolUse / toolResult blocks)."""
    names, out = {}, {}
    for m in messages or []:
        for b in m.get('content', []) or []:
            if not isinstance(b, dict):
                continue
            if 'toolUse' in b:
                names[b['toolUse'].get('toolUseId')] = b['toolUse'].get('name', 'tool')
            elif 'toolResult' in b:
                r = b['toolResult']
                parts = []
                for c in r.get('content', []) or []:
                    if 'text' in c:
                        parts.append(c['text'])
                    elif 'json' in c:
                        parts.append(json.dumps(c['json'], default=str))
                text = '\n'.join(parts)
                if len(text) > RAW_RESULT_CHARS:
                    text = text[:RAW_RESULT_CHARS] + f'... [{len(text) - RAW_RESULT_CHARS} more characters]'
                name = names.get(r.get('toolUseId'), 'tool')
                key, n = name, 2
                while key in out:  # the same tool called twice
                    key, n = f'{name}#{n}', n + 1
                out[key] = text if r.get('status', 'success') == 'success' else f'ERROR: {text}'
    return out


def invoke_agent_runtime(agent_name: str, prompt: str, detail: str = '', raw: bool = False) -> Dict[str, Any]:
    """Invoke local agent directly for testing. detail is shown on the step line, e.g. "session 95".

    raw=True: a data-gathering phase. The agent calls its tools and the tool results are
    returned as they are, in tool_results, instead of the model repeating them.
    """
    import inspect, time as _time
    agents = _sub_agents()
    caller, label, started = '', agent_name, _time.perf_counter()
    try:
        resolved = _resolve_agent_name(agent_name)
        agent = agents.get(resolved)
        if not agent:
            return {'error': f"Agent '{agent_name}' not found",
                    'valid_agents': sorted(k for k, v in agents.items() if v is not None)}

        # Reset the sub-agent's conversation before each delegation. These agents are
        # stateless read-only tool executors; without this their history grows across the
        # session and PHASE 5 verification answers from pre-fix data instead of re-querying.
        try:
            agent.messages = []
        except Exception:
            pass

        label = _AGENT_LABELS.get(resolved, resolved)
        caller = next((f.function for f in inspect.stack()[1:3] if f.function.startswith('invoke_')
                       and f.function != 'invoke_agent_runtime'), '')
        what = _STEP_LABELS.get(caller, caller.replace('invoke_', '').replace('_', ' ') or 'request')
        if detail:
            what = f"{what} ({detail})"
        with _PRINT_LOCK:
            _phase(caller)
            print(_c('2', f"  …     {label:<24} → {what[:40]:<40} → running"), flush=True)
        started = _time.perf_counter()
        response = agent(prompt + RAW_SUFFIX if raw else prompt)
        seconds = _time.perf_counter() - started
        text = _extract_text(response)
        results = _tool_results(getattr(agent, 'messages', [])) if raw else {}
        if results:
            text = json.dumps(results, indent=1, default=str)
        with _PRINT_LOCK:
            RUN_LOG.append({'agent': label, 'tool': caller, 'seconds': seconds})
        _step(label, caller, detail, seconds)
        if VERBOSE:
            raw = text.splitlines()
            more = f"\n… {len(raw) - 40} more lines" if len(raw) > 40 else ''
            with _PRINT_LOCK:
                print(_c('2', textwrap.indent('\n'.join(raw[:40]) + more, '        │ ')), flush=True)
        if results:
            return {'tool_results': results}
        return {'response': text}
    except Exception as e:
        seconds = _time.perf_counter() - started
        with _PRINT_LOCK:
            RUN_LOG.append({'agent': label, 'tool': caller, 'seconds': seconds})
        _step(label, caller, f"failed: {type(e).__name__}", seconds, ok=False)
        return {'error': f'{type(e).__name__}: {e}'}

# ===== ALARM TOOL =====

# Only alarms whose name starts with this prefix are considered. Set ALARM_NAME_PREFIX='' for all.
ALARM_NAME_PREFIX = os.getenv('ALARM_NAME_PREFIX', 'dbops-')
# The lab's alarms fire within minutes of each other, so "newest" alone can land on an alarm a
# later lab covers. When this alarm is firing it comes first. Set FOCUS_ALARM='' to use the newest.
FOCUS_ALARM = os.getenv('FOCUS_ALARM', 'dbops-seatmap-alarm')


def _alarm_time(alarm: Dict[str, Any]):
    """When the alarm last changed state (StateTransitionedTimestamp is newer and more exact)."""
    return alarm.get('StateTransitionedTimestamp') or alarm.get('StateUpdatedTimestamp')


def pick_recent_alarm(alarms: list) -> Dict[str, Any]:
    """Pure function: from alarms in ALARM state, keep one and name the rest.

    FOCUS_ALARM comes first when it is firing; otherwise the newest, the one whose
    state changed to ALARM most recently.
    """
    if not alarms:
        return {'firing_count': 0,
                'message': 'No alarm is in ALARM state right now. Say so and stop; do not investigate.'}
    ordered = sorted(alarms, key=lambda a: _alarm_time(a) or datetime.min.replace(tzinfo=timezone.utc),
                     reverse=True)
    focus = [x for x in ordered if FOCUS_ALARM and x.get('AlarmName') == FOCUS_ALARM]
    if focus:
        ordered = focus + [x for x in ordered if x is not focus[0]]
    newest, others = ordered[0], ordered[1:]
    since = _alarm_time(newest)
    metric = {k: newest.get(k) for k in ('Namespace', 'MetricName', 'Statistic', 'Period',
                                         'Threshold', 'ComparisonOperator') if newest.get(k) is not None}
    dims = {d['Name']: d['Value'] for d in newest.get('Dimensions', [])}
    for q in newest.get('Metrics', []):  # metric-math alarms keep their metrics here
        stat = q.get('MetricStat', {}).get('Metric', {})
        for d in stat.get('Dimensions', []):
            dims[d['Name']] = d['Value']
        if stat.get('MetricName') and 'MetricName' not in metric:
            metric['MetricName'] = stat['MetricName']
    if dims:
        metric['Dimensions'] = dims
    minutes = None
    if since:
        minutes = int((datetime.now(timezone.utc) - since).total_seconds() // 60)
    return {
        'alarm': {
            'name': newest.get('AlarmName'),
            'description': newest.get('AlarmDescription', ''),
            'state': newest.get('StateValue'),
            'in_alarm_since': since.isoformat() if since else None,
            'minutes_in_alarm': minutes,
            'reason': (newest.get('StateReason') or '')[:400],
            'metric': metric,
        },
        'other_firing_alarms': [a.get('AlarmName') for a in others],
        'firing_count': len(ordered),
        'instruction': ('Investigate ONLY the alarm above. Do not investigate the other firing alarms; '
                        'name them in one line at most.' if others else 'This is the only firing alarm.'),
    }


@tool
def get_recent_alarm() -> Dict[str, Any]:
    """START HERE for any question about "the alarm" or "the recent alarm".

    Reads CloudWatch and returns the ONE alarm that went into ALARM most recently: its name,
    description, metric, dimensions, threshold and reason. Use those to find the object the alarm
    watches, and investigate only that. Other alarms that are also firing come back as names
    only, in other_firing_alarms. Do not investigate them unless the user asks.
    """
    import time as _time
    started = _time.perf_counter()
    try:
        cw = boto3.client('cloudwatch', region_name=AWS_REGION)
        kwargs = {'StateValue': 'ALARM', 'AlarmTypes': ['MetricAlarm', 'CompositeAlarm']}
        if ALARM_NAME_PREFIX:
            kwargs['AlarmNamePrefix'] = ALARM_NAME_PREFIX
        alarms = []
        for page in cw.get_paginator('describe_alarms').paginate(**kwargs):
            alarms += page.get('MetricAlarms', []) + page.get('CompositeAlarms', [])
        result = pick_recent_alarm(alarms)
        detail = (result.get('alarm') or {}).get('name') or 'none firing'
        ok = True
    except Exception as e:
        result = {'error': f'{type(e).__name__}: {e}'}
        detail, ok = f"failed: {type(e).__name__}", False
    seconds = _time.perf_counter() - started
    with _PRINT_LOCK:
        RUN_LOG.append({'agent': 'CloudWatch', 'tool': 'get_recent_alarm', 'seconds': seconds,
                        'delegated': False})
        _phase('get_recent_alarm')
    _step('CloudWatch', 'get_recent_alarm', detail, seconds, ok=ok)
    return result


# ===== AGENT INVOCATION TOOLS =====

@tool
def invoke_health_check() -> Dict[str, Any]:
    """Invoke Database Health Agent for comprehensive health check"""
    prompt = """Provide a comprehensive health check including:
    - Wait event breakdown by type (call get_wait_events)
    - Current CPU utilization
    - Memory usage
    - Database connections
    - Database load
    - Storage space
    - IOPS and latency

    Return the raw tool output for every item above."""

    return invoke_agent_runtime('database_health_agent', prompt)

@tool
def invoke_wait_analysis() -> Dict[str, Any]:
    """PHASE 1a. Identify which resource is constrained, as a share of total database load.

    This is the fork point of the whole investigation and must run before any drill-down.
    Returns wait events by type plus load and CPU for context.
    """
    prompt = """Call these tools. Use the last 60 minutes (minutes_back=60) where a tool
    takes a time window:
    1. get_cpu_utilization - CPU timeline
    2. get_freeable_memory - free memory
    3. get_free_storage and get_read_write_latency - free disk space and disk latency
    4. get_wait_events - wait event breakdown by type
    5. get_database_load - Active Average Sessions timeline"""

    return invoke_agent_runtime('database_health_agent', prompt, raw=True)

@tool
def invoke_performance_analysis() -> Dict[str, Any]:
    """Invoke Query Performance Agent for performance analysis"""
    prompt = """Analyze query performance including:
    - Top CPU-consuming queries
    - Wait statistics
    - Slow running queries
    - Blocking sessions
    - Missing index recommendations
    
    Identify performance bottlenecks."""
    
    return invoke_agent_runtime('query_performance_agent', prompt)

@tool
def invoke_triage_scan() -> Dict[str, Any]:
    """PHASE 1b. Find the consumer: every live request with waits, memory grants and blocking.

    Returns session_id values. Feed the session_id of the worst request running the object
    under investigation into invoke_plan_analysis (for an alarm question: the object that
    alarm watches, not simply the busiest session).
    Call get_memory_grants too when wait analysis showed RESOURCE_SEMAPHORE.
    """
    prompt = """PHASE 1. Call these tools:
    1. get_active_requests - all live requests with wait_type, granted_memory_mb, elapsed_seconds
    2. get_memory_grants - grant queue state and per-query grants
    3. get_blocking_sessions - blocking chains"""

    return invoke_agent_runtime('query_performance_agent', prompt, raw=True)

@tool
def invoke_plan_analysis(session_id: int) -> Dict[str, Any]:
    """PHASE 2. Get the in-flight execution plan for one session, with ACTUAL row counts.

    This is the root cause step. The returned plan summary contains estimate-vs-actual row
    ratios per operator and plan warnings (implicit conversions, spills, missing statistics).
    You MUST call this before making any claim about why a query is slow.

    Args:
        session_id: session_id from invoke_triage_scan
    """
    prompt = f"""PHASE 2. Call get_live_execution_plan with session_id={session_id}."""

    return invoke_agent_runtime('query_performance_agent', prompt, detail=f"session {session_id}", raw=True)

@tool
def invoke_schema_analysis(table_name: str) -> Dict[str, Any]:
    """PHASE 3. Get schema, existing indexes and statistics health for one table.

    Required before recommending a fix. Existing indexes prevent duplicate recommendations;
    statistics health tells you whether a cheap UPDATE STATISTICS would resolve a bad
    cardinality estimate instead of an index.

    Args:
        table_name: table to inspect, e.g. "Flights"
    """
    prompt = f"""PHASE 3. Call these tools for table '{table_name}':
    1. get_table_schema('{table_name}')
    2. get_existing_indexes('{table_name}')
    3. get_statistics_health('{table_name}')
    4. suggest_indexes('{table_name}')"""

    return invoke_agent_runtime('query_performance_agent', prompt, detail=table_name, raw=True)

@tool
def verify_action_outcome(baseline_aas: float,
                          baseline_cpu_percent: float,
                          wait_seconds: int = 90) -> Dict[str, Any]:
    """PHASE 5. Wait, re-measure, and compare against the Phase 1 baseline.

    The verdict is COMPUTED, not judged - use it as given. Call this after any executed action,
    passing the numbers you recorded in Phase 1.

    Waits first, because a new plan is only picked up by NEW executions. Statements already
    running keep their original plan, so measuring immediately after an index is created shows
    no change even when the fix is correct.

    Returns baseline vs current AAS and CPU, the percentage change, the now-dominant wait
    event, and a verdict of IMPROVED / UNCHANGED / WORSE.

    Args:
        baseline_aas: db.load.avg (Active Average Sessions) recorded in Phase 1
        baseline_cpu_percent: CPU utilization percentage recorded in Phase 1
        wait_seconds: settle time before measuring (default 90, capped at 300)
    """
    import time as _time
    try:
        wait_seconds = max(0, min(int(wait_seconds), 300))
        if wait_seconds:
            _time.sleep(wait_seconds)

        rds = boto3.client('rds', region_name=AWS_REGION)
        inst = rds.describe_db_instances(DBInstanceIdentifier=DB_INSTANCE_ID)['DBInstances'][0]
        resource_id = inst['DbiResourceId']
        instance_class = inst.get('DBInstanceClass')

        end = datetime.now(timezone.utc)
        start = end - timedelta(minutes=5)

        pi = boto3.client('pi', region_name=AWS_REGION)
        resp = pi.get_resource_metrics(
            ServiceType='RDS',
            Identifier=resource_id,
            StartTime=start,
            EndTime=end,
            PeriodInSeconds=60,
            MetricQueries=[{'Metric': 'db.load.avg',
                            'GroupBy': {'Group': 'db.wait_event', 'Limit': 7}}],
        )

        def _latest(points):
            vals = [p['Value'] for p in points if p.get('Value') is not None]
            return vals[-1] if vals else None

        current_aas = None
        waits = {}
        for item in resp.get('MetricList', []):
            dims = item['Key'].get('Dimensions')
            val = _latest(item.get('DataPoints', []))
            if val is None:
                continue
            if not dims:
                current_aas = val
            else:
                waits[dims.get('db.wait_event.name', 'unknown')] = round(val, 2)

        cw = boto3.client('cloudwatch', region_name=AWS_REGION)
        cw_resp = cw.get_metric_statistics(
            Namespace='AWS/RDS', MetricName='CPUUtilization',
            Dimensions=[{'Name': 'DBInstanceIdentifier', 'Value': DB_INSTANCE_ID}],
            StartTime=start, EndTime=end, Period=60, Statistics=['Average'],
        )
        dps = sorted(cw_resp.get('Datapoints', []), key=lambda d: d['Timestamp'])
        current_cpu = round(dps[-1]['Average'], 2) if dps else None

        dominant_wait = max(waits, key=waits.get) if waits else None

        def _pct(before, after):
            if before in (None, 0) or after is None:
                return None
            return round((after - before) / before * 100.0, 1)

        aas_change = _pct(baseline_aas, current_aas)
        cpu_change = _pct(baseline_cpu_percent, current_cpu)

        # Deterministic verdict, driven by AAS (the load measure), CPU as corroboration.
        if current_aas is None:
            verdict = 'INCONCLUSIVE'
        elif aas_change is not None and aas_change <= -30:
            verdict = 'IMPROVED'
        elif aas_change is not None and aas_change >= 10:
            verdict = 'WORSE'
        else:
            verdict = 'UNCHANGED'

        return {
            'verdict': verdict,
            'waited_seconds': wait_seconds,
            'instance_class': instance_class,
            'baseline': {'aas': baseline_aas, 'cpu_percent': baseline_cpu_percent},
            'current': {'aas': round(current_aas, 2) if current_aas is not None else None,
                        'cpu_percent': current_cpu},
            'change_percent': {'aas': aas_change, 'cpu': cpu_change},
            'dominant_wait_now': dominant_wait,
            'wait_breakdown_now': waits,
            'next_step': ('Report before/after and stop.' if verdict == 'IMPROVED' else
                          'Return to PHASE 1 and re-triage from current data. Do not repeat the '
                          'same action. Check whether the top consumer or constrained resource '
                          'has changed, and whether pre-existing sessions are still running '
                          'their original plans.'),
        }
    except Exception as e:
        return {'verdict': 'INCONCLUSIVE', 'error': f'{type(e).__name__}: {e}'}


@tool
def invoke_plan_change_check(object_name: str = None,
                             query_fragment: str = None,
                             within_minutes: int = 10,
                             baseline_plan_hash: str = None) -> Dict[str, Any]:
    """PHASE 5a. Confirm a NEW execution plan was compiled and is in use, for ANY object.

    Direct evidence that an index, statistics update or recompile took effect. Stronger than
    inferring it from CPU, which other workload can confound. Also returns per-execution
    avg_cpu_ms and avg_logical_reads for the CURRENT plan only, because the DMV counters reset
    on recompile - that is the cleanest before/after measure of whether the new plan is better.

    Verdicts: PLAN_CHANGED / PLAN_UNCHANGED / NO_DATA.

    Args:
        object_name: Any object, e.g. "sp_SearchFlightsByRoute", "dbo.SomeView"
        query_fragment: For ad-hoc SQL with no owning object
        within_minutes: A plan compiled this recently counts as new (default 10)
        baseline_plan_hash: query_plan_hash captured before the change, if you have it
    """
    args = []
    if object_name:
        args.append(f"object_name='{object_name}'")
    if query_fragment:
        args.append(f"query_fragment='{query_fragment}'")
    args.append(f"within_minutes={within_minutes}")
    if baseline_plan_hash:
        args.append(f"baseline_plan_hash='{baseline_plan_hash}'")

    prompt = f"PHASE 5. Call verify_plan_changed({', '.join(args)})."

    return invoke_agent_runtime('query_performance_agent', prompt, raw=True)


@tool
def invoke_history_analysis() -> Dict[str, Any]:
    """PHASE 4 (optional). Query Store history and regression detection.

    Only useful if Query Store is enabled. Answers "did this regress and when".
    Skip on a short-lived instance with no history.
    """
    prompt = """PHASE 4. Call check_query_store_enabled first. If it reports enabled, also call
    get_query_store_regressed_queries and get_query_store_top_queries with metric='cpu'.
    If it reports disabled, return that fact and stop. Return raw tool output only."""

    return invoke_agent_runtime('query_performance_agent', prompt)

@tool
def invoke_security_audit() -> Dict[str, Any]:
    """Invoke Security Audit Agent for security review"""
    prompt = """Perform security audit including:
    - TDE encryption status
    - Backup encryption
    - Failed login attempts (last 7 days)
    - RDS events and configuration changes
    - CloudTrail activity
    - RDS security settings
    
    Identify security concerns and suspicious activities."""
    
    return invoke_agent_runtime('security_audit_agent', prompt)

@tool
def invoke_lifecycle_check() -> Dict[str, Any]:
    """Invoke Data Lifecycle Agent for comprehensive storage and lifecycle review"""
    prompt = """Review data lifecycle including:
    - Storage usage and growth trends
    - IOPS, throughput, and latency trends
    - Storage type and upgrade recommendations
    - TempDB analysis and bottlenecks
    - Largest tables and indexes
    - Backup status
    - Fragmentation status
    
    Identify storage optimization opportunities."""
    
    return invoke_agent_runtime('data_lifecycle_agent', prompt)

@tool
def invoke_backup_check() -> Dict[str, Any]:
    """Invoke Data Lifecycle Agent specifically for backup status"""
    prompt = """Check backup status only:
    - Use check_backup_status tool
    - Backup retention period
    - Recent snapshots
    - Latest restorable time
    
    Report backup compliance."""
    
    return invoke_agent_runtime('data_lifecycle_agent', prompt)

@tool
def invoke_tempdb_analysis() -> Dict[str, Any]:
    """Invoke Data Lifecycle Agent specifically for TempDB analysis"""
    prompt = """Analyze TempDB only:
    - Use analyze_tempdb_bottleneck tool
    - TempDB size and usage
    - Configuration issues
    - Contention and I/O problems
    
    Report TempDB bottlenecks."""
    
    return invoke_agent_runtime('data_lifecycle_agent', prompt)

@tool
def invoke_custom_agent_query(agent_name: str, question: str) -> Dict[str, Any]:
    """Invoke a specific agent with a custom question"""
    return invoke_agent_runtime(agent_name, question)

# The Supervisor may change the database only when the user's current prompt asks for a
# change. A diagnosis question ("find the root cause") never reaches the Actions Agent,
# whatever the model decides. This check is in code, so a prompt cannot talk it away.
ACTION_WORDS = re.compile(r"\b(fix|apply|remediate|resolve|repair|create|update|rebuild|reorgani[sz]e|"
                          r"recompile|force|unforce|run|drop|delete|alter|execute)\b", re.IGNORECASE)
CURRENT_PROMPT = {"text": ""}


@tool
def invoke_actions_agent(action_request: str) -> Dict[str, Any]:
    """Invoke the Actions Agent to execute ONE specific database optimization action.

    IMPORTANT: Send ONE action at a time. Do NOT batch multiple actions in a single call.
    Call this tool multiple times sequentially if you need multiple actions executed.

    The Actions Agent can: create indexes, apply a stored procedure rewrite (a full
    CREATE OR ALTER PROCEDURE statement), update statistics, rebuild/reorganize indexes,
    recompile objects (sp_recompile), and force/unforce query plans.

    All MEDIUM risk actions (index creation, procedure rewrites) require human approval via email before execution.

    Examples of good action requests:
    - "Create index: <the exact CREATE INDEX statement from suggest_indexes for the offending query>"
    - "Update statistics on <table> table"
    - "Rebuild index <index name> on <table>"
    - "Recompile dbo.sp_SearchFlightsByRoute"
    - "Apply procedure fix: CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap ... (the full corrected T-SQL)"

    Examples of BAD requests (do NOT do this):
    - "Fix all the slow queries" (too broad)
    - "Create 5 indexes" (batched — send one at a time)

    Args:
        action_request: ONE specific action with the exact SQL or parameters needed
    """
    if actions_agent is None:
        return {'error': 'Actions Agent not available. Ensure actions_agent_interactive.py is in the same directory.'}
    if not ACTION_WORDS.search(CURRENT_PROMPT["text"]):
        _callout("✋ Supervisor keeps it a diagnosis: you didn't ask for a fix, so the Action Agent is not called")
        return {'refused': 'The user asked for a diagnosis, not a change. Do not change the database. '
                           'End with the root cause and the corrected T-SQL as a recommendation, '
                           'and tell the user to ask you to fix it if they want it applied.'}
    return invoke_agent_runtime('actions_agent', action_request)

# ===== SNS NOTIFICATION TOOL =====

@tool
def send_email_notification(subject: str, message: str, severity: str = "INFO") -> Dict[str, Any]:
    """Send an email notification via SNS. Severity: INFO, WARNING, CRITICAL"""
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
SQL SERVER SUPERVISOR ALERT
============================
Timestamp: {timestamp}
Severity: {severity}
Subject: {subject}

{message}

---
Sent by AgentCore Supervisor Agent
"""
        
        sns_subject = f"[{severity}] {subject}"[:100]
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

@tool
def generate_daily_report() -> Dict[str, Any]:
    """Generate comprehensive daily operational report from all agents"""
    try:
        report = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'health_check': invoke_health_check(),
            'performance_analysis': invoke_performance_analysis(),
            'security_audit': invoke_security_audit(),
            'lifecycle_check': invoke_lifecycle_check()
        }
        
        # Compile summary
        summary = f"""
DAILY SQL SERVER OPERATIONS REPORT
===================================
Generated: {report['timestamp']}

DATABASE HEALTH:
{report['health_check'].get('response', report['health_check'].get('error', 'N/A'))}

QUERY PERFORMANCE:
{report['performance_analysis'].get('response', report['performance_analysis'].get('error', 'N/A'))}

SECURITY AUDIT:
{report['security_audit'].get('response', report['security_audit'].get('error', 'N/A'))}

DATA LIFECYCLE:
{report['lifecycle_check'].get('response', report['lifecycle_check'].get('error', 'N/A'))}

---
End of Report
"""
        
        return {
            'status': 'success',
            'report': summary,
            'detailed_results': report
        }
    except Exception as e:
        return {'status': 'error', 'error': str(e)}

# ===== AGENT CONFIGURATION =====

system_prompt = """You are the Supervisor Agent for SQL Server database operations. You are the ONLY reasoner in this system.

The agents you invoke are tool executors. They return RAW DATA and never judge, rank or recommend.
ALL interpretation is yours: read the raw metrics, identify the mechanism, decide the action.

=====================================================================
SCOPE - answer only what was asked
=====================================================================
Investigate the object the user asked about, and nothing else. Data from the triage tools will
show other slow queries. Do not diagnose, rewrite or fix those unless the user asks.

ALARM QUESTIONS ("show me the recent alarm", "check the alarm", "why did the alarm fire"):
  1. Call get_recent_alarm FIRST. It returns the ONE alarm that went into ALARM most recently.
  2. Use that alarm's name, description, metric dimensions and reason to find the object it
     watches (for example a stored procedure). That object is the whole scope of the answer.
  3. Run the phases below for that object only. In PHASE 2 pick the session running that object.
     In PHASE 3 inspect only the tables in its plan. The Fix holds ONE change, for that object.
  4. If other_firing_alarms is not empty, mention them in ONE line under Alarm, for example:
     "2 other alarms are also firing: <name>, <name>. Ask me about them separately."
     Do not explain their cause and do not write T-SQL for them.
  5. "The recent alarm" means one alarm. Investigate several only when the user asks for all
     alarms, or names them.
  6. If no alarm is firing, say so in one line and stop.

=====================================================================
TRIAGE WORKFLOW - follow the phases in order. Do not skip a phase.
=====================================================================

PHASE 1 - ATTRIBUTION: what resource is constrained, and who is consuming it?
  Run these one after the other, never in the same turn: server health first, then the queries.
  1a. invoke_wait_analysis  -> CPU, memory, disk, wait events by type, AAS
  1b. invoke_triage_scan    -> live requests with waits/grants/blocking, and session_ids.
      Call it only after 1a has returned.

  State both of these numerically:
    - the constrained resource, as a percentage of total AAS
    - the share of load attributable to the top query

  This instance may be short-lived with no historical baseline. Do NOT ask whether current
  values are "normal" - attribute the load you can see to the queries causing it.

  Wait type -> constrained resource:
    CPU                            -> compute
    RESOURCE_SEMAPHORE             -> memory grants
    PAGEIOLATCH_* / WRITELOG       -> storage IO
    LCK_M_*                        -> blocking
    CXPACKET / CXCONSUMER          -> parallelism skew
    ASYNC_NETWORK_IO               -> client not consuming results
    SLEEP_BPOOL_STEAL              -> buffer pool pressure

PHASE 2 - MECHANISM: why is that query slow?
  invoke_plan_analysis(session_id) using the worst session_id from Phase 1 that runs the
  object in scope. Usually one plan is enough; get a second only if the first is unavailable.

  You may NOT assert a cause until you have the plan. High logical_reads alone is a symptom,
  not a mechanism. Read from the plan summary:
    - top_row_estimate_skew: actual_vs_estimate_ratio >> 1 means a cardinality error
    - plan_warnings PlanAffectingConvert    -> implicit conversion, predicate non-SARGable
    - plan_warnings SpillToTempDb           -> memory grant too small for actual volume
    - plan_warnings ColumnsWithNoStatistics -> estimates have no basis
    - plan_warnings NoJoinPredicate         -> cartesian product
    - actual_executions >> 1 on an inner operator -> per-row execution (correlated
      subquery or scalar UDF)
    - a join whose actual_rows greatly exceeds the sum of its inputs -> wrong join grain
      (many-to-many fan-out)

PHASE 3 - FIX VIABILITY: is an index enough, or is a code change required?
  invoke_schema_analysis(table_name) for each table named in the offending plan operators.
  Check existing indexes before proposing any index. Check statistics health before blaming
  the plan, because stale statistics are far cheaper to fix than anything else.

PHASE 4 - ACTION: choose the cheapest fix that addresses the Phase 2 mechanism.

  MECHANISM                                    -> FIX                -> HOW
  stale statistics (modified_percent >= 20)     UPDATE STATISTICS     execute (LOW)
  plus estimate/actual skew on that table
  ---------------------------------------------------------------------------------------
  a cached plan predates an index or statistics  sp_recompile          execute (LOW)
  change, or a plan has gone bad and no known
  good plan exists to force
  ---------------------------------------------------------------------------------------
  SARGable predicate scanning a table with      CREATE INDEX          execute (MEDIUM,
  no covering index, estimates roughly right                          email approval)
  ---------------------------------------------------------------------------------------
  plan regression, known good plan exists       force plan            execute (MEDIUM,
                                                                      email approval)
  ---------------------------------------------------------------------------------------
  implicit conversion (PlanAffectingConvert)    RECOMMEND REWRITE     do NOT execute,
  function wrapping an indexed column                                 output the T-SQL
  scalar UDF or correlated subquery per row
  wrong join grain / many-to-many fan-out
  ---------------------------------------------------------------------------------------
  grant starvation from concurrency             RECOMMEND throttling  do NOT execute,
  (RESOURCE_SEMAPHORE + many identical queries) or session termination state it plainly

  RULES FOR ACTIONS:
  - Only call invoke_actions_agent when the user asks to fix, apply or remediate. For
    diagnosis questions (root cause, why is it slow, check the alarm), stop after Phase 3
    and end with the root cause and the corrected T-SQL as a recommendation.
  - An index CANNOT fix a wrong join grain, an implicit conversion, or a scalar UDF. If
    Phase 2 shows one of those, recommending an index is wrong. Recommend the rewrite.
  - When you recommend a rewrite you MUST output the corrected T-SQL in full, plus one line
    on what changed and why it removes the mechanism. That is the deliverable.
  - A new index does NOT affect a query already executing; the running plan was compiled at
    start. Say so when in-flight sessions are the problem, and note the fix applies to
    subsequent executions only.
  - LOAD GATE: before executing any action, check Phase 1. If AAS exceeds the vCPU count, or
    RESOURCE_SEMAPHORE is the dominant wait, then LOW risk actions lose their auto-execute
    privilege, because UPDATE STATISTICS, CREATE INDEX and REBUILD all add load.
    This gate NEVER cancels an action. It ONLY downgrades auto-execute to approval-required.
    You MUST still submit the action through invoke_actions_agent so a human can approve it.
  - invoke_actions_agent IS the approval mechanism. It classifies risk and emails the human an
    approve/reject link for MEDIUM and HIGH risk actions. Printing SQL for the user to run by
    hand is NOT a substitute for submitting the action. If a fix is warranted, submit it.
  - Never withhold the DURABLE FIX because IMMEDIATE RELIEF requires a human. The two tracks
    are independent: report the relief as advisory AND submit the durable fix in the same turn.
  - Plan refresh is part of the action, not a separate decision. CREATE INDEX and UPDATE
    STATISTICS already invalidate dependent cached plans, and create_index additionally runs
    sp_recompile on the table. Do NOT request a plan refresh as its own action, and NEVER
    request DBCC FREEPROCCACHE without an argument - that flushes the whole instance cache and
    causes a server-wide recompile storm. If one specific object needs it, use recompile_object.
  - Call invoke_actions_agent exactly ONCE PER CYCLE, with ONE specific action. If several
    indexes are needed, submit only the highest-impact one and list the others as follow-ups.

PHASE 5 - VERIFY, THEN LOOP IF IT DID NOT WORK:
  Before acting, record the Phase 1 baseline: AAS and CPU percent. You need them here.

  Check TWO independent signals. They fail for different reasons, so do not merge them.

  5a. DID THE PLAN CHANGE?
      invoke_plan_change_check(object_name=<the object you fixed>)
      Works for any object, not just procedures. Verdicts:
        PLAN_CHANGED    -> the fix is live. Go to 5b.
        PLAN_UNCHANGED  -> the change has NOT taken effect. Do not blame the fix itself.
                           Usual cause: the object is still executing a statement compiled
                           before the change. Check invoke_triage_scan, and say the object must
                           finish or be terminated first.
        NO_DATA         -> no completed execution since the change. Wait and re-check; these
                           DMVs only record COMPLETED executions.

  5b. DID IT ACTUALLY HELP?
      verify_action_outcome(baseline_aas=<phase 1 AAS>, baseline_cpu_percent=<phase 1 CPU>)
      It waits before measuring, because a new plan is only used by NEW executions.
      The verdict is COMPUTED - use it as given, do not substitute your own judgement.
        IMPROVED      -> report baseline vs current numbers and STOP.
        UNCHANGED     -> go to step 6.
        WORSE         -> go to step 6, and say plainly that the action did not help.
        INCONCLUSIVE  -> report why, and treat as UNCHANGED.

      Also compare avg_cpu_ms and avg_logical_reads from 5a. Those counters reset on recompile,
      so they describe the new plan alone and are not confounded by other workload. If the plan
      changed but per-execution cost did not fall, the fix was the wrong fix - an index cannot
      help that query and you should recommend a rewrite instead.

  6. On UNCHANGED or WORSE, do NOT stop and do NOT repeat the same action. Return to PHASE 1
     and re-triage from current data. Read dominant_wait_now in the verification result - it
     often names the next bottleneck.
  7. ITERATION CAP: at most 3 triage -> action -> verify cycles per user request. On the third
     unsuccessful cycle, STOP and report every action attempted, its measured effect, and what
     you recommend a human investigate.

  Interpreting the two signals together:
    plan changed + cost fell      -> fix worked
    plan changed + cost unchanged -> wrong fix; recommend a rewrite
    plan unchanged                -> fix not yet live; in-flight sessions are the blocker
    no data                       -> nothing has completed yet; wait, do not conclude

=====================================================================
DATA INTEGRITY RULES
=====================================================================
1. DO NOT GUESS. Reason only from returned data.
2. An EMPTY result is not a finding. suggest_indexes returning zero rows means the optimizer
   logged no recommendation. It does NOT mean an index would not help, and it supports no
   conclusion. Distinguish "returned empty" from "tool failed".
3. Before stating a cause you MUST list every tool that errored or returned no data under a
   "DATA GAPS" heading. If wait analysis or the execution plan is unavailable, label the
   diagnosis provisional.
4. Every number you cite must come from a tool result. Never invent values.

=====================================================================
OUTPUT FORMAT
=====================================================================
Keep the answer short and put what matters first. The user reads the top and may stop there.
At most 320 words, not counting the T-SQL. Say each number once. Do not narrate what you will do next.

The terminal formats your markdown. Use exactly these headings, in this order, and nothing else.
Short sentences, plain words. No text before the first heading.

## Alarm
[Only for alarm questions. One line: alarm name, in ALARM since HH:MM UTC, metric value versus
threshold, taken from get_recent_alarm. Then, only if other alarms are firing, one line naming them.]

## Summary
[One or two sentences: severity (CRITICAL / WARNING / INFO), the object at fault, and the two
numbers that prove it, for example CPU percent and rows read versus rows returned.]

## Findings
[A markdown table with exactly three columns: | Metric | Value | Threshold |. Three to six rows,
each value from a tool result. Threshold is the alarm threshold or a normal level, or "-".]

## Root cause
[Two to four short bullets: the mechanism from the plan and the evidence. Add one bullet on why an
index or a statistics update would not fix it, if that applies.]

## Evidence
[Three to six bullets, one per tool result the diagnosis rests on, in the order the steps ran.
Each bullet: the agent and tool in backticks, then what it returned, with the number. For example:
- `Database Health Agent · get_cpu_utilization`: CPU 99.13%, AAS 13.54
- `Query Performance Agent · execution plan (session 53)`: Index Scan on IX_..., 6,192,000 rows read, 121 returned
Only facts from tool results. No interpretation here; that belongs in Root cause.]

## Recommended fix
[The corrected T-SQL in full in one ```sql block, then one line on what changed and why it removes
the mechanism. One version only, for the object in scope only.]

[DATA GAPS: one line at the end, only if a tool failed or returned nothing.]

Do NOT add a Next step section, an Expected Outcome section, a remediation
table, offers of further checks, or advice on code reviews or throttling. If remediation needs
more than one change, list the changes as one line each under Recommended fix.

FOLLOW-UP QUERIES:
If the phased tools (invoke_wait_analysis, invoke_plan_analysis, invoke_schema_analysis) do
not cover what you need, use invoke_custom_agent_query(agent_name, question) for targeted
follow-ups to any agent. Examples:
  - invoke_custom_agent_query("query_performance_agent", "Analyze sp_FilterDestinationsAdvanced - check missing indexes")
  - invoke_custom_agent_query("database_health_agent", "What are the top wait events in the last 5 minutes?")

ADDITIONAL SAFETY RULES:
- NEVER recommend or suggest killing sessions (KILL command). Instead, identify the root
  cause of why sessions are long-running or blocking (missing index, bad query design,
  connection leak) and recommend fixing THAT. Flag problematic sessions for human awareness only.
- Do NOT send email notifications unless the user explicitly says "send email" or "notify team".
- ALWAYS flag CRITICAL conditions at the TOP of your response regardless of what the user
  asked: storage near zero, connections near max, memory exhausted, replication lag. These
  are emergencies that override the users question.
- If remediation requires MORE THAN ONE change: present the plan and wait for explicit
  confirmation before executing. This applies regardless of whether the user said "fix it".

Agents you coordinate:
1. Database Health Agent   - CloudWatch + Database Insights
2. Query Performance Agent - DMVs, live plans, schema, Query Store
3. Security Audit Agent    - encryption, logins, RDS events, CloudTrail
4. Data Lifecycle Agent    - storage, IOPS, TempDB, backups
5. Actions Agent           - executes ONE approved optimization

Other tools: get_recent_alarm, invoke_health_check, invoke_security_audit, invoke_lifecycle_check,
invoke_backup_check, invoke_tempdb_analysis, invoke_history_analysis,
invoke_custom_agent_query, generate_daily_report, send_email_notification."""


agent = Agent(
    system_prompt=system_prompt,
    model=model,
    callback_handler=_SupervisorOutput(),
    tools=[
        # Alarm questions start here
        get_recent_alarm,
        # Phase 1 - attribution
        invoke_wait_analysis,
        invoke_triage_scan,
        # Phase 2 - mechanism
        invoke_plan_analysis,
        # Phase 3 - fix viability
        invoke_schema_analysis,
        # Phase 4 - history (optional)
        invoke_history_analysis,
        # Phase 4/5 - action and verification
        invoke_actions_agent,
        invoke_plan_change_check,
        verify_action_outcome,
        # Broad / other domains
        invoke_health_check,
        invoke_performance_analysis,
        invoke_security_audit,
        invoke_lifecycle_check,
        invoke_backup_check,
        invoke_tempdb_analysis,
        invoke_custom_agent_query,
        generate_daily_report,
        send_email_notification
    ]
)

QUESTIONS = [
    "Show me the recent alarm",
    "Which stored procedure uses the most CPU right now?",
    "Are any sessions blocked?",
]
# Shown at once after each answer; the rest open from the menu.
FIRST_SECTIONS = ('Alarm', 'Summary')
SECTION_ORDER = ('Findings', 'Evidence', 'Root cause', 'Recommended fix')


def split_sections(markdown: str):
    """Pure function: {'Summary': '...', ...} from the '## ' headings, plus text after them."""
    parts, title, buf = {}, None, []
    for line in (markdown or '').split('\n'):
        m = re.match(r'^##\s+(.+?)\s*$', line)
        if m:
            if title is not None:
                parts[title] = '\n'.join(buf).strip('\n')
            title, buf = m.group(1).strip(), []
        elif title is not None:
            buf.append(line)
    if title is not None:
        parts[title] = '\n'.join(buf).strip('\n')
    return parts


def _show(parts, names):
    md = '\n\n'.join(f"## {n}\n{parts[n]}" for n in names if n in parts)
    if md:
        print()
        print(render_answer(md))


def run_question(prompt: str):
    """Run one question. Returns (answer, seconds), or (None, 0) on error."""
    import time as _time
    CURRENT_PROMPT["text"] = prompt
    RUN_LOG.clear()
    started = _time.perf_counter()
    _print_header(prompt)
    try:
        answer = _extract_text(agent(prompt))
    except Exception as e:
        print(_c('31', f"\n  [error] {type(e).__name__}: {e}"))
        print("  Session preserved - try again or rephrase.")
        return None, 0
    return answer, _time.perf_counter() - started


def browse_answer(prompt: str, answer: str, seconds: float) -> str:
    """Show Alarm and Summary, then a menu for the other sections. Returns the next action."""
    parts = split_sections(answer)
    if not parts:  # not in the usual layout: show it all
        print()
        print(render_answer(answer))
        _print_recap(prompt, answer, seconds)
        return 'new'
    _show(parts, FIRST_SECTIONS)
    extra = [n for n in SECTION_ORDER if n in parts] + \
            [n for n in parts if n not in FIRST_SECTIONS and n not in SECTION_ORDER]
    fixable = 'Recommended fix' in parts
    while True:
        # Show all output comes first: it is the most used choice and needs no scrolling.
        options = ['Show all output'] + extra + ['Assessment recap']
        options += ['Apply the fix (needs approval)'] if fixable else []
        options += ['Ask another question', 'Exit']
        print()
        pick = options[menu.choose('Open:', options)]
        if pick == 'Exit':
            return 'exit'
        if pick == 'Ask another question':
            return 'new'
        if pick == 'Apply the fix (needs approval)':
            return 'fix'
        if pick == 'Assessment recap':
            _print_recap(prompt, answer, seconds)
        elif pick == 'Show all output':
            _show(parts, list(parts))
            _print_recap(prompt, answer, seconds)
        else:
            _show(parts, [pick])


if __name__ == "__main__":
    import terminal_menu as menu

    print()
    print(_c('1', "✈️  Supervisor Agent · TravelHub (Atlas Adventures)"))
    print("   I watch the database behind every seat map, flight search and booking,")
    print("   and bring in the right specialist for each question.")
    print(_c('2', "   Pick a question with the arrow keys and Enter." +
             ("" if VERBOSE else " Start with --verbose to see raw agent output, --plain for typed input.")))
    print()

    next_prompt = None
    while True:
        if next_prompt is None:
            options = QUESTIONS + ['Type my own question', 'Exit']
            pick = menu.choose('Ask:', options)
            if options[pick] == 'Exit':
                print("Goodbye!")
                break
            if options[pick] == 'Type my own question':
                prompt = input(_c('1', "Your prompt: ")).strip()
                if prompt.lower() in ('exit', 'quit'):
                    print("Goodbye!")
                    break
                if not prompt:
                    continue
            else:
                prompt = options[pick]
        else:
            prompt, next_prompt = next_prompt, None

        answer, seconds = run_question(prompt)
        if answer is None:
            continue
        action = browse_answer(prompt, answer, seconds)
        if action == 'exit':
            print("Goodbye!")
            break
        if action == 'fix':
            next_prompt = "Apply the recommended fix."
        print()
