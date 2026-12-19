-- =============================================================================
-- 06_app_search_procedures.sql
-- Stored procedures that back the Atlas main-page search (Destinations,
-- Flights, Hotels, Activities). These replace the inline queries that used to
-- live in the FastAPI backend (backend/db.py), so the customer-facing search
-- workload shows up in Query Store as named procedures.
--
-- Plain TEXT SEARCH (no semantic / no TravelAI). Multi-word queries are
-- tokenized with STRING_SPLIT and matched with OR-any-token across the relevant
-- descriptive columns. Destinations add typo tolerance: when nothing matches,
-- a word with JARO_WINKLER_SIMILARITY >= 90 to a word in the name, country,
-- climate, tags or description matches instead, so "desrt" finds the desert destinations and "parsi"
-- finds Paris, and one missing letter is allowed ("ocen" finds ocean); "rome"
-- does not match "home".
--
-- Depends on the enrichment columns added by 05_enrich_for_app_search.sql
-- (DisplayName/Tags, Hotels.City/Amenities, Activities.Category/Tags/City,
-- Flights.OriginCity/DestCity). Idempotent via CREATE OR ALTER; safe to re-run.
--
-- NOTE: these are intentionally separate from the sp_* anti-pattern procedures
-- used by the benchmark/SRE scenario and do not modify them.
-- =============================================================================
USE TravelHub;
GO

-- JARO_WINKLER_SIMILARITY is a preview feature in SQL Server 2025.
ALTER DATABASE SCOPED CONFIGURATION SET PREVIEW_FEATURES = ON;
GO

-- ---------------------------------------------------------------------------
-- Destinations: de-duplicated to one row per real city, ranked by popularity.
-- ---------------------------------------------------------------------------
CREATE OR ALTER PROCEDURE dbo.usp_App_SearchDestinations
    @Search NVARCHAR(400) = N'',
    @TopK   INT           = 8
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @clean NVARCHAR(400) = REPLACE(REPLACE(REPLACE(ISNULL(@Search, N''), '-', ' '), ',', ' '), '/', ' ');
    DECLARE @dest TABLE (DisplayName NVARCHAR(200), Country NVARCHAR(200), Continent NVARCHAR(100),
                         Climate NVARCHAR(100), Season NVARCHAR(100), Tags NVARCHAR(1000),
                         Description NVARCHAR(4000), PopularityScore FLOAT);
    -- Method and MatchedOn say why each destination matched, for the result card
    DECLARE @hits TABLE (DisplayName NVARCHAR(200) PRIMARY KEY, similarity INT,
                         Method NVARCHAR(20), MatchedOn NVARCHAR(400));
    -- The search words that carry meaning: 3+ letters and not a filler word, so
    -- "places where i can surf" searches for "surf" only.
    DECLARE @words TABLE (word NVARCHAR(400) PRIMARY KEY);
    INSERT INTO @words
    SELECT DISTINCT LOWER(value) FROM STRING_SPLIT(@clean, ' ')
    WHERE LEN(value) >= 3 AND LOWER(value) NOT IN (
        N'the', N'and', N'for', N'with', N'where', N'what', N'which', N'can', N'could', N'would',
        N'want', N'like', N'find', N'show', N'some', N'any', N'our', N'you', N'your', N'near',
        N'place', N'places', N'somewhere', N'good', N'best', N'great', N'nice', N'trip', N'trips',
        N'holiday', N'holidays', N'vacation', N'visit', N'travel', N'from', N'that', N'this',
        N'are', N'there', N'have', N'has', N'love', N'loves', N'into', N'out', N'all');

    -- One row per city
    INSERT INTO @dest
    SELECT DisplayName, Country, Continent, Climate, Season, Tags, Description, PopularityScore
    FROM (SELECT DisplayName, Country, Continent, Climate, Season, Tags,
                 CAST(Description AS NVARCHAR(4000)) AS Description, PopularityScore,
                 ROW_NUMBER() OVER (PARTITION BY DisplayName ORDER BY PopularityScore DESC) AS rn
          FROM dbo.Destinations) x
    WHERE rn = 1;

    IF NOT EXISTS (SELECT 1 FROM @words)
        INSERT INTO @hits SELECT DisplayName, 100, N'All', NULL FROM @dest;
    ELSE
        -- 1. Keyword: any search word appears in a field. MatchedOn lists each word and
        --    the first field it was found in, for example: "beach" in tags.
        -- Ranked by how many search words matched.
        INSERT INTO @hits
        SELECT d.DisplayName, 100 + m.matched, N'Keyword', m.detail
        FROM @dest d
        CROSS APPLY (
            SELECT STRING_AGG(CONCAT(N'"', x.tok, N'" in ', x.field), N', ') AS detail, COUNT(*) AS matched
            FROM (SELECT t.word AS tok,
                         (SELECT TOP 1 f.field
                          FROM (VALUES (1, N'name', d.DisplayName), (2, N'country', d.Country),
                                       (3, N'continent', d.Continent), (4, N'climate', d.Climate),
                                       (5, N'season', d.Season), (6, N'tags', ISNULL(d.Tags, N'')),
                                       (7, N'description', ISNULL(d.Description, N''))) f(ord, field, val)
                          WHERE f.val LIKE '%' + t.word + '%' ORDER BY f.ord) AS field
                  FROM @words t) x
            WHERE x.field IS NOT NULL) m
        WHERE m.detail IS NOT NULL;

    -- 2. Nothing matched: typo tolerance. A search word of 4+ letters matches a word in the
    --    name, country, climate, tags or description with Jaro-Winkler similarity 90 or more,
    --    or one missing letter. MatchedOn shows the closest word, for example: "desrt" ~ "desert".
    IF NOT EXISTS (SELECT 1 FROM @hits)
        INSERT INTO @hits
        SELECT DisplayName, sim, N'Fuzzy',
               CONCAT(N'"', tok, N'" ~ "', word, N'"',
                      CASE WHEN sim >= 90 THEN CONCAT(N' (Jaro-Winkler ', sim, N')') ELSE N' (one letter missing)' END)
        FROM (SELECT d.DisplayName, t.word AS tok, LOWER(w.value) AS word,
                     CAST(JARO_WINKLER_SIMILARITY(t.word, LOWER(w.value)) AS INT) AS sim,
                     ROW_NUMBER() OVER (PARTITION BY d.DisplayName
                                        ORDER BY JARO_WINKLER_SIMILARITY(t.word, LOWER(w.value)) DESC) AS rn
              FROM @dest d
              CROSS APPLY STRING_SPLIT(REPLACE(REPLACE(REPLACE(CONCAT(d.DisplayName, ' ', d.Country, ' ', d.Climate, ' ', d.Tags, ' ', d.Description), ',', ' '), '.', ' '), '-', ' '), ' ') w
              CROSS JOIN @words t
              WHERE LEN(w.value) >= 3 AND LEN(t.word) >= 4
                AND (JARO_WINKLER_SIMILARITY(t.word, LOWER(w.value)) >= 90
                     -- or exactly one missing letter: "ocen" -> "ocean"
                     OR (LEN(w.value) = LEN(t.word) + 1 AND EDIT_DISTANCE(t.word, LOWER(w.value)) = 1))) z
        WHERE rn = 1;

    SELECT TOP (@TopK)
        d.DisplayName, d.Country, d.Continent, d.Climate, d.Season, d.Tags, d.Description, d.PopularityScore,
        h.Method, h.MatchedOn
    FROM @dest d JOIN @hits h ON h.DisplayName = d.DisplayName
    ORDER BY h.similarity DESC, d.PopularityScore DESC, d.DisplayName;
END
GO

-- ---------------------------------------------------------------------------
-- Flights: single leg (origin -> destination on/after an optional date).
-- The backend calls this twice for a round-trip (outbound + return).
-- ---------------------------------------------------------------------------
CREATE OR ALTER PROCEDURE dbo.usp_App_SearchFlights
    @Origin      NVARCHAR(200) = N'',
    @Destination NVARCHAR(200) = N'',
    @DepartDate  DATE          = NULL,
    @TopK        INT           = 8
AS
BEGIN
    SET NOCOUNT ON;
    SELECT TOP (@TopK)
        Airline, FlightNumber, OriginCity, DestCity, Origin, Destination,
        CONVERT(varchar(10), DepartDate, 23) AS DepartDate,
        CONVERT(varchar(5),  DepartTime, 108) AS DepartTime,
        CONVERT(varchar(5),  ArriveTime, 108) AS ArriveTime,
        DurationMinutes, Price, SeatsAvailable, Aircraft
    FROM dbo.Flights
    WHERE (LTRIM(RTRIM(@Origin)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(@Origin, '-', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (OriginCity LIKE '%' + s.value + '%' OR Origin LIKE '%' + s.value + '%')))
      AND (LTRIM(RTRIM(@Destination)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(@Destination, '-', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (DestCity LIKE '%' + s.value + '%' OR Destination LIKE '%' + s.value + '%')))
      AND (@DepartDate IS NULL OR DepartDate >= @DepartDate)
    ORDER BY DepartDate ASC, Price ASC;
END
GO

-- ---------------------------------------------------------------------------
-- Hotels: text search by city / name / amenities / country.
-- (Nights and total stay price are computed in the backend from check-in/out.)
-- ---------------------------------------------------------------------------
CREATE OR ALTER PROCEDURE dbo.usp_App_SearchHotels
    @Search NVARCHAR(400) = N'',
    @TopK   INT           = 8
AS
BEGIN
    SET NOCOUNT ON;
    SELECT TOP (@TopK)
        h.HotelName, h.City, d.Country, h.StarRating, h.PricePerNight, h.ReviewScore, h.Amenities
    FROM dbo.Hotels h
    JOIN dbo.Destinations d ON h.DestinationID = d.DestinationID
    WHERE (LTRIM(RTRIM(@Search)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(REPLACE(@Search, '-', ' '), ',', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (h.City LIKE '%' + s.value + '%'
                   OR h.HotelName LIKE '%' + s.value + '%'
                   OR ISNULL(h.Amenities, '') LIKE '%' + s.value + '%'
                   OR d.Country LIKE '%' + s.value + '%')))
    ORDER BY h.ReviewScore DESC, h.PricePerNight ASC;
END
GO

-- ---------------------------------------------------------------------------
-- Activities: text search by name / category / tags / city / country / desc.
-- ---------------------------------------------------------------------------
CREATE OR ALTER PROCEDURE dbo.usp_App_SearchActivities
    @Search NVARCHAR(400) = N'',
    @TopK   INT           = 8
AS
BEGIN
    SET NOCOUNT ON;
    SELECT TOP (@TopK)
        a.ActivityName, a.Category, a.Tags, a.City, d.Country,
        a.Price, a.DurationHours, a.DifficultyLevel
    FROM dbo.Activities a
    JOIN dbo.Destinations d ON a.DestinationID = d.DestinationID
    WHERE (LTRIM(RTRIM(@Search)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(REPLACE(@Search, '-', ' '), ',', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (a.ActivityName LIKE '%' + s.value + '%'
                   OR a.Category LIKE '%' + s.value + '%'
                   OR ISNULL(a.Tags, '') LIKE '%' + s.value + '%'
                   OR a.City LIKE '%' + s.value + '%'
                   OR d.Country LIKE '%' + s.value + '%'
                   OR CAST(a.Description AS NVARCHAR(4000)) LIKE '%' + s.value + '%')))
    ORDER BY a.Price ASC;
END
GO

PRINT 'App search stored procedures (usp_App_Search*) created/updated.';
GO
