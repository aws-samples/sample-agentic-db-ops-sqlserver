-- Pattern 4b: hybrid search, dbo.usp_RetrieveHybrid. Ships with one bug, between the LAB_RETRIEVE_EDIT markers.
-- Reads request @RequestId from dbo.SearchRequests (saved by prepare_request.py), runs four searches
-- with their own query, fuses them with dbo.fn_RrfContribution (k = 60), then applies the rules:
-- the facets on the stays, and a direct flight (from the graph). One row per destination.
-- Usage: sql -i sql/hybrid_search.sql
USE TravelAI;
GO
SET QUOTED_IDENTIFIER ON;
GO
CREATE OR ALTER PROCEDURE dbo.usp_RetrieveHybrid
    @RequestId INT, @TopK INT = 8
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @r NVARCHAR(MAX) = (SELECT CAST(request AS NVARCHAR(MAX)) FROM dbo.SearchRequests WHERE request_id = @RequestId);
    IF @r IS NULL THROW 50002, N'No such request in dbo.SearchRequests. Save one first: python3 prepare_request.py (lab_state.sh break clears saved requests).', 1;

    DECLARE @fuzzy NVARCHAR(400)  = JSON_VALUE(@r, '$.queries.fuzzy'),
            @ft    NVARCHAR(400)  = JSON_VALUE(@r, '$.queries.fulltext'),
            @vec   NVARCHAR(400)  = JSON_VALUE(@r, '$.queries.vector'),
            @from  NVARCHAR(100)  = JSON_VALUE(@r, '$.queries.graph.flight_from'),
            @month TINYINT        = JSON_VALUE(@r, '$.queries.graph.month'),
            @near  NVARCHAR(200)  = JSON_VALUE(@r, '$.queries.graph.near'),
            @maxPrice DECIMAL(10,2) = JSON_VALUE(@r, '$.facets.max_price'),
            @minBeds  INT           = JSON_VALUE(@r, '$.facets.min_bedrooms'),
            @pets     BIT           = CASE JSON_VALUE(@r, '$.facets.pet_friendly') WHEN 'true' THEN 1 ELSE 0 END,
            @family   BIT           = CASE JSON_VALUE(@r, '$.facets.family_allowed') WHEN 'true' THEN 1 ELSE 0 END,
            @region   NVARCHAR(40)  = JSON_VALUE(@r, '$.facets.region');
    -- facets.region: one of the regions prepare_request.py allows; each country belongs to one
    DECLARE @regions TABLE (cc CHAR(2) PRIMARY KEY, region NVARCHAR(20) NOT NULL);
    INSERT @regions VALUES
        ('ES',N'Europe'),('PT',N'Europe'),('FR',N'Europe'),('IT',N'Europe'),('GR',N'Europe'),('HR',N'Europe'),('CH',N'Europe'),
        ('IS',N'Europe'),('GB',N'Europe'),('IE',N'Europe'),('DE',N'Europe'),('NL',N'Europe'),('AT',N'Europe'),('MT',N'Europe'),
        ('CY',N'Europe'),('SE',N'Europe'),('NO',N'Europe'),('DK',N'Europe'),('FI',N'Europe'),('BE',N'Europe'),('CZ',N'Europe'),
        ('PL',N'Europe'),('HU',N'Europe'),('ME',N'Europe'),('TR',N'Europe'),
        ('JP',N'Asia'),('ID',N'Asia'),('TH',N'Asia'),('KR',N'Asia'),('IN',N'Asia'),('CN',N'Asia'),('VN',N'Asia'),('SG',N'Asia'),
        ('MY',N'Asia'),('PH',N'Asia'),('LK',N'Asia'),('MV',N'Asia'),('NP',N'Asia'),('KH',N'Asia'),
        ('MA',N'Africa'),('ZA',N'Africa'),('TZ',N'Africa'),('KE',N'Africa'),('EG',N'Africa'),('MU',N'Africa'),('SC',N'Africa'),
        ('NA',N'Africa'),('BW',N'Africa'),
        ('US',N'North America'),('CA',N'North America'),('MX',N'North America'),('CR',N'North America'),('CU',N'North America'),
        ('JM',N'North America'),('BS',N'North America'),('DO',N'North America'),
        ('BR',N'South America'),('PE',N'South America'),('AR',N'South America'),('CL',N'South America'),('CO',N'South America'),
        ('EC',N'South America'),
        ('AU',N'Oceania'),('NZ',N'Oceania'),('FJ',N'Oceania'),('PF',N'Oceania'),
        ('AE',N'Middle East'),('QA',N'Middle East'),('OM',N'Middle East'),('JO',N'Middle East'),('IL',N'Middle East'),('SA',N'Middle East');

    -- Fuzzy: destination names close to a word in the query (typos)
    SELECT TOP (@TopK) destination_id, ROW_NUMBER() OVER (ORDER BY sim DESC) AS rank,
           CONCAT(N'"', word, N'" ~ "', name, N'" (', sim, N')') AS evidence
    INTO #fuzzy
    FROM (SELECT d.destination_id, d.name, w.value AS word,
                 CAST(JARO_WINKLER_SIMILARITY(LOWER(CAST(d.name AS NVARCHAR(200))), w.value) AS INT) AS sim,
                 ROW_NUMBER() OVER (PARTITION BY d.destination_id ORDER BY JARO_WINKLER_SIMILARITY(LOWER(CAST(d.name AS NVARCHAR(200))), w.value) DESC) AS rn
          FROM dbo.Destinations d
          CROSS JOIN STRING_SPLIT(LOWER(CAST(ISNULL(@fuzzy, N'') AS NVARCHAR(400))), N' ') w
          WHERE LEN(w.value) >= 4) s
    WHERE rn = 1 AND sim >= 90;

    -- Full-text: every indexed text of a stay (name, description; after enrichment, its enriched text)
    SELECT TOP (@TopK) p.destination_id, ROW_NUMBER() OVER (ORDER BY MAX(ft.[RANK]) DESC) AS rank,
           CONCAT(MAX(p.name), N' [Properties#', MAX(p.property_id), N']') AS evidence
    INTO #fulltext
    FROM FREETEXTTABLE(dbo.Properties, *, @ft) ft
    JOIN dbo.Properties p ON p.property_id = ft.[KEY]
    GROUP BY p.destination_id;

    -- Vector: destinations whose description means the same as the query
    DECLARE @q VECTOR(1024) = AI_GENERATE_EMBEDDINGS(@vec USE MODEL bedrock_embed);
    SELECT TOP (@TopK) destination_id, ROW_NUMBER() OVER (ORDER BY dist) AS rank,
           CONCAT(N'cosine ', FORMAT(dist, '0.0000')) AS evidence
    INTO #vector
    FROM (SELECT destination_id, VECTOR_DISTANCE('cosine', description_vector, @q) AS dist
          FROM dbo.Destinations WHERE description_vector IS NOT NULL) v
    WHERE dist <= 0.90;

    -- Graph: every destination with a direct flight; ranked only when near a matching place
    CREATE TABLE #graph (destination_id INT, name NVARCHAR(14), rank SMALLINT, direct_flights SMALLINT,
                         flight_record NVARCHAR(16), near NVARCHAR(36), walk_m SMALLINT, place_record NVARCHAR(12));
    IF @from IS NOT NULL
        INSERT #graph EXEC dbo.usp_RetrieveGraph @FlightFrom = @from, @Month = @month, @Near = @near;

    WITH channels AS (
              SELECT destination_id, 'fuzzy' AS channel, rank FROM #fuzzy
    UNION ALL SELECT destination_id, 'fulltext', rank FROM #fulltext
    UNION ALL SELECT destination_id, 'vector', rank FROM #vector
    -- LAB_RETRIEVE_EDIT_START
    UNION ALL SELECT destination_id, 'graph', rank FROM #graph WHERE rank IS NOT NULL
    -- LAB_RETRIEVE_EDIT_END
    ),
    fused AS (
        SELECT destination_id,
               MAX(CASE channel WHEN 'fuzzy'    THEN rank END) AS fuzzy,
               MAX(CASE channel WHEN 'fulltext' THEN rank END) AS fulltext,
               MAX(CASE channel WHEN 'vector'   THEN rank END) AS vector,
               MAX(CASE channel WHEN 'graph'    THEN rank END) AS graph,
               SUM(dbo.fn_RrfContribution(rank, 60)) AS rrf
        FROM channels GROUP BY destination_id
    )
    SELECT CAST(d.name AS NVARCHAR(14)) AS destination,
           CAST(f.fuzzy AS SMALLINT) AS fuzzy, CAST(f.fulltext AS SMALLINT) AS fulltext,
           CAST(f.vector AS SMALLINT) AS vector, CAST(f.graph AS SMALLINT) AS graph,
           CAST(f.rrf AS DECIMAL(6,4)) AS rrf,
           CASE WHEN dropped.reason IS NULL THEN N'keep' ELSE N'drop' END AS verdict,
           CAST(COALESCE(dropped.reason, stay.fit) AS NVARCHAR(40)) AS why
    FROM fused f
    JOIN dbo.Destinations d ON d.destination_id = f.destination_id
    OUTER APPLY (   -- the best stay that meets the facets; an unknown bedrooms value is kept, not failed
        SELECT TOP 1 CONCAT(N'Properties#', p.property_id, N' $', CAST(p.nightly_price_usd AS INT),
                            CASE WHEN p.bedrooms IS NULL THEN N' bedrooms ?' ELSE CONCAT(N' ', p.bedrooms, N' bedrooms') END) AS fit
        FROM dbo.Properties p
        WHERE p.destination_id = f.destination_id AND p.is_active = 1
          AND (@maxPrice IS NULL OR p.nightly_price_usd <= @maxPrice)
          AND (@minBeds IS NULL OR p.bedrooms >= @minBeds OR p.bedrooms IS NULL)   -- unknown stays in
          AND (@pets = 0 OR p.pet_friendly = 1)
          AND (@family = 0 OR ISNULL(JSON_VALUE(p.amenities, '$.adults_only'), 'false') NOT IN ('true', '1'))
        ORDER BY CASE WHEN p.bedrooms IS NULL THEN 1 ELSE 0 END, p.nightly_price_usd) stay
    OUTER APPLY (   -- why a destination is dropped, with the records that show it
        SELECT CASE
            WHEN @region <> N'' AND NOT EXISTS (SELECT 1 FROM @regions g WHERE g.cc = d.country_code AND g.region = @region)
                THEN CONCAT(N'not in ', @region, N' (', d.country_code, N')')
            WHEN NOT EXISTS (SELECT 1 FROM dbo.Properties p WHERE p.destination_id = f.destination_id)
                THEN N'no stays on record'
            WHEN stay.fit IS NULL
                THEN CONCAT(N'no stay fits: ', (SELECT STRING_AGG(CONCAT(N'#', p.property_id, N' $', CAST(p.nightly_price_usd AS INT),
                                                       CASE WHEN p.pet_friendly = 0 THEN N' no dogs' WHEN JSON_VALUE(p.amenities, '$.adults_only') IN ('true', '1') THEN N' adults' ELSE N'' END), N', ')
                                                FROM dbo.Properties p WHERE p.destination_id = f.destination_id))
            WHEN @from IS NOT NULL AND NOT EXISTS (SELECT 1 FROM #graph g WHERE g.destination_id = f.destination_id)
                THEN CONCAT(N'no direct flight from ', @from)
        END AS reason) dropped
    ORDER BY CASE WHEN dropped.reason IS NULL THEN 0 ELSE 1 END, f.rrf DESC, d.name;
END;
GO
