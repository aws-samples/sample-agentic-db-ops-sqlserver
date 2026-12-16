SET QUOTED_IDENTIFIER ON;
GO
-- Atlas Adventures main-page Destinations search: fuzzy, full-text and vector search in
-- one procedure, fused with Reciprocal Rank Fusion (RRF) in SQL Server.
--
-- Every result row carries its provenance: its rank in each search, the evidence that
-- search used (the word pair for fuzzy, the matched words for full-text, the cosine
-- distance for vector) and each search's RRF contribution. The application only
-- displays these columns; it does not recompute anything.
--
-- Usage: EXEC dbo.usp_App_SearchDestinations @Search = N'places where i can surf', @TopK = 8;
--        Add @Columns = N'lab' for a compact view in the terminal: name, each search's rank and
--        evidence, and the RRF score.
--
-- Pattern 4b ships this procedure with one bug in each search, between LAB_*_EDIT markers.
-- Repair each one, redeploy with: sql -i sql/app_search.sql
USE TravelAI;
GO

CREATE OR ALTER PROCEDURE dbo.usp_App_SearchDestinations
    @Search NVARCHAR(400) = N'',
    @TopK   INT           = 8,
    @PerSearch INT        = 10,     -- candidates each search contributes to fusion
    @RrfK   INT           = 60,
    @Columns NVARCHAR(10) = N'all',  -- 'lab': only the search columns, narrow, for the terminal
    -- LAB_VECTOR_EDIT_START
    @MaxDistance DECIMAL(6,4) = 0.25  -- vector search keeps only close meanings
    -- LAB_VECTOR_EDIT_END
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @clean NVARCHAR(400) = LOWER(TRANSLATE(ISNULL(@Search, N''), N',.;:!?()"-/', N'           '));

    -- Search words that carry meaning: 3+ letters and not a filler word
    DECLARE @words TABLE (word NVARCHAR(400) PRIMARY KEY);
    INSERT INTO @words
    SELECT DISTINCT value FROM STRING_SPLIT(@clean, N' ')
    WHERE LEN(value) >= 3 AND value NOT IN (
        N'the', N'and', N'for', N'with', N'where', N'what', N'which', N'can', N'could', N'would',
        N'want', N'like', N'find', N'show', N'some', N'any', N'our', N'you', N'your', N'near',
        N'place', N'places', N'somewhere', N'good', N'best', N'great', N'nice', N'trip', N'trips',
        N'holiday', N'holidays', N'vacation', N'visit', N'travel', N'from', N'that', N'this',
        N'are', N'there', N'have', N'has', N'love', N'loves', N'into', N'out', N'all');

    -- No search words: the most popular destinations
    IF NOT EXISTS (SELECT 1 FROM @words)
    BEGIN
        SELECT TOP (@TopK) d.destination_id, d.name, d.country_code, d.region, d.climate, d.best_season,
               CAST(d.description AS NVARCHAR(4000)) AS description, d.popularity_score,
               CAST(NULL AS INT) AS fuzzy_rank, CAST(NULL AS NVARCHAR(200)) AS fuzzy_match,
               CAST(NULL AS INT) AS fulltext_rank, CAST(NULL AS NVARCHAR(400)) AS fulltext_words,
               CAST(NULL AS INT) AS vector_rank, CAST(NULL AS DECIMAL(6,4)) AS cosine_distance,
               CAST(NULL AS FLOAT) AS rrf_score
        FROM dbo.Destinations d ORDER BY d.popularity_score DESC, d.name;
        RETURN;
    END;

    DECLARE @fuzzy TABLE (destination_id INT PRIMARY KEY, rnk INT, match_text NVARCHAR(200));
    DECLARE @ft    TABLE (destination_id INT PRIMARY KEY, rnk INT, words NVARCHAR(400));
    DECLARE @vec   TABLE (destination_id INT PRIMARY KEY, rnk INT, distance DECIMAL(6,4));

    -- 1. Fuzzy: a search word is a near-miss of a word in the name or description
    --    (Jaro-Winkler 90+, or one missing letter), for misspellings such as "desrt".
    INSERT INTO @fuzzy
    SELECT TOP (@PerSearch) destination_id,
           ROW_NUMBER() OVER (ORDER BY sim DESC, destination_id),
           CONCAT(N'"', tok, N'" ~ "', word, N'" (', sim, N')')
    FROM (SELECT d.destination_id, t.word AS tok, w.value AS word,
                 CAST(JARO_WINKLER_SIMILARITY(t.word, w.value) AS INT) AS sim,
                 ROW_NUMBER() OVER (PARTITION BY d.destination_id
                                    ORDER BY JARO_WINKLER_SIMILARITY(t.word, w.value) DESC) AS best
          FROM dbo.Destinations d
          CROSS APPLY STRING_SPLIT(LOWER(TRANSLATE(CONCAT(d.name, N' ', CAST(d.description AS NVARCHAR(4000))),
                                                   N',.;:!?()"-/', N'           ')), N' ') w
          CROSS JOIN @words t
          WHERE LEN(t.word) >= 4 AND LEN(w.value) >= 3 AND w.value <> t.word
            -- LAB_FUZZY_EDIT_START
            AND (JARO_WINKLER_SIMILARITY(t.word, w.value) >= 100
                 OR (LEN(w.value) = LEN(t.word) + 1 AND EDIT_DISTANCE(t.word, w.value) = 0))) z
            -- LAB_FUZZY_EDIT_END
    WHERE best = 1
    ORDER BY sim DESC, destination_id;

    -- 2. Full-text: FREETEXT over name and description, with stemming ("surf" finds
    --    "surfing"). fulltext_words lists the search words that appear in the text.
    INSERT INTO @ft
    SELECT TOP (@PerSearch) ft.[KEY], ROW_NUMBER() OVER (ORDER BY ft.[RANK] DESC, ft.[KEY]),
           ISNULL((SELECT STRING_AGG(CONCAT(N'"', w.word, N'"'), N', ') FROM @words w
                    WHERE CONCAT(d.name, N' ', CAST(d.description AS NVARCHAR(4000))) LIKE N'%' + w.word + N'%'),
                  N'another form of a search word')
    -- LAB_FULLTEXT_EDIT_START
    FROM FREETEXTTABLE(dbo.Destinations, name, @Search) ft
    -- LAB_FULLTEXT_EDIT_END
    JOIN dbo.Destinations d ON d.destination_id = ft.[KEY]
    ORDER BY ft.[RANK] DESC, ft.[KEY];

    -- 3. Vector: the search is embedded in SQL Server (bedrock_embed, Titan Text
    --    Embeddings V2) and compared with each description embedding by meaning. Only
    --    destinations within @MaxDistance count, so a poor match does not pad the list.
    DECLARE @q VECTOR(1024) = AI_GENERATE_EMBEDDINGS(@Search USE MODEL bedrock_embed);
    INSERT INTO @vec
    SELECT TOP (@PerSearch) destination_id,
           ROW_NUMBER() OVER (ORDER BY VECTOR_DISTANCE('cosine', description_vector, @q), destination_id),
           CAST(VECTOR_DISTANCE('cosine', description_vector, @q) AS DECIMAL(6,4))
    FROM dbo.Destinations
    WHERE description_vector IS NOT NULL AND VECTOR_DISTANCE('cosine', description_vector, @q) <= @MaxDistance
    ORDER BY VECTOR_DISTANCE('cosine', description_vector, @q), destination_id;

    -- 4. Reciprocal Rank Fusion: each search adds 1 / (k + rank) for the destinations it found
    IF @Columns = N'lab'
    BEGIN
        SELECT TOP (@TopK) CAST(d.name AS NVARCHAR(14)) AS name,
               CAST(f.rnk AS SMALLINT) AS fuzzy_rank, CAST(f.match_text AS NVARCHAR(32)) AS fuzzy_match,
               CAST(t.rnk AS SMALLINT) AS fulltext_rank, CAST(t.words AS NVARCHAR(28)) AS fulltext_words,
               CAST(v.rnk AS SMALLINT) AS vector_rank, v.distance AS cosine_distance,
               CAST(ISNULL(1.0 / (@RrfK + f.rnk), 0) + ISNULL(1.0 / (@RrfK + t.rnk), 0)
                    + ISNULL(1.0 / (@RrfK + v.rnk), 0) AS DECIMAL(7,6)) AS rrf_score
        FROM dbo.Destinations d
        LEFT JOIN @fuzzy f ON f.destination_id = d.destination_id
        LEFT JOIN @ft t    ON t.destination_id = d.destination_id
        LEFT JOIN @vec v   ON v.destination_id = d.destination_id
        WHERE f.destination_id IS NOT NULL OR t.destination_id IS NOT NULL OR v.destination_id IS NOT NULL
        ORDER BY rrf_score DESC, d.popularity_score DESC, d.name;
        RETURN;
    END;
    SELECT TOP (@TopK) d.destination_id, d.name, d.country_code, d.region, d.climate, d.best_season,
           CAST(d.description AS NVARCHAR(4000)) AS description, d.popularity_score,
           f.rnk AS fuzzy_rank, f.match_text AS fuzzy_match,
           t.rnk AS fulltext_rank, t.words AS fulltext_words,
           v.rnk AS vector_rank, v.distance AS cosine_distance,
           ISNULL(1.0 / (@RrfK + f.rnk), 0) + ISNULL(1.0 / (@RrfK + t.rnk), 0)
             + ISNULL(1.0 / (@RrfK + v.rnk), 0) AS rrf_score
    FROM dbo.Destinations d
    LEFT JOIN @fuzzy f ON f.destination_id = d.destination_id
    LEFT JOIN @ft t    ON t.destination_id = d.destination_id
    LEFT JOIN @vec v   ON v.destination_id = d.destination_id
    WHERE f.destination_id IS NOT NULL OR t.destination_id IS NOT NULL OR v.destination_id IS NOT NULL
    ORDER BY rrf_score DESC, d.popularity_score DESC, d.name;
END;
GO
