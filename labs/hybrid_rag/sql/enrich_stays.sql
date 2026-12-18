-- Pattern 4b: cited tags for stays, generated in SQL Server.
--   dbo.usp_EnrichStays      sends each stay's description and reviews to Claude on Amazon Bedrock through
--                            the private /enrich route (sp_invoke_external_rest_endpoint), reads the tags with
--                            OPENJSON, and keeps a tag only if its phrase is really in the stay's text.
--   dbo.usp_EnrichStaysFast  loads the same tags from a saved run, for every stay, without model calls.
-- Usage: sql -i sql/enrich_stays.sql
USE TravelAI;
GO
SET QUOTED_IDENTIFIER ON;
GO
IF OBJECT_ID('dbo.StayTags') IS NULL
    CREATE TABLE dbo.StayTags (
        property_id INT NOT NULL CONSTRAINT FK_StayTags_Properties REFERENCES dbo.Properties(property_id),
        tag         NVARCHAR(40)  NOT NULL,
        source      NVARCHAR(20)  NOT NULL,      -- description or review
        phrase      NVARCHAR(400) NOT NULL,      -- the words the tag came from
        value       INT NULL,                    -- bedrooms, only when a sentence gives the number
        CONSTRAINT PK_StayTags PRIMARY KEY (property_id, tag)
    );
GO
CREATE OR ALTER PROCEDURE dbo.usp_EnrichStays
    @PropertyIds NVARCHAR(400) = N'5,11,32'      -- the stays to enrich; NULL for all
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @url NVARCHAR(4000) = (SELECT TOP 1 name FROM sys.database_scoped_credentials WHERE name LIKE N'%/prod/enrich');
    DECLARE @id INT, @text NVARCHAR(MAX), @payload NVARCHAR(MAX), @response NVARCHAR(MAX), @rc INT,
            @t0 DATETIME2 = SYSUTCDATETIME(), @n INT = 0, @dropped INT = 0;
    DECLARE @out TABLE (record NVARCHAR(30), tag NVARCHAR(40), [from] NVARCHAR(80));

    DECLARE stays CURSOR LOCAL FAST_FORWARD FOR
        SELECT property_id FROM dbo.Properties
        WHERE @PropertyIds IS NULL OR property_id IN (SELECT CAST(value AS INT) FROM STRING_SPLIT(@PropertyIds, N','));
    OPEN stays;
    FETCH NEXT FROM stays INTO @id;
    WHILE @@FETCH_STATUS = 0
    BEGIN
        -- One stay's own words: the host description and every guest review
        SELECT @payload = (SELECT p.description,
                                  JSON_QUERY((SELECT N'[' + STRING_AGG(CAST(N'"' + STRING_ESCAPE(r.body, 'json') + N'"' AS NVARCHAR(MAX)), N',') + N']'
                                              FROM dbo.Reviews r WHERE r.entity_type = N'property' AND r.entity_id = p.property_id)) AS reviews
                           FROM dbo.Properties p WHERE p.property_id = @id FOR JSON PATH, WITHOUT_ARRAY_WRAPPER),
               @text = (SELECT CONCAT_WS(N' | ', p.description,
                                (SELECT STRING_AGG(CAST(r.body AS NVARCHAR(MAX)), N' | ') FROM dbo.Reviews r
                                 WHERE r.entity_type = N'property' AND r.entity_id = p.property_id))
                        FROM dbo.Properties p WHERE p.property_id = @id);

        EXEC @rc = sp_invoke_external_rest_endpoint
             @url = @url, @method = N'POST', @credential = @url,
             @payload = @payload, @timeout = 60, @response = @response OUTPUT;

        IF @rc = 0
        BEGIN
            -- The check: a tag is kept only if its phrase is in the stay's own text
            SELECT @dropped += COUNT(*) FROM OPENJSON(@response, '$.result.tags') WITH (phrase NVARCHAR(400))
            WHERE CHARINDEX(phrase, @text) = 0;

            MERGE dbo.StayTags AS t
            USING (SELECT tag, source, phrase, value
                   FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY tag ORDER BY (SELECT NULL)) AS n   -- one row per tag
                         FROM OPENJSON(@response, '$.result.tags')
                              WITH (tag NVARCHAR(40), source NVARCHAR(20), phrase NVARCHAR(400), value INT)
                         WHERE CHARINDEX(phrase, @text) > 0) x
                   WHERE n = 1) AS s
            ON t.property_id = @id AND t.tag = s.tag
            WHEN MATCHED THEN UPDATE SET source = s.source, phrase = s.phrase, value = s.value
            WHEN NOT MATCHED THEN INSERT (property_id, tag, source, phrase, value) VALUES (@id, s.tag, s.source, s.phrase, s.value)
            OUTPUT CONCAT(N'Properties#', @id), inserted.tag, CONCAT(inserted.source, N': "', LEFT(inserted.phrase, 60), N'"') INTO @out;
            SET @n += 1;
        END
        FETCH NEXT FROM stays INTO @id;
    END
    CLOSE stays; DEALLOCATE stays;

    SELECT o.record, CAST(p.name AS NVARCHAR(30)) AS stay, o.tag, o.[from]
    FROM @out o JOIN dbo.Properties p ON p.property_id = CAST(SUBSTRING(o.record, 12, 10) AS INT)
    ORDER BY p.property_id, o.tag;
    PRINT CONCAT(@n, N' stays enriched in ', DATEDIFF(SECOND, @t0, SYSUTCDATETIME()), N' s; ',
                 @dropped, N' tags dropped: phrase not in the text');
END;
GO
CREATE OR ALTER PROCEDURE dbo.usp_EnrichStaysFast
AS
BEGIN
    SET NOCOUNT ON;
    -- A saved run of usp_EnrichStays over every stay (same Lambda, same prompt, same check).
    DECLARE @saved NVARCHAR(MAX) = N'[{"property_id": 4, "tag": "plunge_pool", "source": "description", "phrase": "rooftop plunge pool", "value": null}, {"property_id": 5, "tag": "family_rooms", "source": "description", "phrase": "ideal for families", "value": null}, {"property_id": 5, "tag": "near_beach", "source": "description", "phrase": "one block from the beach", "value": null}, {"property_id": 9, "tag": "family_rooms", "source": "description", "phrase": "family-friendly alpine resort", "value": null}, {"property_id": 11, "tag": "adults_only", "source": "description", "phrase": "Adults-only cave suites", "value": null}, {"property_id": 11, "tag": "plunge_pool", "source": "description", "phrase": "private infinity plunge pools", "value": null}, {"property_id": 11, "tag": "sea_view_terrace", "source": "review", "phrase": "The Oia sunset from our terrace was magical", "value": null}, {"property_id": 12, "tag": "family_rooms", "source": "description", "phrase": "interconnecting family rooms", "value": null}, {"property_id": 13, "tag": "quiet", "source": "review", "phrase": "Deeply relaxing", "value": null}, {"property_id": 14, "tag": "near_beach", "source": "description", "phrase": "near the surf beaches", "value": null}, {"property_id": 14, "tag": "plunge_pool", "source": "description", "phrase": "plunge pools", "value": null}, {"property_id": 15, "tag": "family_rooms", "source": "description", "phrase": "excellent for families", "value": null}, {"property_id": 17, "tag": "calm_swimming", "source": "review", "phrase": "A calm courtyard pool hidden from the medina chaos", "value": null}, {"property_id": 17, "tag": "quiet", "source": "review", "phrase": "A calm courtyard pool hidden from the medina chaos", "value": null}, {"property_id": 19, "tag": "family_rooms", "source": "description", "phrase": "family suites", "value": null}, {"property_id": 24, "tag": "oceanfront_balcony", "source": "description", "phrase": "Luxury beachfront villas with infinity pools facing the Twelve Apostles and Atlantic sunsets", "value": null}, {"property_id": 24, "tag": "sea_view_terrace", "source": "review", "phrase": "Infinity pool facing the Atlantic and sunsets over the Twelve Apostles", "value": null}, {"property_id": 26, "tag": "family_rooms", "source": "description", "phrase": "family rooms", "value": null}, {"property_id": 28, "tag": "family_rooms", "source": "description", "phrase": "Spacious family apartments", "value": null}, {"property_id": 29, "tag": "plunge_pool", "source": "description", "phrase": "garden pool", "value": null}, {"property_id": 29, "tag": "quiet", "source": "description", "phrase": "serene lodge", "value": null}, {"property_id": 30, "tag": "plunge_pool", "source": "description", "phrase": "plunge pool", "value": null}, {"property_id": 31, "tag": "calm_swimming", "source": "description", "phrase": "calm, shallow bay", "value": null}, {"property_id": 31, "tag": "dogs_welcome", "source": "description", "phrase": "Dogs welcome", "value": null}, {"property_id": 31, "tag": "family_rooms", "source": "description", "phrase": "Family suites", "value": null}, {"property_id": 31, "tag": "oceanfront_balcony", "source": "description", "phrase": "oceanfront balcony", "value": null}, {"property_id": 32, "tag": "bedrooms", "source": "description", "phrase": "Two-bedroom villas", "value": 2}, {"property_id": 32, "tag": "dogs_welcome", "source": "description", "phrase": "Dogs welcome", "value": null}, {"property_id": 32, "tag": "near_beach", "source": "description", "phrase": "8-minute walk to a shingle beach", "value": null}, {"property_id": 33, "tag": "adults_only", "source": "description", "phrase": "for adults", "value": null}, {"property_id": 33, "tag": "quiet", "source": "description", "phrase": "quiet clifftop retreat", "value": null}, {"property_id": 33, "tag": "sea_view_terrace", "source": "description", "phrase": "sea-view rooms", "value": null}, {"property_id": 34, "tag": "near_beach", "source": "description", "phrase": "a short walk down to a pebble cove", "value": null}, {"property_id": 34, "tag": "sea_view_terrace", "source": "description", "phrase": "Terraced rooms above the sea", "value": null}, {"property_id": 35, "tag": "dogs_welcome", "source": "description", "phrase": "Dogs welcome", "value": null}, {"property_id": 35, "tag": "near_beach", "source": "description", "phrase": "one street from the Promenade des Anglais and the pebble beach", "value": null}]';
    MERGE dbo.StayTags AS t
    USING (SELECT * FROM OPENJSON(@saved) WITH (property_id INT, tag NVARCHAR(40), source NVARCHAR(20), phrase NVARCHAR(400), value INT)) AS s
    ON t.property_id = s.property_id AND t.tag = s.tag
    WHEN MATCHED THEN UPDATE SET source = s.source, phrase = s.phrase, value = s.value
    WHEN NOT MATCHED THEN INSERT (property_id, tag, source, phrase, value) VALUES (s.property_id, s.tag, s.source, s.phrase, s.value);
    SELECT COUNT(DISTINCT property_id) AS stays, COUNT(*) AS tags FROM dbo.StayTags;
END;
GO
-- Agent Kai reads the tags but never writes them: its login has EXECUTE on the dbo schema for the search
-- procedures, so deny it the two procedures that write dbo.StayTags.
IF USER_ID(N'dbops_kai_agent') IS NOT NULL
BEGIN
    DENY EXECUTE ON OBJECT::dbo.usp_EnrichStays TO dbops_kai_agent;
    DENY EXECUTE ON OBJECT::dbo.usp_EnrichStaysFast TO dbops_kai_agent;
END;
GO
