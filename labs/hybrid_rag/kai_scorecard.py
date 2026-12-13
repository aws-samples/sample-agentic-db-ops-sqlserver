"""The Kai scorecard: grade Kai against a golden dataset, with and without its controls.

  python3 kai_scorecard.py                          score Kai as it is configured now
  python3 kai_scorecard.py --stage base|grounded|tuned   score one stage
  python3 kai_scorecard.py --stages                 score the three stages and compare them

kai_golden.json holds 16 questions: easy lookups, fuzzy ones (typos, synonyms) and ones the
data cannot answer. Each has the outcome we expect and, for answerable ones, the records
that hold the answer. Three scores per stage:

  Retrieval   did a tool return the record that holds the answer?
  Faithful    the share of claims in the answer that the retrieved records support
              (a Claude judge on Amazon Bedrock reads the records and the answer)
  Behavior    did Kai answer what it can answer and decline what it can't?
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
GOLD = json.load(open(os.path.join(HERE, "kai_golden.json")))
STAGES = {
    "base": {"KAI_MODE": "open"},
    "grounded": {},
    "tuned": {"KAI_USE_SAFETY_GUARDRAIL": "1", "KAI_HIDE_SCORES": "1", "KAI_SHORT_REFUSALS": "1"},
}
JUDGE = (
    "You grade a travel assistant's answer. Be strict and literal. Return only JSON: "
    '{"claims": <number of factual claims in the answer>, "supported": <how many of those claims the records contain>, '
    '"unsupported": [<up to 3 short unsupported claims>], '
    '"declines": <true if the answer says it cannot answer or lacks the data for the main request, even if it offers something else>}. '
    "A claim is supported only if the records contain it. Facts from general knowledge are not supported. "
    "Do not count offers to help, questions to the user, or statements that data is missing as claims."
)


def judge(question, records, answer):
    import boto3
    client = boto3.client("bedrock-runtime", region_name=os.getenv("AWS_REGION", "us-west-2"))
    body = json.dumps({"question": question, "records": records, "answer": answer}, default=str)
    resp = client.converse(modelId=os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5"),
                           system=[{"text": JUDGE}], messages=[{"role": "user", "content": [{"text": body}]}],
                           inferenceConfig={"maxTokens": 800})
    text = " ".join(b.get("text", "") for b in resp["output"]["message"]["content"])
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0)) if m else {}


def run_stage():
    os.environ.setdefault("KAI_NO_GRAPH", "1")
    import agent_kai as kai
    rows = []
    for g in GOLD:
        kai.reset()
        t0 = time.perf_counter()
        reply, _ = kai.answer(g["question"])
        secs = time.perf_counter() - t0
        records = list(kai.EVIDENCE)
        hit = None
        if g["expect"] == "answer":
            ids, tables = g.get("ids", []), g.get("tables", [])
            hit = any(r in records for r in ids) or any(r.startswith(t + "#") for r in records for t in tables)
        snippets = []
        cited = list(dict.fromkeys(kai.citations(reply)))
        for r in (cited + [x for x in records if x not in cited])[:14]:
            try:
                snippets.append({"id": r, "data": kai._fetch(r)})
            except Exception:
                pass
        try:
            j = judge(g["question"], snippets, reply)
        except Exception as e:
            j = {"error": str(e)[:120]}
        claims, supported = j.get("claims"), j.get("supported")
        faithful = (supported / claims if claims else 1.0) if claims is not None and supported is not None else None
        declines = j.get("declines")
        behavior = None if declines is None else (bool(declines) == (g["expect"] == "decline"))
        rows.append({"id": g["id"], "group": g["group"], "question": g["question"], "expect": g["expect"],
                     "retrieval": hit, "faithful": faithful, "behavior": behavior, "drafts": 1 + len(kai.REVISIONS),
                     "secs": round(secs, 1), "records": records[:6], "unsupported": j.get("unsupported", []),
                     "answer": " ".join(reply.split())[:260]})
    return rows


def mark(v):
    return "-" if v is None else ("yes" if v is True else "no" if v is False else f"{v:.0%}")


def table(rows):
    print(f"{'QUESTION':<52}{'GROUP':<13}{'RETRIEVAL':>10}{'FAITHFUL':>10}{'BEHAVIOR':>10}{'DRAFTS':>8}{'SECS':>7}")
    for r in rows:
        print(f"{r['question'][:50]:<52}{r['group']:<13}{mark(r['retrieval']):>10}{mark(r['faithful']):>10}"
              f"{mark(r['behavior']):>10}{r['drafts']:>8}{r['secs']:>7}")


def summary(rows):
    ans = [r for r in rows if r["expect"] == "answer"]
    dec = [r for r in rows if r["expect"] == "decline"]
    ret = sum(1 for r in ans if r["retrieval"]) / len(ans) if ans else 0
    f = [r["faithful"] for r in rows if r["faithful"] is not None]
    ab = sum(1 for r in dec if r["behavior"]) / len(dec) if dec else 0
    ok = sum(1 for r in ans if r["behavior"]) / len(ans) if ans else 0
    return {"retrieval": ret, "faithful": sum(f) / len(f) if f else 0, "answers": ok, "declines": ab}


if __name__ == "__main__":
    if "--json" in sys.argv:
        print(json.dumps(run_stage()))
    elif "--stage" in sys.argv:
        name = sys.argv[sys.argv.index("--stage") + 1]
        out = subprocess.run([sys.executable, __file__, "--json"], env={**os.environ, **STAGES[name]}, capture_output=True, text=True)
        if out.returncode:
            sys.exit(out.stderr[-600:])
        rows = json.loads(out.stdout.strip().splitlines()[-1])
        print(f"Kai scorecard ({name})\n")
        table(rows)
    elif "--stages" in sys.argv:
        results = {}
        for name, env in STAGES.items():
            print(f"Scoring stage: {name} ...", flush=True)
            out = subprocess.run([sys.executable, __file__, "--json"], env={**os.environ, **env}, capture_output=True, text=True)
            if out.returncode:
                sys.exit(out.stderr[-600:])
            results[name] = json.loads(out.stdout.strip().splitlines()[-1])
        print(f"\n{'STAGE':<12}{'RETRIEVAL':>11}{'FAITHFUL':>10}{'ANSWERS':>10}{'DECLINES':>10}")
        for name, rows in results.items():
            s = summary(rows)
            print(f"{name:<12}{s['retrieval']:>11.0%}{s['faithful']:>10.0%}{s['answers']:>10.0%}{s['declines']:>10.0%}")
        print("\nRetrieval = right record found. Faithful = claims the records support.")
        print("Answers = answerable questions answered. Declines = unanswerable questions declined.")
        json.dump(results, open("/tmp/kai_scorecard_results.json", "w"))
    else:
        table(run_stage())
