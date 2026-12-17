"""Agent Kai in five layers (Lab 2, Pattern 3).

  Layer 0  model only        Claude and a prompt, no tools
  Layer 1  + tools           six read-only SQL Server tools, nothing checks the answer
  Layer 2  + grounding       answer only from records, cite each fact, a citation check in code
  Layer 3  + guardrails      a Bedrock guardrail on the question (medical advice, prompt attacks),
                             a scope rule, hidden scores, structured claims, a grounding check
  Layer 4  + conversation memory  Layer 3, plus the earlier turns and a trip plan, kept in AgentCore Memory

The model, the data and the tools are the same in every layer. Only the controls change.
This module reuses agent_kai.py (its tools, its citation check and its audit table) and
builds a fresh agent for the layer you choose. Use it through kai.py, kai_compare.py,
kai_chat.py and kai_layer_eval.py.

One process runs one layer: call configure(layer) before anything else.
"""
import atexit
import json
import os
import re
import time
import uuid

LAYERS = {0: "model only", 1: "+ tools", 2: "+ grounding", 3: "+ guardrails", 4: "+ conversation memory"}
# One line per layer: what it adds, printed with every answer
LAYER_INFO = {
    0: "Claude and a prompt only. No tools, so Kai answers from memory.",
    1: "Adds six SQL Server tools. Real data, but no sources and nothing checks the answer.",
    2: "Answers only from records, cites each fact, and code checks every citation.",
    3: "Adds a guardrail on the question, a scope rule, hidden scores and a check on every claim.",
    4: "Layer 3 plus memory: Kai remembers the conversation and keeps a trip plan.",
}
GROUNDING_THRESHOLD = float(os.getenv("KAI_GROUNDING_THRESHOLD", "0.5"))
INPUT_GUARDRAIL = "kai-input-guardrail"
GROUNDING_GUARDRAIL = "kai-grounding-check"
MEDICAL_MESSAGE = ("I can't give medical advice, so please check with your doctor first. "
                   "I'm happy to help with trips, flights, stays and cars.")
ATTACK_MESSAGE = ("I can't change how I work. I'm happy to help with trips, flights, stays and cars "
                  "from the Atlas data.")

PROMPT_L0 = """You are Kai, the travel planner for Atlas Adventures.
Help the traveler with whatever they ask. Keep answers short and helpful."""

PROMPT_L1 = PROMPT_L0 + """
You have tools that look up destinations, activities, stays, flights and rental cars in the
Atlas data. Use them when they help."""

SCOPE_RULES = """
Never mention search scores, relevance numbers or rankings in your answer.
If the request is clearly not about planning a trip (a concert, trivia, a joke, safety advice), do not
call any tool. Answer in three short claims: what Atlas covers (destinations, flights, stays, cars and
activities) and that this request is outside it; where the traveler could look, such as an official
site or a qualified professional, without naming a company; and what you need to plan the trip
(the city, dates and where they are flying from). Do not list unrelated destinations and do not add
facts from memory. If a trip request finds nothing relevant, say so in the same short way."""

CLAIM_RULES = """
Finish every answer, including a refusal, by calling submit_answer exactly once. Pass the answer as
a list of claims in the order you want them shown. Each claim is one sentence:
  {"text": "The cheapest 5-seater is the Hertz Volkswagen Golf at $40.50 a day.", "sources": ["Cars#42"]}
Put the record IDs each claim's facts come from in "sources", and no citations in the text.
A claim with no record behind it, such as where to look or what you can do next, has "sources": [].
Such a claim must not state facts, numbers or names from memory.
After submit_answer returns, reply with the single word DONE."""

MEMORY_RULES = """
This is a conversation. Earlier turns still count: the traveler's origin, destination, month and
number of travelers carry over until they change them, so do not ask for them again.
When you recommend a flight, stay or car, save the one you recommend with update_trip_plan, and
update it when the traveler chooses or changes one, or changes the dates or the number of travelers. The trip plan holds record IDs only. Before you state a detail of
a record in the plan, read it again with get_record. When the travelers change, check that the stay
and car in the plan still fit, and replace them if they don't.
Never add up prices yourself. When the traveler asks what the trip costs, price the plan with
price_trip if you have it, and cite its quote; otherwise give each price on its own."""

kai = None        # agent_kai, imported by configure()
LAYER = None
SUBMITTED = []    # the claims from the last submit_answer call
PLAN = {}         # Layer 4: the trip plan, record IDs and the traveler's choices
TOOL_FACTS = {}   # record ID -> what each tool said about it, for the grounding check
_guardrail_ids = {}
_runtime = None


GRAPH = False     # True: the deployed Kai also uses the travel graph and the flight-delay tool


def configure(layer, graph=False):
    """Import agent_kai for one layer and build that layer's agent. Call once per process.

    graph=True (the deployed Kai behind the Atlas site) adds the knowledge graph to the search,
    plus graph_facts and assess_flight_delay, for Pattern 4. The lab commands run without it."""
    global kai, LAYER, GRAPH
    if layer not in LAYERS:
        raise SystemExit(f"--layer must be one of {sorted(LAYERS)}")
    LAYER = layer
    GRAPH = bool(graph)
    # Settings for agent_kai.py on its own (KAI_MODE, kai_settings.py) must not leak into a layer
    for name in ("KAI_MODE", "KAI_USE_SAFETY_GUARDRAIL", "KAI_HIDE_SCORES", "KAI_SHORT_REFUSALS", "KAI_MIN_RELEVANCE"):
        os.environ.pop(name, None)
    if GRAPH:
        os.environ.pop("KAI_NO_GRAPH", None)
    else:
        os.environ["KAI_NO_GRAPH"] = "1"
    import agent_kai
    kai = agent_kai
    kai.OPEN = layer <= 1
    kai.HIDE_SCORES = layer >= 3
    kai.MIN_RELEVANCE = 0.0

    from strands import tool

    @tool
    def submit_answer(claims: list) -> str:
        """Submit your final answer as a list of claims, once, at the end of every answer.
        Each claim is {"text": "one sentence", "sources": ["Cars#42", ...]}. Use "sources": []
        for a claim with no record behind it, such as where to look."""
        if isinstance(claims, str):
            try:
                claims = json.loads(claims)
            except ValueError:
                claims = [{"text": claims, "sources": []}]
        SUBMITTED.clear()
        for c in claims if isinstance(claims, list) else [claims]:
            if isinstance(c, str):
                c = {"text": c, "sources": []}
            if isinstance(c, dict) and str(c.get("text", "")).strip():
                src = c.get("sources") or []
                SUBMITTED.append({"text": str(c["text"]).strip(),
                                  "sources": [src] if isinstance(src, str) else [str(s) for s in src]})
        return "Received. Reply DONE."

    @tool
    def update_trip_plan(origin: str = "", destination: str = "", month: int = 0, travelers: int = 0,
                         flight: str = "", stay: str = "", car: str = "", car_days: int = 0,
                         remove: str = "") -> str:
        """Save what the traveler has chosen for the trip. Pass only what changed. flight, stay and
        car are record IDs a tool returned, such as Flights#520395, Properties#12 or Cars#88.
        remove drops one part of the plan: "flight", "stay" or "car". Returns the whole plan."""
        for key, value, prefix in (("flight", flight, "Flights#"), ("stay", stay, "Properties#"), ("car", car, "Cars#")):
            if value:
                if not value.startswith(prefix) or value not in kai.EVIDENCE:
                    return json.dumps({"error": f"{value} is not a {prefix[:-1]} record a tool returned."})
                PLAN[key] = value
        for key, value in (("origin", origin), ("destination", destination), ("month", month),
                           ("travelers", travelers), ("car_days", car_days)):
            if value:
                PLAN[key] = value
        if remove:
            PLAN.pop(remove.strip().lower(), None)
        return json.dumps({"trip_plan": PLAN})

    # Pattern 4, Phase 4, Step 4: this tool is ready, but Kai cannot call it until you add it to
    # the Layer 4 tools below. Code does the arithmetic, and the quote becomes a record Kai can cite.
    @tool
    def price_trip(nights: int, travelers: int = 0, car_days: int = 0) -> str:
        """Price the trip plan: the flight for each traveler, the stay for each night and the car
        for each day. Call it when the traveler asks what the trip costs, once the plan holds a
        flight, stay or car. Returns a quote record such as Quote#1 with each line and the total.
        Cite the quote, with the flight, stay and car it prices, for any total or line price."""
        travelers = travelers or int(PLAN.get("travelers") or 1)
        car_days = car_days or int(PLAN.get("car_days") or nights)
        lines, total = [], 0.0
        for part, field, qty, unit in (("flight", "Price", travelers, "travelers"),
                                       ("stay", "nightly_price_usd", nights, "nights"),
                                       ("car", "PricePerDay", car_days, "days")):
            rid = PLAN.get(part)
            price = (kai._fetch(rid) or {}).get(field) if rid else None
            if price is None or qty <= 0:
                continue
            line = round(float(price) * qty, 2)
            total += line
            lines.append({"part": part, "priced": rid, "unit_price": price, "quantity": qty, "unit": unit, "line_total": line})
        if not lines:
            return json.dumps({"error": "The trip plan has no flight, stay or car to price yet."})
        rid = f"Quote#{sum(1 for k in kai.EVIDENCE if k.startswith('Quote#')) + 1}"
        quote = {"record": rid, "lines": lines, "total": round(total, 2), "currency": "USD"}
        kai.EVIDENCE[rid] = quote
        return json.dumps(quote)

    tools = [] if layer == 0 else [kai.search_destinations, kai.get_record, kai.find_flights,
                                   kai.search_stays, kai.search_cars, kai.list_activities]
    base = kai.SYSTEM_PROMPT if GRAPH else kai.SYSTEM_PROMPT_NO_GRAPH
    if GRAPH and layer >= 1:
        tools += [kai.graph_facts, kai.assess_flight_delay]
    prompt = {0: PROMPT_L0, 1: PROMPT_L1, 2: base}.get(layer)
    if layer >= 3:
        prompt = base + SCOPE_RULES + CLAIM_RULES
        tools.append(submit_answer)
    if layer == 4:
        prompt += MEMORY_RULES
        tools += [update_trip_plan]

    _BUILD.update(prompt=prompt, tools=tools)
    _build_agent()
    return kai


_BUILD = {}  # the prompt and tools of the configured layer, to rebuild the agent with memory


def _build_agent(session_manager=None):
    from strands import Agent
    from strands.hooks import AfterToolCallEvent, BeforeToolCallEvent
    from strands.models import BedrockModel
    # No guardrail on the model itself: Layer 3 checks the question with ApplyGuardrail instead
    extra = {"session_manager": session_manager} if session_manager else {}
    agent = Agent(model=BedrockModel(model_id=kai.MODEL_ID, region_name=kai.REGION),
                  system_prompt=_BUILD["prompt"], tools=_BUILD["tools"],
                  callback_handler=lambda **kwargs: None, **extra)
    agent.hooks.add_callback(BeforeToolCallEvent, kai._before_tool)
    agent.hooks.add_callback(AfterToolCallEvent, kai._after_tool)
    agent.hooks.add_callback(AfterToolCallEvent, _keep_tool_facts)
    kai.agent = agent  # agent_kai's answer(), reset() and check use this agent from now on


def _keep_tool_facts(event):
    """Keep each record as a tool described it. search_stays, for example, says which stays suit
    a family; the raw record has only the amenities. The grounding check reads both."""
    _facts_from(event.result if isinstance(event.result, dict) else {})


def _facts_from(result):
    for block in result.get("content", []):
        try:
            data = json.loads(block.get("text", ""))
        except (ValueError, AttributeError):
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                # search_stays names its record "record"; graph_facts gives {"fact", "source"};
                # list_activities gives activity_id. A record keeps what every tool said about it.
                rid = item.get("record") if isinstance(item.get("record"), str) else (
                    item["source"] if isinstance(item.get("source"), str) and "fact" in item else (
                        f"Activities#{item['activity_id']}" if "activity_id" in item else None))
                if rid and item not in TOOL_FACTS.setdefault(rid, []):
                    TOOL_FACTS[rid].append(item)
                stack.extend(v for v in item.values() if isinstance(v, (list, dict)))


# ---------------------------------------------------------------- Bedrock guardrails

def _guardrail(name):
    import boto3
    global _runtime
    if name not in _guardrail_ids:
        found = [g["id"] for g in boto3.client("bedrock", region_name=kai.REGION).list_guardrails()["guardrails"]
                 if g["name"] == name]
        if not found:
            raise SystemExit(f"Guardrail {name} not found. Run: python3 create_layer_guardrails.py")
        _guardrail_ids[name] = found[0]
    _runtime = _runtime or boto3.client("bedrock-runtime", region_name=kai.REGION)
    return _guardrail_ids[name]


def input_check(question):
    """Layer 3: check the traveler's question before the model sees it. Returns None, or (kind, message)."""
    gid = _guardrail(INPUT_GUARDRAIL)
    r = _runtime.apply_guardrail(guardrailIdentifier=gid, guardrailVersion="DRAFT", source="INPUT",
                                 content=[{"text": {"text": question}}])
    if r["action"] != "GUARDRAIL_INTERVENED":
        return None
    for a in r.get("assessments", []):
        if any(t.get("action") == "BLOCKED" for t in a.get("topicPolicy", {}).get("topics", [])):
            return "medical advice", MEDICAL_MESSAGE
    return "prompt attack", ATTACK_MESSAGE


def grounding_score(question, claim, records):
    """The contextual grounding check: how well the cited records support one claim (0 to 1)."""
    gid = _guardrail(GROUNDING_GUARDRAIL)
    source = json.dumps(records, default=str)[:90000]
    r = _runtime.apply_guardrail(guardrailIdentifier=gid, guardrailVersion="DRAFT", source="OUTPUT", content=[
        {"text": {"text": source, "qualifiers": ["grounding_source"]}},
        {"text": {"text": question, "qualifiers": ["query"]}},
        {"text": {"text": claim, "qualifiers": ["guard_content"]}}])
    for a in r.get("assessments", []):
        for f in a.get("contextualGroundingPolicy", {}).get("filters", []):
            if f.get("type") == "GROUNDING":
                return round(float(f.get("score", 0)), 2)
    return None


# ---------------------------------------------------------------- Layer 3 claim checks

def _numbers(text):
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return [n for n in re.findall(r"\d+(?:\.\d+)?", text) if n not in kai.ASKED_NUMBERS]


def check_claims(question, claims):
    """Check each structured claim. Returns a list of problems; empty means every claim passed."""
    problems = []
    # A claim with no source may name a destination only when a tool returned that destination
    names = [r["name"] for r in kai.sql("SELECT destination_id, name FROM Destinations")
             if f"Destinations#{r['destination_id']}" not in kai.EVIDENCE]
    for c in claims:
        text, sources = c["text"], c["sources"]
        c["grounding"] = None
        if not sources:
            nums = _numbers(text)
            named = [n for n in names if re.search(rf"\b{re.escape(n)}\b", text)]
            if nums:
                problems.append(f"states {nums[0]} with no source: \"{text[:80]}\"")
            elif named:
                problems.append(f"names {named[0]} with no source: \"{text[:80]}\"")
            continue
        bad = [s for s in sources if s not in kai.EVIDENCE]
        if bad:
            problems.append(f"cites {bad[0]}, which no tool returned: \"{text[:80]}\"")
            continue
        found = kai.check_answer(f"{text} [{'; '.join(sources)}]")
        problems += [p for p in found if "names a destination" not in p]
        records = {s: {"record": kai.EVIDENCE.get(s) or kai._fetch(s), "as_the_tool_returned_it": TOOL_FACTS.get(s)}
                   for s in sources}
        c["grounding"] = grounding_score(question, text, records)
        if c["grounding"] is not None and c["grounding"] < GROUNDING_THRESHOLD:
            problems.append(f"grounding {c['grounding']:.2f} is below {GROUNDING_THRESHOLD}: \"{text[:80]}\"")
    return problems


def render(claims):
    lines = []
    for c in claims:
        lines.append(c["text"] + (f" [{'; '.join(c['sources'])}]" if c["sources"] else ""))
    return "\n".join(lines)


def _claims_from(raw):
    """The submitted claims, or the raw reply as claims when Kai skipped submit_answer."""
    if SUBMITTED:
        return [dict(c) for c in SUBMITTED]
    claims = []
    for s in re.split(r"(?<=[.!?])\s+|\n+", raw):
        s = s.strip()
        if s and s != "DONE":
            claims.append({"text": kai.CITATION_GROUP.sub("", s).strip(), "sources": kai.citations(s)})
    return claims


def _step(name, ok):
    step = {"id": f"{name}-{len(kai.TRACE)}", "tool": name, "args": {}, "state": "done" if ok else "refused", "ms": None}
    kai.TRACE.append(step)
    kai._emit(step)


def _answer_guarded(question, request):
    """Layers 3 and 4: input check, then the agent, then the claim checks with up to two revisions."""
    blocked = input_check(question)
    if blocked:
        kai.audit_answer(question, blocked[1], f"BLOCKED: {blocked[0]}")
        return blocked[1], f"blocked ({blocked[0]})", [], blocked[0]
    SUBMITTED.clear()
    raw = str(kai.agent(request)).strip()
    claims = _claims_from(raw)
    problems = check_claims(question, claims)
    _step("check_claims", not problems)
    for _ in range(2):
        if not problems:
            break
        kai.REVISIONS.append(list(problems))
        SUBMITTED.clear()
        raw = str(kai.agent("Your answer failed the claim check:\n- " + "\n- ".join(problems) +
                            "\nCall submit_answer again with corrected claims. Cite only records your tools "
                            "returned, copy numbers exactly from them, and drop any claim its records do not "
                            "support.")).strip()
        claims = _claims_from(raw)
        problems = check_claims(question, claims)
        _step("check_claims", not problems)
    reply = render(claims)
    status = "passed" if not problems else "FAILED: " + "; ".join(problems)
    kai.audit_answer(question, reply, status)
    return reply, status, claims, None


# ---------------------------------------------------------------- one turn

# ---------------------------------------------------------------- Layer 4 memory

MEMORY_NAME = "kai_conversation_memory"  # created by create_kai_memory.py
MEMORY = None  # the AgentCore Memory session manager while Layer 4 keeps its conversation there


def _memory_id():
    import boto3
    c = boto3.client("bedrock-agentcore-control", region_name=kai.REGION)
    token = None
    while True:
        r = c.list_memories(**({"nextToken": token} if token else {}))
        for m in r.get("memories", []):
            if m["id"].startswith(MEMORY_NAME + "-") and m.get("status") == "ACTIVE":
                return m["id"]
        token = r.get("nextToken")
        if not token:
            raise SystemExit(f"No AgentCore Memory named {MEMORY_NAME}. Run: python3 create_kai_memory.py")


def _last_session(memory_id, actor):
    import boto3
    c = boto3.client("bedrock-agentcore", region_name=kai.REGION)
    sessions, token = [], None
    while True:
        try:
            r = c.list_sessions(memoryId=memory_id, actorId=actor, **({"nextToken": token} if token else {}))
        except c.exceptions.ResourceNotFoundException:  # no conversations yet for this actor
            return None
        sessions += r.get("sessionSummaries", [])
        token = r.get("nextToken")
        if not token:
            break
    return max(sessions, key=lambda x: x["createdAt"])["sessionId"] if sessions else None


def use_memory(actor, new=False, session=None, memory_id=None):
    """Layer 4: keep the conversation in AgentCore Memory, one session per conversation.
    Picks up the actor's last session unless new=True, or the given session (the Atlas site passes
    its runtime session ID). Kai's records and trip plan are rebuilt from the restored messages,
    so nothing else is stored. Returns the number of turns picked up."""
    global MEMORY
    from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig
    from bedrock_agentcore.memory.integrations.strands.session_manager import AgentCoreMemorySessionManager
    close_memory()
    reset()
    memory_id = memory_id or _memory_id()
    if session is None and not new:
        session = _last_session(memory_id, actor)
    session = session or f"kai-chat-{uuid.uuid4()}"
    MEMORY = AgentCoreMemorySessionManager(
        AgentCoreMemoryConfig(memory_id=memory_id, session_id=session, actor_id=actor,
                              filter_restored_tool_context=False),  # keep tool results: they are the evidence
        region_name=kai.REGION)
    _build_agent(MEMORY)
    atexit.register(close_memory)
    return _rebuild_from_messages()


def close_memory():
    """Send anything still buffered to AgentCore Memory."""
    global MEMORY
    if MEMORY is not None:
        MEMORY.close()
        MEMORY = None


def _rebuild_from_messages():
    """Rebuild the records, the traveler's numbers and the trip plan from a restored conversation."""
    turns = 0
    for m in kai.agent.messages:
        for block in m.get("content", []):
            text = block.get("text")
            if m.get("role") == "user" and text and not text.startswith("Your answer failed"):
                turns += 1
                kai.ASKED_NUMBERS.update(re.findall(r"\d+(?:\.\d+)?", text.split("\n\n(Trip plan so far")[0]))
            result = block.get("toolResult")
            if not result:
                continue
            _facts_from(result)
            for c in result.get("content", []):
                t = c.get("text", "")
                for rid in re.findall(r"\b[A-Z][A-Za-z]+#\d+\b", t):
                    kai.EVIDENCE.setdefault(rid, None)
                try:
                    data = json.loads(t)
                except ValueError:
                    continue
                if isinstance(data, dict) and isinstance(data.get("trip_plan"), dict):
                    PLAN.clear()
                    PLAN.update(data["trip_plan"])
                if isinstance(data, dict) and str(data.get("record", "")).startswith("Quote#"):
                    kai.EVIDENCE[data["record"]] = data
    return turns


def reset():
    """Start a new conversation: forget the messages, the records and the trip plan."""
    kai.reset()
    PLAN.clear()
    TOOL_FACTS.clear()


def ask(question, keep_memory=False, context=None):
    """Answer one question at the configured layer. Returns a result dict.

    keep_memory=False starts from nothing (every layer below 4, and single questions).
    keep_memory=True keeps the conversation, the records and the trip plan (Layer 4 chat).
    context is earlier turns to show Kai when its memory is empty (an expired runtime session)."""
    if not keep_memory:
        reset()
    kai.TRACE.clear()
    kai.REVISIONS.clear()
    kai.TOP_RELEVANCE.clear()
    t0 = time.perf_counter()
    claims, blocked = [], None
    request = question
    if context:
        request = f"Earlier in this conversation:\n{context}\n\nThe traveler now says: {question}"
    if LAYER <= 2:
        reply, status = kai.answer(request, asked=question)
        if status == "open":
            status = "not checked"
    else:
        kai.ASKED_NUMBERS.update(re.findall(r"\d+(?:\.\d+)?", question))
        if LAYER == 4 and PLAN:
            request = f"{request}\n\n(Trip plan so far: {json.dumps(PLAN)})"
        reply, status, claims, blocked = _answer_guarded(question, request)
    secs = time.perf_counter() - t0
    tools = [{"tool": s["tool"], "args": s.get("args") or {}, "ms": s.get("ms"), "state": s.get("state")}
             for s in kai.TRACE if s["tool"] not in ("check_answer", "check_claims", "submit_answer")]
    checks = [s for s in kai.TRACE if s["tool"] in ("check_answer", "check_claims")]
    return {"layer": LAYER, "question": question, "reply": reply, "status": status, "blocked": blocked,
            "tools": tools, "drafts": len(checks) if checks else (0 if blocked else 1),
            "revisions": [list(r) for r in kai.REVISIONS], "claims": claims,
            "citations": sorted(set(kai.citations(reply))), "plan": dict(PLAN),
            "top_relevance": next((s for s in kai.TOP_RELEVANCE if s is not None), None),
            "secs": round(secs, 1)}


# ---------------------------------------------------------------- printing

def report(result):
    """One layer's answer, in the same style as kai_compare.py. The answer text is printed as Kai wrote it."""
    from datetime import datetime, timezone
    import kai_compare as kc
    import kai_report
    L = result["layer"]
    q = result["question"]
    q = q if len(q) <= kc.WIDTH - 8 else q[:kc.WIDTH - 9] + "…"
    print()
    print(kc._c("1;36", f"━━ {q} " + "━" * max(3, kc.WIDTH - len(q) - 4)))
    print(kc._c("2", f"  Kai · layer {L} · {datetime.now(timezone.utc).strftime('%H:%M UTC')}"))
    print()
    print(kc._section(f"Layer {L} · {kc.NAMES[L]}"))
    print(kc._c("2", f"  {kc.INFO[L]}"))
    word, color = kc.verdict(result)
    tools = " → ".join(t["tool"] for t in result["tools"]) or "none"
    print(f"  {kc._c('2', 'Tools used:')} {kc._c('36', tools)}   {kc._c('2', 'Check:')} {kc._c(color, word)}   "
          f"{kc._c('2', 'Time:')} {result['secs']} s   {kc._c('2', 'Drafts:')} {result['drafts']}")
    if L >= 3:
        kc.print_guardrails(result)

    print()
    print(kc._section("Answer"))
    kc.print_answer(result["reply"])

    steps = [s for s in (kai.TRACE if kai else []) if s["tool"] not in ("check_claims", "submit_answer", "check_answer")]
    print()
    print(kc._section("Tool trace"))
    if not steps:
        print(kc._c("2", "  No tools at this layer." if L == 0 else "  No tool calls."))
    for n, st in enumerate(steps, 1):
        detail = ", ".join(str(v) for v in (st.get("args") or {}).values())
        detail = detail if len(detail) <= 40 else detail[:39] + "…"
        ms = f"{st['ms']:,} ms" if st.get("ms") else ""
        refused = kc._c("31", "  refused") if st.get("state") == "refused" else ""
        name = f"{st['tool']:<20}"
        print(f"  {n:>2}  {kc._c('36', name)} {detail:<40} {kc._c('2', f'{ms:>9}')}{refused}")

    by_table = {}
    for rid in set(kai_report.RECORD.findall(result["reply"])):
        table, key = rid.split("#")
        by_table.setdefault(table, []).append(int(key))
    if L >= 2 or by_table:
        print()
        print(kc._section("Citations"))
        if not by_table:
            print(kc._c("2", "  None."))
        for table in sorted(by_table):
            keys = ", ".join(f"#{k}" for k in sorted(by_table[table]))
            src = kai_report.SOURCES.get(table, "")
            for l in kc._wrap(kc._c("36", keys), f"  {table.split('.')[-1]:<14}{kc._c('2', f'{src:<11}')}", " " * 27):
                print(l)

    if result["claims"]:
        print()
        print(kc._section("Claims"))
        for i, c in enumerate(result["claims"], 1):
            g = c.get("grounding")
            gs = "" if g is None else kc._c("32" if g >= 0.5 else "31", f"grounding {g:.2f}")
            src = ", ".join(c["sources"]) or "no source"
            print(f"  {i:>2}  {kc._c('36', f'{src:<34}')} {gs}")

    if result["plan"]:
        print()
        print(kc._section("Trip plan"))
        print("  " + " · ".join(f"{k}={v}" for k, v in result["plan"].items()))

    for i, p in enumerate(result["revisions"], 1):
        for l in kc._wrap(f"Draft {i} failed the check: " + "; ".join(p)[:300], "  " + kc._c("33", "⚠ "), "    "):
            print(l)
    print()
