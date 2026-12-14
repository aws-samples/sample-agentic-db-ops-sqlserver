-- Pattern 4b: one searchable text per stay, from three signals.
--   enriched_description = host description + guest reviews + cited tags, as words
-- Full-text search then reads it too: usp_RetrieveHybrid searches every indexed column of dbo.Properties.
-- The original description is not changed.
-- Usage: sql -i sql/enrich_rebuild_index.sql
USE TravelAI;
GO
SET QUOTED_IDENTIFIER ON;
GO
IF COL_LENGTH('dbo.Properties', 'enriched_description') IS NULL
    ALTER TABLE dbo.Properties ADD enriched_description NVARCHAR(4000) NULL;
GO
UPDATE p SET enriched_description = CONCAT_WS(N' | ', p.description,
        (SELECT STRING_AGG(CAST(r.body AS NVARCHAR(MAX)), N' | ') FROM dbo.Reviews r
         WHERE r.entity_type = N'property' AND r.entity_id = p.property_id),
        (SELECT STRING_AGG(CONCAT(REPLACE(t.tag, N'_', N' '), N' (', t.phrase, N')'), N', ') FROM dbo.StayTags t
         WHERE t.property_id = p.property_id))
FROM dbo.Properties p;
GO
IF NOT EXISTS (SELECT 1 FROM sys.fulltext_index_columns ic JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
               WHERE ic.object_id = OBJECT_ID('dbo.Properties') AND c.name = 'enriched_description')
    ALTER FULLTEXT INDEX ON dbo.Properties ADD (enriched_description);
GO
-- Adding the column starts a full population of the index. Wait for it (a few seconds for 35 stays).
DECLARE @i INT = 0;
WHILE FULLTEXTCATALOGPROPERTY('TravelFTCatalog', 'PopulateStatus') <> 0 AND @i < 60
BEGIN WAITFOR DELAY '00:00:01'; SET @i += 1; END;
SELECT CONCAT('Properties#', property_id) AS record, LEFT(enriched_description, 110) AS enriched_description
FROM dbo.Properties WHERE property_id IN (5, 11) ORDER BY property_id;
GO
