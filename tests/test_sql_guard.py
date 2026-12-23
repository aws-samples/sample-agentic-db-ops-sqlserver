"""Tests for sql_guard, the checks on the SQL the Action Agent and the Gateway Lambda may run.

Run from the repository root, no database needed:
    python3 -m unittest discover -s tests -v
"""
import filecmp
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT_COPY = os.path.join(ROOT, "labs", "pattern2", "sql_guard.py")
LAMBDA_COPY = os.path.join(ROOT, "deployment", "devops-agent", "lambda", "query", "sql_guard.py")
LAB1_COPY = os.path.join(ROOT, "labs", "pattern1", "sql_guard.py")
sys.path.insert(0, os.path.dirname(AGENT_COPY))
import sql_guard  # noqa: E402

SEAT_MAP_FIX = """CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap
    @FlightNumber VARCHAR(8), @DepartureDate DATE
AS
BEGIN
    SET NOCOUNT ON;
    -- The collation is case-insensitive, so UPPER() was never needed
    SELECT s.SeatNumber, s.FareClass, s.Status
    FROM dbo.SeatInventory s
    WHERE s.FlightNumber = @FlightNumber
      AND s.DepartureTime >= @DepartureDate
      AND s.DepartureTime <  DATEADD(DAY, 1, @DepartureDate)
      AND s.Status = 'Available';
END"""

SEAT_HOLD_FIX = """CREATE OR ALTER PROCEDURE dbo.usp_HoldSeat
    @FlightNumber VARCHAR(8), @DepartureTime DATETIME2(0), @SeatNumber VARCHAR(4)
AS
BEGIN
    SET NOCOUNT ON;
    UPDATE dbo.SeatInventory SET Status = 'Held', HeldAt = SYSUTCDATETIME()
    WHERE FlightNumber = @FlightNumber AND DepartureTime = @DepartureTime
      AND SeatNumber = @SeatNumber AND Status = 'Available';
END"""


class Allowed(unittest.TestCase):
    def ok(self, sql, kind, target, allowed=sql_guard.ALL_KINDS):
        r = sql_guard.check(sql, allowed)
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["kind"], r["target"]), (kind, target))

    def test_workshop_procedure_fixes(self):
        self.ok(SEAT_MAP_FIX, "procedure", "dbo.usp_GetSeatMap")
        self.ok(SEAT_HOLD_FIX, "procedure", "dbo.usp_HoldSeat")
        self.ok("CREATE OR ALTER PROCEDURE [dbo].[usp_FindSeatsByFlight] @Flight VARCHAR(8) AS "
                "SELECT TOP 50 * FROM dbo.SeatInventory WHERE FlightNumber = @Flight;",
                "procedure", "dbo.usp_FindSeatsByFlight")

    def test_index_and_statistics(self):
        self.ok("CREATE NONCLUSTERED INDEX IX_SeatInventory_FareClass ON dbo.SeatInventory (FareClass) "
                "INCLUDE (Status) WHERE Status = 'Available' WITH (ONLINE = ON, DROP_EXISTING = OFF);",
                "index", "dbo.SeatInventory")
        self.ok("UPDATE STATISTICS dbo.SeatInventory WITH SAMPLE 10 PERCENT;", "statistics", "dbo.SeatInventory")
        self.ok("UPDATE STATISTICS dbo.SeatInventory -- a comment\r\n", "statistics", "dbo.SeatInventory")

    def test_quotes_inside_strings(self):
        self.ok("CREATE INDEX IX_a ON dbo.SeatInventory (Status) WHERE Status = 'it''s -- fine'",
                "index", "dbo.SeatInventory")

    def test_alter_procedure(self):
        self.ok("ALTER PROCEDURE dbo.usp_GetSeatMap AS SELECT 1", "procedure", "dbo.usp_GetSeatMap")

    def test_code_only_blanks_strings_and_comments(self):
        self.assertEqual(sql_guard.code_only("SELECT 'DELETE' /* UPDATE */ -- INSERT\nFROM [x y]"),
                         "SELECT '' FROM [x]")

    def test_lambda_allows_procedures_only(self):
        r = sql_guard.check("UPDATE STATISTICS dbo.SeatInventory", allowed=("procedure",))
        self.assertFalse(r["ok"])
        self.ok(SEAT_MAP_FIX, "procedure", "dbo.usp_GetSeatMap", allowed=("procedure",))


class Rejected(unittest.TestCase):
    def rejected(self, sql, allowed=sql_guard.ALL_KINDS):
        r = sql_guard.check(sql, allowed)
        self.assertFalse(r["ok"], f"should be rejected: {sql!r} -> {r}")
        return r["error"]

    # The bypasses in the report: a regex comment stripper hid the second statement
    def test_line_comment_inside_string(self):
        self.rejected("CREATE INDEX ix ON dbo.SeatInventory (FareClass) WHERE Status = 'a--'; "
                      "TRUNCATE TABLE dbo.SeatInventory")
        self.rejected("CREATE INDEX ix ON dbo.SeatInventory (FareClass) WHERE Status = 'active--'; "
                      "DROP TABLE dbo.SeatInventory")

    def test_block_comment_markers_inside_strings(self):
        self.rejected("CREATE INDEX ix ON dbo.SeatInventory (FareClass) WHERE Status IN ('/*',\n'x'); "
                      "TRUNCATE TABLE dbo.SeatInventory; SELECT '*/')")

    def test_bare_carriage_return(self):
        self.rejected("UPDATE STATISTICS dbo.SeatInventory -- note\rTRUNCATE TABLE dbo.SeatInventory")
        self.rejected("UPDATE STATISTICS dbo.SeatInventory -- note\rALTER INDEX ALL ON dbo.SeatInventory DISABLE")

    def test_nested_block_comment(self):
        self.rejected("UPDATE STATISTICS dbo.SeatInventory /* a /* b */ ; ALTER INDEX ALL ON dbo.SeatInventory "
                      "DISABLE */")

    def test_forbidden_word_hidden_in_procedure_body(self):
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS SELECT 'x--'; DROP TABLE dbo.Bookings")
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS SELECT '/*'; TRUNCATE TABLE dbo.Bookings; "
                      "SELECT '*/'", allowed=("procedure",))

    # Statements that do not need a semicolon
    def test_second_statement_without_semicolon(self):
        self.rejected("UPDATE STATISTICS dbo.SeatInventory DELETE FROM dbo.SeatInventory")
        self.rejected("CREATE INDEX ix ON dbo.SeatInventory (FareClass) "
                      "ALTER INDEX ALL ON dbo.SeatInventory DISABLE")
        self.rejected("UPDATE STATISTICS dbo.SeatInventory\nEXEC dbo.usp_HoldSeat 'BA1', '2027-07-10', '1A'")

    # Forbidden words in strings (dynamic SQL), and ways to run with more rights
    def test_dynamic_sql_and_impersonation(self):
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS EXEC('DR' + 'OP TABLE dbo.Bookings')")
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS EXEC sp_executesql N'SELECT 1'")
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS DECLARE @s NVARCHAR(100) = N'x'; EXEC @s")
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap WITH EXECUTE AS OWNER AS SELECT 1")
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS ALTER TABLE dbo.SeatInventory DROP COLUMN Status")
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS ALTER ROLE db_owner ADD MEMBER x")
        self.rejected("CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap AS SELECT 'xp_cmdshell'")

    def test_malformed(self):
        self.rejected("CREATE INDEX ix ON dbo.SeatInventory (FareClass) WHERE Status = 'unterminated")
        self.rejected("UPDATE STATISTICS dbo.SeatInventory /* unterminated")
        self.rejected("UPDATE STATISTICS [dbo.SeatInventory")
        self.rejected("UPDATE STATISTICS dbo.SeatInventory\x00; TRUNCATE TABLE dbo.SeatInventory")
        self.rejected("SELECT * FROM dbo.Users")
        self.rejected("")


class Copies(unittest.TestCase):
    def test_copies_are_identical(self):
        for other in (LAMBDA_COPY, LAB1_COPY):
            self.assertTrue(filecmp.cmp(AGENT_COPY, other, shallow=False),
                            f"labs/pattern2/sql_guard.py and {os.path.relpath(other, ROOT)} differ")


if __name__ == "__main__":
    unittest.main()
