-- Run at boot by setup_travelai.sh, so the Atlas chat and Search history work before Pattern 4.
-- The same table sql/seed_bob_trip.sql creates (step 6): empty, nothing seeded. Safe to run again.
USE TravelAI;
GO
IF OBJECT_ID('dbo.SearchRequests') IS NULL
    CREATE TABLE dbo.SearchRequests (
        request_id INT IDENTITY(1,1) CONSTRAINT PK_SearchRequests PRIMARY KEY,
        request    JSON NOT NULL,
        created_at DATETIME2 NOT NULL CONSTRAINT DF_SearchRequests_created DEFAULT SYSUTCDATETIME(),
        traveler_id NVARCHAR(128) NULL
    );
GO
IF COL_LENGTH('dbo.SearchRequests', 'traveler_id') IS NULL
    ALTER TABLE dbo.SearchRequests ADD traveler_id NVARCHAR(128) NULL;
GO
-- The Atlas chat saves the request a traveler agrees as Kai's login: INSERT here, nothing else
IF DATABASE_PRINCIPAL_ID(N'dbops_kai_agent') IS NOT NULL
    GRANT INSERT ON OBJECT::dbo.SearchRequests TO [dbops_kai_agent];
GO
