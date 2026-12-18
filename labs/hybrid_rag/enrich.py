"""Run the enrichment in SQL Server and show the cited tags, one stay at a time.

    python3 enrich.py          EXEC dbo.usp_EnrichStays: three stays, live model calls from SQL Server
    python3 enrich.py --all    EXEC dbo.usp_EnrichStaysFast: every stay, from a saved run, no model calls
    python3 enrich.py --show   the searchable text built by sql/enrich_rebuild_index.sql, for two stays

Create the procedures first: sql -i sql/enrich_stays.sql
"""
import argparse
import time

import kai_compare as kc
from common import sql


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="load the saved tags for every stay (no model calls)")
    ap.add_argument("--show", action="store_true", help="show the enriched_description of two stays")
    a = ap.parse_args()

    if a.show:
        print(kc._section("Searchable text: enriched_description"))
        rows = sql("""SELECT property_id, name, CAST(enriched_description AS NVARCHAR(MAX)) AS text
                      FROM dbo.Properties WHERE property_id IN (5, 11) ORDER BY property_id""")
        for r in rows:
            print()
            print("  " + kc._c("1", r["name"]) + " " + kc._c("36", f"[Properties#{r['property_id']}]"))
            for line in kc._wrap(r["text"] or "(empty: run sql -i sql/enrich_rebuild_index.sql)", "    ", "    "):
                print(line)
        print()
        print(kc._c("2", "  Description, guest reviews and cited tags in one column, now in the full-text index."))
        return

    if a.all:
        print(kc._section("Enrich every stay"))
        print(kc._c("2", "  EXEC dbo.usp_EnrichStaysFast: the same tags, from a saved run"))
        r = sql("EXEC dbo.usp_EnrichStaysFast")[0]
        print("  " + kc._c("1;32", f"{r['stays']} stays now have {r['tags']} cited tags in dbo.StayTags"))
        return

    print(kc._section("Enrich three stays"))
    print(kc._c("2", "  EXEC dbo.usp_EnrichStays: SQL Server sends each stay's text to Claude on Amazon Bedrock..."))
    t0 = time.time()
    rows = sql("EXEC dbo.usp_EnrichStays")
    secs = int(time.time() - t0)
    print()
    stays = {}
    for r in rows:
        stays.setdefault((r["stay"], r["record"]), []).append(r)
    for (stay, record), tags in stays.items():
        print("  " + kc._c("1", stay) + " " + kc._c("36", f"[{record}]"))
        for r in tags:
            source, _, phrase = r["from"].partition(": ")
            tag, src = f"{r['tag']:<20}", f"{source + ':':<13}"
            print(f"    {kc._c('36', tag)} {kc._c('2', src)} {phrase}")
        print()
    print(kc._section("Result"))
    print("  " + kc._c("1;32", f"{len(stays)} stays, {len(rows)} cited tags, in {secs} s"))
    print(kc._c("2", "  Every tag keeps the phrase it came from. A tag whose phrase isn't in the stay's text is dropped."))


if __name__ == "__main__":
    main()
