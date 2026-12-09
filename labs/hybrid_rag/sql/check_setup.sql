-- Lab 3: check that the workshop stack prepared SQL Server for this lab.
-- Usage: sql -i sql/check_setup.sql
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;
GO
USE TravelAI;
GO
SELECT component, found, expected
FROM (VALUES
  (1, 'External REST endpoint enabled',
      (SELECT CAST(value_in_use AS varchar(20)) FROM sys.configurations WHERE name = 'external rest endpoint enabled'), '1'),
  (2, 'Destinations',
      (SELECT CAST(COUNT(*) AS varchar(20)) FROM dbo.Destinations), '18'),
  (3, 'Destinations with a vector',
      (SELECT CAST(COUNT(*) AS varchar(20)) FROM dbo.Destinations WHERE description_vector IS NOT NULL), '18'),
  (4, 'Document chunks with a vector',
      (SELECT CAST(COUNT(*) AS varchar(20)) FROM dbo.DocumentChunks WHERE content_vector IS NOT NULL), '117'),
  (5, 'Embedding model',
      (SELECT TOP 1 name FROM sys.external_models WHERE name = 'bedrock_embed'), 'bedrock_embed'),
  (6, 'Vector index',
      (SELECT TOP 1 name FROM sys.indexes WHERE name = 'IX_Destinations_Vector'), 'IX_Destinations_Vector'),
  (7, 'Lab 3 retrievers',
      (SELECT CAST(COUNT(*) AS varchar(20)) FROM sys.procedures WHERE name LIKE 'usp_Retrieve%'), '3')
) AS c(n, component, found, expected)
ORDER BY n;
GO
