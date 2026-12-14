-- Pattern 4b: undo what the lab adds, so it can be run again: saved requests and enrichment.
USE TravelAI;
GO
IF OBJECT_ID('dbo.SearchRequests') IS NOT NULL TRUNCATE TABLE dbo.SearchRequests;
IF OBJECT_ID('dbo.StayTags') IS NOT NULL DELETE dbo.StayTags;
IF OBJECT_ID('dbo.FlightDelays') IS NOT NULL TRUNCATE TABLE dbo.FlightDelays;
GO
IF EXISTS (SELECT 1 FROM sys.fulltext_index_columns ic JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
           WHERE ic.object_id = OBJECT_ID('dbo.Properties') AND c.name = 'enriched_description')
    ALTER FULLTEXT INDEX ON dbo.Properties DROP (enriched_description);
GO
IF COL_LENGTH('dbo.Properties', 'enriched_description') IS NOT NULL
    ALTER TABLE dbo.Properties DROP COLUMN enriched_description;
GO
