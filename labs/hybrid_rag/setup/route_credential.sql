-- Let SQL Server call one private API route (/graph or /enrich). Run once per route after its deploy script:
--   sql -v ROUTE_URL="<url>" API_ID="<api id>" -i setup/route_credential.sql
-- The header only names the private API; access is limited to the VPC by the API's resource policy.
USE TravelAI;
GO
IF NOT EXISTS (SELECT 1 FROM sys.database_scoped_credentials WHERE name = N'$(ROUTE_URL)')
    CREATE DATABASE SCOPED CREDENTIAL [$(ROUTE_URL)]
    WITH IDENTITY = 'HTTPEndpointHeaders', SECRET = '{"x-apigw-api-id":"$(API_ID)"}';
GO
SELECT name FROM sys.database_scoped_credentials WHERE name LIKE N'%/prod/%';
GO
