#!/bin/bash
# Pattern 4b: put the lab's searches into a known state, so the lab can be run again.
#
#   ./lab_state.sh break    Start the lab: reset the four lab files in sql/ to the shipped (broken) copies
#                           and deploy them. Your edits to those files are replaced. Saved requests
#                           (dbo.SearchRequests) and enrichment (dbo.StayTags, enriched_description) are cleared.
#   ./lab_state.sh solve    Skip ahead: deploy the repaired versions. Your files in sql/ are not changed.
#   ./lab_state.sh status   Show which parts are broken in what is deployed.
#
# The lab files with bugs between LAB_*_EDIT markers:
#   sql/app_search.sql        usp_App_SearchDestinations   fuzzy, full-text and vector (1.1 to 1.3)
#   sql/graph_search.sql      usp_RetrieveGraph            graph (1.4)
# Deployed in working order, with nothing to fix:
#   sql/hybrid_search.sql     usp_RetrieveHybrid           hybrid (1.5)
#   sql/rrf_contribution.sql  fn_RrfContribution           rank (Phase 2)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FILES="rrf_contribution graph_search hybrid_search app_search"     # deploy order
ORIGINAL_APP="/workshop/labs/atlas_adventures/load_generator/travelai/08_app_destination_search.sql"

# DB_HOST, DB_USER and DB_PASS come from the participant profile. The password is passed
# through SQLCMDPASSWORD, not on the command line.
[ -z "${DB_HOST:-}" ] && source ~/.bashrc >/dev/null 2>&1 || true
: "${DB_HOST:?DB_HOST is not set}" "${DB_USER:?DB_USER is not set}" "${DB_PASS:?DB_PASS is not set}"
run_sql() { SQLCMDPASSWORD="$DB_PASS" /opt/mssql-tools18/bin/sqlcmd -S "$DB_HOST" -U "$DB_USER" -C -b "$@"; }

status() {
  run_sql -d TravelAI -h -1 -W -Q "SET NOCOUNT ON;
    DECLARE @a NVARCHAR(MAX) = OBJECT_DEFINITION(OBJECT_ID('dbo.usp_App_SearchDestinations')),
            @g NVARCHAR(MAX) = OBJECT_DEFINITION(OBJECT_ID('dbo.usp_RetrieveGraph')),
            @h NVARCHAR(MAX) = OBJECT_DEFINITION(OBJECT_ID('dbo.usp_RetrieveHybrid')),
            @r NVARCHAR(MAX) = OBJECT_DEFINITION(OBJECT_ID('dbo.fn_RrfContribution'));
    SELECT CONCAT('fuzzy      ', IIF(@a LIKE '%JARO_WINKLER_SIMILARITY(t.word, w.value) >= 100%', 'BROKEN', 'working'));
    SELECT CONCAT('full-text  ', IIF(@a LIKE '%FREETEXTTABLE(dbo.Destinations, name, @Search)%', 'BROKEN', 'working'));
    SELECT CONCAT('vector     ', IIF(@a LIKE '%@MaxDistance DECIMAL(6,4) = 0.25%', 'BROKEN', 'working'));
    SELECT CONCAT('graph      ', IIF(@g IS NULL, 'not deployed', IIF(@g LIKE '%OPENJSON(@response, ''$.rows'')%', 'BROKEN', 'working')));
    SELECT CONCAT('hybrid     ', IIF(@h IS NULL, 'not deployed', IIF(@h LIKE '%''graph'', rank FROM #graph%', 'working', 'BROKEN')));
    SELECT CONCAT('rank       ', IIF(@r IS NULL, 'not deployed', IIF(@r LIKE '%RETURN 1.0 * @rank / (@k + @rank)%', 'BROKEN', 'working')));"
}

case "${1:-status}" in
  break)
    for f in $FILES; do
      cp "$HERE/sql/.shipped/$f.sql" "$HERE/sql/$f.sql"
      run_sql -i "$HERE/sql/$f.sql" >/dev/null
    done
    run_sql -i "$HERE/setup/reset_lab_data.sql" >/dev/null
    echo "Lab reset: the lab files in sql/ are the shipped copies, and they are deployed."
    echo "Saved requests and enrichment are cleared."
    status ;;
  solve)
    for f in $FILES; do
      if [ "$f" = app_search ]; then run_sql -i "$ORIGINAL_APP" >/dev/null
      else run_sql -i "$HERE/sql/.solved/$f.sql" >/dev/null; fi
    done
    echo "Repaired versions deployed."
    status ;;
  status)
    status ;;
  *)
    echo "Usage: $0 break | solve | status" >&2; exit 2 ;;
esac
