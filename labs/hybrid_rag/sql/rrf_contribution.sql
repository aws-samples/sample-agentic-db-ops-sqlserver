-- Pattern 4b: reciprocal rank fusion, dbo.fn_RrfContribution. Ships with one bug, between the LAB_RANK_EDIT markers.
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
    -- LAB_RANK_EDIT_START
    RETURN 1.0 * @rank / (@k + @rank);
    -- LAB_RANK_EDIT_END
END;
GO
