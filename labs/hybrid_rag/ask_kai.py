"""Kai's answer for a saved request: five ranked packages, each checked against the traveler's needs.

1. Read the finalists of usp_RetrieveHybrid in the reranked order (run_search.py), and what was ruled out.
2. Gather the evidence for each finalist: its best stay, the destination, the direct flight and
   the place near the stay. Every piece has a record id, such as Properties#31 or Flights#536401.
3. Kai (Claude on Amazon Bedrock) fills one row per need: yes, no or ?, the words or value that
   show it, and the record id.
4. The claim check verifies every row in code: the record id must be in the evidence, a quoted
   phrase must appear in that record, and a yes or no on price, bedrooms, dogs, family or flight
   must match the column. A row that fails is reported; the answer is not trusted until it passes.
   If the traveler named places ("Barcelna, Lisbon or a Greek island"), one more row, filled in code,
   says whether the package is one of them.
5. The packages are ordered by fit: the most needs met first, then the reranker's order.

Usage:  python3 ask_kai.py [--request 1]
"""
import argparse
import difflib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boto3  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

from common import REGION, kai_sql as sql  # noqa: E402  (Kai reads as dbops_kai_agent)
import run_search  # noqa: E402
import kai_compare as kc  # noqa: E402
from prepare_request import BOB  # noqa: E402  (Bob's request, the lab's worked example)

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5")
# Bob's needs: the lab's worked example, and the fallback for a request with nothing to make rows from
NEEDS = ["Direct from London", "Under $250", "2+ bedrooms", "Dogs allowed", "Family stay",
         "Oceanfront balcony", "Shallow water", "Near the beach", "Dog-friendly cafe"]
BOB_KINDS = {"Direct from London": ("flight", None), "Under $250": ("price", 250), "2+ bedrooms": ("bedrooms", 2),
             "Dogs allowed": ("dogs", None)}
BOB_HEADING = "{n} packages for July, ranked for your family and your dog."
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
# A must-have or want that one of the facet rows already covers is not asked twice
COVERED = {"flight": ("direct", "flight", "fly "), "price": ("$", "price", "budget", "a night"),
           "bedrooms": ("bedroom",), "dogs": ("dog", "pet"), "family": ("family", "toddler", "kid", "child")}
# "a Greek island": every Greek destination whose description says island
ISLAND_OF = {"greek": "GR", "spanish": "ES", "italian": "IT", "portuguese": "PT", "croatian": "HR", "french": "FR",
             "thai": "TH", "indonesian": "ID", "japanese": "JP"}
COMMON_WORDS = {"nice", "split", "male", "bath", "reading"}   # place names that are also everyday words
_bedrock = boto3.client("bedrock-runtime", region_name=REGION)


def named_places(req, dests):
    """The destinations the traveler named, as data names: typos allowed (Barcelna is Barcelona), and
    "a Greek island" names the Greek islands. The agreed contract's "where" if there is one, else the
    request. The city they fly from does not count. dests: rows of dbo.Destinations."""
    c = req.get("contract") if isinstance(req.get("contract"), dict) else {}
    text = str(c.get("where") or "").strip() or str(req.get("original") or "")
    queries = req.get("queries") if isinstance(req.get("queries"), dict) else {}
    g = queries.get("graph") if isinstance(queries.get("graph"), dict) else {}
    home = str(g.get("flight_from") or "").strip().lower()
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    found = []
    for d in dests:
        name = str(d["name"])
        low, n = name.lower(), len(name.split())
        if low == home:
            continue
        for i in range(len(words) - n + 1):
            cand = " ".join(words[i:i + n])
            if low in COMMON_WORDS:
                hit = cand == name                                   # "Nice" the city, not "a nice place"
            else:
                hit = cand.lower() == low or (len(low) >= 6 and difflib.SequenceMatcher(None, cand.lower(), low).ratio() >= 0.88)
            if hit:
                found.append((i, name))
                break
    for adj, cc in ISLAND_OF.items():
        m = re.search(rf"\b{adj} islands?\b", text, re.I)
        if m:
            pos = len(re.findall(r"[A-Za-z][A-Za-z'-]*", text[:m.start()]))
            found += [(pos, str(d["name"])) for d in dests
                      if d["country_code"] == cc and "island" in str(d.get("description") or "").lower()]
    names = []
    for _, name in sorted(found, key=lambda x: x[0]):
        if name not in names:
            names.append(name)
    return names


def where_need(names):
    """The need row for the named places, checked in code: (need, "where", the names as usp_RetrieveHybrid gives them)."""
    label = f"In {names[0]}" if len(names) == 1 else f"In {names[0]} or {names[1]}" if len(names) == 2 else "A place you named"
    return label, "where", {n[:14].lower() for n in names}    # destination is NVARCHAR(14) in usp_RetrieveHybrid


def where_row(need, ev):
    label, _, named = need
    rec = next(k for k in ev if k.startswith("Destinations#"))
    dest = ev[rec]["name"]
    ok = dest[:14].lower() in named
    return {"need": label, "status": "yes" if ok else "no", "shows": dest if ok else f"{dest}: not one you named", "cite": rec}


def needs_for(req):
    """The needs for one saved request: [(need, kind, value)]. kind is what the claim check verifies in code
    (flight, price, bedrooms, dogs) or None for a need the record text has to show.
    The facets give one row each; then one row per must-have and want in the agreed contract."""
    if req.get("original") == BOB:
        return [(n, *BOB_KINDS.get(n, (None, None))) for n in NEEDS]
    queries = req.get("queries") if isinstance(req.get("queries"), dict) else {}
    g = queries.get("graph") if isinstance(queries.get("graph"), dict) else {}
    f = req.get("facets") if isinstance(req.get("facets"), dict) else {}
    out = []
    if g.get("direct") is True and str(g.get("flight_from") or "").strip():
        out.append((f"Direct from {str(g['flight_from']).strip()[:30]}", "flight", None))
    price = f.get("max_price")
    if isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0:
        out.append((f"Under ${price:g}", "price", price))
    beds = f.get("min_bedrooms")
    if isinstance(beds, int) and not isinstance(beds, bool) and beds > 0:
        out.append((f"{beds}+ bedrooms", "bedrooms", beds))
    if f.get("pet_friendly") is True:
        out.append(("Dogs allowed", "dogs", None))
    if f.get("family_allowed") is True:
        out.append(("Family stay", "family", None))
    kinds = {k for _, k, _ in out}
    c = req.get("contract") if isinstance(req.get("contract"), dict) else {}
    seen = {n.lower() for n, _, _ in out}
    for part in re.split(r"[;,\n]|\band\b", f"{c.get('must') or ''}, {c.get('want') or ''}"):
        need = part.strip(" .").strip()
        low = need.lower()
        if len(need) < 3 or len(need) > 40 or low in seen or low in ("none", "n/a", "nothing", "any", "not set"):
            continue
        if any(w in low for k in kinds for w in COVERED.get(k, ())):
            continue
        # Not a need: "dog policy doesn't matter", or the region, which search already filters on.
        if re.search(r"\b(doesn'?t|does not|don'?t|do not|no need|not needed|not required|not important|optional|acceptable)\b", low):
            continue
        region = str(f.get("region") or "").strip().lower()
        if region and low in (region, f"in {region}", f"{region} only"):
            continue
        seen.add(low)
        out.append((need[0].upper() + need[1:], None, None))
    out = out[:10]
    return out if out else [(n, *BOB_KINDS.get(n, (None, None))) for n in NEEDS]


def heading(req, n):
    """The line above the packages, from the saved request."""
    if req.get("original") == BOB:
        return BOB_HEADING.format(n=n)
    queries = req.get("queries") if isinstance(req.get("queries"), dict) else {}
    g = queries.get("graph") if isinstance(queries.get("graph"), dict) else {}
    f = req.get("facets") if isinstance(req.get("facets"), dict) else {}
    month = g.get("month")
    # the fallback request has no flight_from and month 1: no month then
    when = f" for {MONTHS[month - 1]}" if str(g.get("flight_from") or "").strip() and isinstance(month, int) \
        and not isinstance(month, bool) and 1 <= month <= 12 else ""
    who = [w for w, on in (("your family", f.get("family_allowed") is True), ("your dog", f.get("pet_friendly") is True)) if on]
    return f"{n} package{'' if n == 1 else 's'}{when}, ranked for {' and '.join(who) if who else 'your trip'}."


def stay_tags(pid):
    """Tags from the enrichment in the Improve phase. Before it runs, dbo.StayTags doesn't exist: no tags yet."""
    if sql("SELECT OBJECT_ID('dbo.StayTags') AS o")[0]["o"] is None:
        return []
    return sql("SELECT tag, phrase FROM dbo.StayTags WHERE property_id = %s", (pid,))


def evidence(request_id, f):
    """The records behind one finalist, keyed by record id."""
    pid = int(f["why"].split("#")[1].split(" ")[0])
    p = sql("""SELECT p.property_id, p.name, p.nightly_price_usd, p.bedrooms, p.pet_friendly,
                      CAST(p.description AS NVARCHAR(MAX)) AS description, CAST(p.amenities AS NVARCHAR(MAX)) AS amenities,
                      d.destination_id, CAST(d.description AS NVARCHAR(MAX)) AS dest
               FROM dbo.Properties p JOIN dbo.Destinations d ON d.destination_id = p.destination_id
               WHERE p.property_id = %s""", (pid,))[0]
    ev = {f"Properties#{pid}": {"name": p["name"], "price_usd": float(p["nightly_price_usd"]), "bedrooms": p["bedrooms"],
                                "dogs_allowed": bool(p["pet_friendly"]), "description": p["description"],
                                "amenities": json.loads(p["amenities"] or "{}"),
                                "cited_tags": stay_tags(pid)},
          f"Destinations#{p['destination_id']}": {"name": f["destination"], "description": p["dest"]}}
    g = run_search.graph_facts(request_id).get(f["destination"], "")
    for rec in re.findall(r"\[(Flights#\d+)\]", g):
        fl = sql("SELECT FlightNumber, Airline, OriginCity, DestCity, DepartDate, Price FROM dbo.Flights WHERE FlightID = %s",
                 (int(rec.split("#")[1]),), database="TravelHub")[0]
        ev[rec] = {"flight": f"{fl['Airline']} {fl['FlightNumber']}", "from": fl["OriginCity"], "to": fl["DestCity"],
                   "date": str(fl["DepartDate"]), "direct": True, "route": g.split(" [")[0]}
    for rec in re.findall(r"\[(Places#\d+)\]", g):
        pl = sql("SELECT name, place_type, dog_friendly, meters FROM dbo.Places WHERE place_id = %s", (int(rec.split("#")[1]),))[0]
        ev[rec] = {"name": pl["name"], "type": pl["place_type"], "dogs_welcome": bool(pl["dog_friendly"]), "walk_m": pl["meters"]}
    return pid, ev


SYSTEM = """You are Kai, the Atlas travel assistant. For one travel package, fill one row per need, using only the evidence.
Return JSON only: {"rows": [{"need": str, "status": "yes" | "no" | "?", "shows": str, "cite": "Record#id"}], "summary": str}
- One row for each need, in the order given.
- "shows": a short phrase copied word for word from a description, a value from a field (such as "$230" or "2"),
  or the name of an amenity or tag (such as "family_rooms").
- "?" means the evidence does not say. Never guess. Bedrooms null is "?". For every "?", shows is "none found".
- "Family stay" is yes only when the stay's amenities have family_rooms or family_suites, or its cited_tags have family_rooms
  (then shows is that tag's phrase); otherwise "?" with shows "none found".
- "Dog-friendly cafe" is yes only with a place whose dogs_welcome is true.
- "summary": one sentence of at most 20 words: what this package gives the traveler and what it gives up."""


def ask(request, need_list, ev):
    r = _bedrock.converse(modelId=MODEL_ID, system=[{"text": SYSTEM}], inferenceConfig={"maxTokens": 2000},
                          messages=[{"role": "user", "content": [{"text": json.dumps(
                              {"request": request, "needs": need_list, "evidence": ev}, default=str)}]}])
    text = "".join(b.get("text", "") for b in r["output"]["message"]["content"])
    return json.loads(re.search(r"\{.*\}", text, re.S).group(0))


def claim_check(rows, ev, pid, needs=None):
    """Every row: a known record, a quote that is really there, and structured facts that match the columns.
    needs: from needs_for(); Bob's needs if not given."""
    problems, stay = [], ev[f"Properties#{pid}"]
    truth = {}
    for need, kind, value in needs or [(n, *BOB_KINDS.get(n, (None, None))) for n in NEEDS]:
        if kind == "price":
            truth[need] = "yes" if stay["price_usd"] < value else "no"
        elif kind == "bedrooms":
            truth[need] = "?" if stay["bedrooms"] is None else ("yes" if stay["bedrooms"] >= value else "no")
        elif kind == "dogs":
            truth[need] = "yes" if stay["dogs_allowed"] else "no"
        elif kind == "flight":
            truth[need] = "yes" if any(k.startswith("Flights#") for k in ev) else "no"
        elif kind == "where":
            dest = next((v["name"] for k, v in ev.items() if k.startswith("Destinations#")), "")
            truth[need] = "yes" if dest[:14].lower() in value else "no"
    for r in rows:
        if r["status"] == "?" and r["cite"] not in ev:
            continue                                   # nothing claimed
        if r["cite"] not in ev:
            problems.append(f"{r['need']}: {r['cite']} is not in the evidence")
            continue
        if r["need"] in truth and r["status"] != truth[r["need"]]:
            problems.append(f"{r['need']}: says {r['status']}, the record says {truth[r['need']]}")
        shows = r["shows"].strip('"')
        if r["status"] == "yes" and r["need"] not in truth and shows and shows != "none found":
            if shows.lower() not in json.dumps(ev[r["cite"]], default=str).lower():
                problems.append(f"{r['need']}: \"{shows}\" is not in {r['cite']}")
    return problems


def latest_request():
    r = sql("SELECT MAX(request_id) AS id FROM dbo.SearchRequests")
    return r[0]["id"] if r else None


def build(request_id):
    """Kai's ranked packages for one saved request, each with one row per need and the claim check."""
    req = json.loads(sql("SELECT CAST(request AS NVARCHAR(MAX)) AS r FROM dbo.SearchRequests WHERE request_id = %s",
                         (request_id,))[0]["r"])
    rows = sql("EXEC dbo.usp_RetrieveHybrid @RequestId = %s", (request_id,))
    fin = [r for r in rows if r["verdict"] == "keep"]
    order = run_search.rerank(req["original"], [run_search.card(request_id, f) for f in fin])
    needs = needs_for(req)
    need_list = [n for n, _, _ in needs]
    # The places the traveler named: one more row, filled and checked in code, not by Claude
    names = named_places(req, sql("SELECT destination_id, name, country_code, CAST(description AS NVARCHAR(MAX)) AS description "
                                  "FROM dbo.Destinations"))
    where = where_need(names) if names else None

    def one(item):
        rank, (idx, _) = item
        f = fin[idx]
        pid, ev = evidence(request_id, f)
        ans = ask(req["original"], need_list, ev)
        if where:
            ans["rows"] = [r for r in ans["rows"] if r.get("need") != where[0]] + [where_row(where, ev)]
        return rank, f, ev, pid, ans, claim_check(ans["rows"], ev, pid, needs + ([where] if where else []))

    with ThreadPoolExecutor(max_workers=4) as pool:      # one Claude call per package, in parallel
        done = list(pool.map(one, enumerate(order, 1)))
    packages, cites, problems = [], 0, []
    for rank, f, ev, pid, ans, p in done:
        stay = ev[f"Properties#{pid}"]
        problems += [f"{f['destination']}: {x}" for x in p]
        cites += sum(1 for r in ans["rows"] if r["cite"] in ev)
        packages.append({
            "rank": rank, "destination": f["destination"], "stay": stay["name"], "stay_record": f"Properties#{pid}",
            "flight": next((v["flight"] for k, v in ev.items() if k.startswith("Flights#")), "no direct flight"),
            "flight_record": next((k for k in ev if k.startswith("Flights#")), None),
            "price_usd": stay["price_usd"], "summary": ans["summary"], "rows": ans["rows"],
            "fits": sum(r["status"] == "yes" for r in ans["rows"]), "unknown": sum(r["status"] == "?" for r in ans["rows"]),
            "needs": len(need_list) + (1 if where else 0)})
    # Best fit first: the most needs met, then the reranker's order. Ranks are renumbered to match.
    packages.sort(key=lambda k: (-k["fits"], k["rank"]))
    for i, k in enumerate(packages, 1):
        k["rank"] = i
    return {"request_id": request_id, "request": req["original"], "packages": packages,
            "heading": heading(req, len(packages)), "needs": need_list + ([where[0]] if where else []),
            "ruled_out": [{"destination": r["destination"], "why": r["why"]} for r in rows if r["verdict"] == "drop"],
            "check": {"passed": not problems, "citations": cites, "problems": problems}}


MARK = {"yes": ("32", "✓"), "no": ("31", "✗"), "?": ("33", "?")}


def print_rows(k):
    print(kc._section(f"Why {k['destination']} · {k['stay']}"))
    for r in k["rows"]:
        code, sym = MARK.get(r["status"], ("2", r["status"]))
        print(f"  {kc._c(code, sym)} {r['need'][:20]:<20} {r['shows'][:46]:<46} {kc._c('36', '[' + r['cite'] + ']')}")
    print()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", type=int, default=1)
    ap.add_argument("--why", default="1", help="show the row per need for this package: its number or destination (default 1)")
    ap.add_argument("--all", action="store_true", help="show the rows for every package")
    a = ap.parse_args()
    print(kc._c("2", f"Asking Kai about request {a.request}: about half a minute..."))
    out = build(a.request)
    print()
    print(kc._section("Kai's packages"))
    print(kc._c("1", f"  Kai: {out['heading']}"))
    print()
    for k in out["packages"]:
        fit = f"fits {k['fits']} of {k['needs']}" + (f", {k['unknown']} unknown" if k["unknown"] else "")
        color = "32" if k["fits"] == k["needs"] else "33"
        print(f"  {kc._c('1', str(k['rank']) + '. ' + k['destination'])} · {k['stay']} · {k['flight']} · "
              f"${k['price_usd']:.0f}/night  {kc._c(color, fit)}")
        for line in kc._wrap(k["summary"], "     ", "     "):
            print(kc._c("2", line))
    print()
    for k in out["packages"]:
        if a.all or a.why.lower() in (str(k["rank"]), k["destination"].lower()):
            print_rows(k)
    print(kc._section("Ruled out"))
    for line in kc._wrap("; ".join(f"{r['destination']} ({r['why']})" for r in out["ruled_out"]), "  ", "  "):
        print(kc._c("2", line))
    print()
    print(kc._section("Claim check"))
    c = out["check"]
    if c["problems"]:
        print("  " + kc._c("1;31", f"FAILED: {len(c['problems'])} of {c['citations']} citations"))
        for x in c["problems"]:
            print(f"  - {x}")
    else:
        print("  " + kc._c("1;32", f"PASSED: all {c['citations']} citations match their records"))
    if not a.all:
        print(kc._c("2", "  Rows for another package: --why 2 or --why Barcelona. For all of them: --all."))


if __name__ == "__main__":
    main()
