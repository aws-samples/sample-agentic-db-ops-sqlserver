-- Pattern 4b: reciprocal rank fusion, dbo.fn_RrfContribution.
-- Each search adds a share for every destination it found; usp_RetrieveHybrid sums the shares.
-- Usage: sql -i sql/rrf_contribution.sql
USE TravelAI;
GO
CREATE OR ALTER FUNCTION dbo.fn_RrfContribution (@rank INT, @k INT)
RETURNS FLOAT
WITH SCHEMABINDING
AS
BEGIN
    IF @rank IS NULL RETURN 0;           -- this search did not find the destination
    RETURN 1.0 / (@k + @rank);
END;
GO
