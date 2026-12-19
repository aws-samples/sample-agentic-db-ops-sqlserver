-- Vectors 101: what an embedding is, and how distance measures meaning.
-- Usage: sql -i sql/vectors_101.sql
SET NOCOUNT ON;
USE TravelAI;
GO

PRINT '1. One destination and the first few of its 1024 numbers';
SELECT TOP 1 name,
       LEFT(CAST(description_vector AS NVARCHAR(MAX)), 70) + ' ...' AS embedding_starts_with
FROM Destinations WHERE name = N'Bali';
GO

PRINT '2. Distance between phrases: 0 means the same meaning; larger means less alike';
DECLARE @beach   VECTOR(1024) = AI_GENERATE_EMBEDDINGS(N'beach holiday' USE MODEL bedrock_embed);
DECLARE @seaside VECTOR(1024) = AI_GENERATE_EMBEDDINGS(N'seaside vacation by the ocean' USE MODEL bedrock_embed);
DECLARE @ski     VECTOR(1024) = AI_GENERATE_EMBEDDINGS(N'ski trip in the Alps' USE MODEL bedrock_embed);
SELECT CAST(VECTOR_DISTANCE('cosine', @beach, @seaside) AS DECIMAL(5,3)) AS beach_vs_seaside,
       CAST(VECTOR_DISTANCE('cosine', @beach, @ski)     AS DECIMAL(5,3)) AS beach_vs_ski;
GO

PRINT '3. Semantic search: the closest destinations to a request, by meaning';
EXEC dbo.usp_RetrieveVector @QueryText = N'relaxing tropical escape', @TopK = 3;
EXEC dbo.usp_RetrieveVector @QueryText = N'snowy mountains and skiing', @TopK = 3;
GO

PRINT '4. Bob''s request, by meaning';
EXEC dbo.usp_RetrieveVector @QueryText = N'Beach trip in Santorni for my family in July, flying from London. Kids love being in the water, and we need a rental car for our gear.', @TopK = 5;
GO
