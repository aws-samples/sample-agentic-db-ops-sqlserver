-- Pattern 4b: the graph search, dbo.usp_RetrieveGraph. Ships with one bug, between the LAB_GRAPH_EDIT markers.
-- SQL Server cannot sign AWS requests, so it calls a private API route (/graph), the same pattern as
-- embeddings. A Lambda in the VPC runs one fixed SPARQL query on Neptune with IAM auth and returns
-- {"rows": [...]}: every destination with a direct flight from
-- @FlightFrom in @Month. Only those near a place that matches @Near get a rank.
-- Usage: sql -i sql/graph_search.sql
USE TravelAI;
GO
SET QUOTED_IDENTIFIER ON;
GO
CREATE OR ALTER PROCEDURE dbo.usp_RetrieveGraph
    @FlightFrom NVARCHAR(100), @Month TINYINT, @Near NVARCHAR(200) = N''
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @url NVARCHAR(4000) =
        (SELECT TOP 1 name FROM sys.database_scoped_credentials WHERE name LIKE N'%/prod/graph');
    DECLARE @payload NVARCHAR(MAX) =
        (SELECT @FlightFrom AS flight_from, @Month AS [month], @Near AS near FOR JSON PATH, WITHOUT_ARRAY_WRAPPER);
    DECLARE @response NVARCHAR(MAX), @rc INT;

    EXEC @rc = sp_invoke_external_rest_endpoint
         @url = @url, @method = N'POST', @credential = @url,
         @payload = @payload, @timeout = 30, @response = @response OUTPUT;

    IF @rc <> 0 THROW 50001, N'Graph call failed: the route did not return 2xx.', 1;

    SELECT destination_id, name, rank, direct_flights, flight_record, near, walk_m, place_record
    -- LAB_GRAPH_EDIT_START
    FROM OPENJSON(@response, '$.result.rows')
    -- LAB_GRAPH_EDIT_END
         WITH (destination_id INT, name NVARCHAR(14), rank SMALLINT, direct_flights SMALLINT,
               flight_record NVARCHAR(16), near NVARCHAR(36), walk_m SMALLINT, place_record NVARCHAR(12))
    ORDER BY CASE WHEN rank IS NULL THEN 1 ELSE 0 END, rank, name;
END;
GO
