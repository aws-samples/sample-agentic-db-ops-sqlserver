-- Lab 3: three single-purpose retrievers in SQL Server 2025.
-- Each returns destinations in its own ranked order. Python fuses these lists
-- with the graph list from Neptune (see rank.py).
-- Usage: sql -i sql/retrievers.sql
SET QUOTED_IDENTIFIER ON;
GO
USE TravelAI;
GO
-- EDIT_DISTANCE and JARO_WINKLER_SIMILARITY are preview features in SQL Server 2025.
ALTER DATABASE SCOPED CONFIGURATION SET PREVIEW_FEATURES = ON;
GO

-- 1. Fuzzy: finds a destination even when its name is mistyped ("Santorni").
--    Compares every word and two-word phrase of the request with each name.
CREATE OR ALTER PROCEDURE dbo.usp_RetrieveFuzzy
    @QueryText NVARCHAR(1000), @TopK INT = 5, @MinSimilarity INT = 85
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @clean NVARCHAR(1000) = LOWER(TRANSLATE(@QueryText, N',.;:!?()"', N'         '));
    WITH words AS (
        SELECT value AS word, ordinal FROM STRING_SPLIT(@clean, N' ', 1) WHERE LEN(value) >= 3
    ), grams AS (
        SELECT word AS gram FROM words
        UNION ALL
        SELECT CONCAT(a.word, N' ', b.word) FROM words a JOIN words b ON b.ordinal = a.ordinal + 1
    ), scored AS (
        SELECT d.destination_id, d.name,
               MAX(JARO_WINKLER_SIMILARITY(LOWER(d.name), g.gram)) AS similarity,
               MIN(EDIT_DISTANCE(LOWER(d.name), g.gram)) AS edit_distance
        FROM Destinations d CROSS JOIN grams g
        GROUP BY d.destination_id, d.name
    )
    SELECT TOP (@TopK) destination_id, name, similarity, edit_distance,
           ROW_NUMBER() OVER (ORDER BY similarity DESC, edit_distance ASC) AS rank
    FROM scored WHERE similarity >= @MinSimilarity
    ORDER BY rank;
END;
GO

-- 2. Full-text: keyword match with stemming on the destination description.
CREATE OR ALTER PROCEDURE dbo.usp_RetrieveFulltext
    @QueryText NVARCHAR(1000), @TopK INT = 5
AS
BEGIN
    SET NOCOUNT ON;
    SELECT TOP (@TopK) d.destination_id, d.name, ft.[RANK] AS fulltext_rank_score,
           ROW_NUMBER() OVER (ORDER BY ft.[RANK] DESC) AS rank
    FROM FREETEXTTABLE(Destinations, description, @QueryText) AS ft
    JOIN Destinations d ON d.destination_id = ft.[KEY]
    ORDER BY rank;
END;
GO

-- 3. Vector: semantic match. The request is embedded in SQL Server through the
--    bedrock_embed external model, then compared with each description embedding.
CREATE OR ALTER PROCEDURE dbo.usp_RetrieveVector
    @QueryText NVARCHAR(1000), @TopK INT = 5
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @q VECTOR(1024) = AI_GENERATE_EMBEDDINGS(@QueryText USE MODEL bedrock_embed);
    SELECT TOP (@TopK) destination_id, name,
           CAST(VECTOR_DISTANCE('cosine', description_vector, @q) AS DECIMAL(6,4)) AS cosine_distance,
           ROW_NUMBER() OVER (ORDER BY VECTOR_DISTANCE('cosine', description_vector, @q)) AS rank
    FROM Destinations WHERE description_vector IS NOT NULL
    ORDER BY rank;
END;
GO

-- Try the two keyword retrievers with Bob's request.
-- usp_RetrieveVector is tried in vectors_101.sql (1.2 Vector search).
DECLARE @bob NVARCHAR(1000) = N'Beach trip in Santorni for my family in July, flying from London. Kids love being in the water, and we need a rental car for our gear.';
EXEC dbo.usp_RetrieveFuzzy    @bob;
EXEC dbo.usp_RetrieveFulltext @bob;
GO
