"""Lambda handler for query performance tools exposed via AgentCore Gateway."""

import json
from query_performance_tools import (
    check_query_store_enabled, get_blocking_sessions,
    get_expensive_queries_from_cache, get_index_usage,
    get_query_execution_history, get_query_plan_from_cache,
    get_query_store_plan_summary, get_query_store_regressed_queries,
    get_query_store_top_queries, get_query_store_wait_stats,
    get_slow_queries, suggest_indexes,
    get_recent_code_changes, get_procedure_definition,
    send_email_notification,
)
from remediation_tools import apply_procedure_fix

TOOL_MAP = {
    "check_query_store_enabled": check_query_store_enabled,
    "get_query_store_top_queries": get_query_store_top_queries,
    "get_query_store_regressed_queries": get_query_store_regressed_queries,
    "get_query_store_wait_stats": get_query_store_wait_stats,
    "get_query_execution_history": get_query_execution_history,
    "get_query_store_plan_summary": get_query_store_plan_summary,
    "get_slow_queries": get_slow_queries,
    "get_blocking_sessions": get_blocking_sessions,
    "get_query_plan_from_cache": get_query_plan_from_cache,
    "get_expensive_queries_from_cache": get_expensive_queries_from_cache,
    "suggest_indexes": suggest_indexes,
    "get_index_usage": get_index_usage,
    "get_recent_code_changes": get_recent_code_changes,
    "get_procedure_definition": get_procedure_definition,
    "send_email_notification": send_email_notification,
    "apply_procedure_fix": apply_procedure_fix,
}

import inspect

# Gateway schema argument names that differ from the Python parameter names.
ARG_ALIASES = {
    "get_query_plan_from_cache": {"sql_text_pattern": "query_fragment"},
}


def _call_tool(name, func, args):
    """Call a tool with gateway arguments: apply aliases, drop arguments it does not accept."""
    args = dict(args or {})
    for src, dst in ARG_ALIASES.get(name, {}).items():
        if src in args and dst not in args:
            args[dst] = args.pop(src)
    params = inspect.signature(func).parameters
    if not any(p.kind == p.VAR_KEYWORD for p in params.values()):
        args = {k: v for k, v in args.items() if k in params}
    return func(**args)


def lambda_handler(event, context):
    tool_name = ''
    if hasattr(context, 'client_context') and context.client_context and hasattr(context.client_context, 'custom') and context.client_context.custom:
        tool_name = context.client_context.custom.get('bedrockAgentCoreToolName', '')

    if '___' in tool_name:
        tool_name = tool_name.split('___', 1)[1]

    func = TOOL_MAP.get(tool_name)
    if not func:
        return json.dumps({"error": f"Unknown tool: {tool_name}", "available_tools": list(TOOL_MAP.keys())})

    try:
        result = _call_tool(tool_name, func, event)
        return json.dumps(result, default=str)
    except Exception as e:
        return json.dumps({"error": str(e)})
