-- =============================================================================
-- FareSearch API: seat inventory schema, data, and baseline stored procedures
-- Database: TravelHub
--
-- Creates the objects behind the three FareSearch demo scenarios:
--   dbo.FlightSchedule      36,000 rows  (1,200 flight numbers x 30 days)
--   dbo.SeatInventory    ~6,192,000 rows (172 seats per departure)
--   IX_SeatInventory_Flight_Departure  (FlightNumber, DepartureTime)
--   dbo.usp_GetSeatMap, dbo.usp_FindSeatsByFlight, dbo.usp_HoldSeat (good versions)
--   dbo.FareSearchReleaseLog  (which release of each procedure is live)
--
-- Releases that regress or fix the procedures are shipped from the ReefShark
-- console as SQL Server Agent jobs (backend/faresearch.py).
--
-- Idempotent: skips the data load when dbo.SeatInventory already has rows.
-- Run with run_sql_file.py, which splits batches on the batch separator, so this
-- file avoids that word inside identifiers.
-- =============================================================================
USE TravelHub;
GO

IF OBJECT_ID('dbo.FlightSchedule', 'U') IS NULL
CREATE TABLE dbo.FlightSchedule (
    FlightScheduleID INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_FlightSchedule PRIMARY KEY CLUSTERED,
    FlightNumber     VARCHAR(8)   NOT NULL,
    DepartureTime    DATETIME2(0) NOT NULL,
    Origin           CHAR(3)      NOT NULL,
    Destination      CHAR(3)      NOT NULL
);
GO

IF OBJECT_ID('dbo.SeatInventory', 'U') IS NULL
CREATE TABLE dbo.SeatInventory (
    SeatInventoryID BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_SeatInventory PRIMARY KEY CLUSTERED,
    FlightNumber    VARCHAR(8)    NOT NULL,
    DepartureTime   DATETIME2(0)  NOT NULL,
    SeatNumber      VARCHAR(4)    NOT NULL,
    CabinClass      VARCHAR(10)   NOT NULL,
    FareClass       CHAR(1)       NOT NULL,
    Price           DECIMAL(10,2) NOT NULL,
    Status          VARCHAR(10)   NOT NULL CONSTRAINT DF_SeatInventory_Status DEFAULT 'Available'
);
GO

IF OBJECT_ID('dbo.FareSearchReleaseLog', 'U') IS NULL
CREATE TABLE dbo.FareSearchReleaseLog (
    LogID     INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_FareSearchReleaseLog PRIMARY KEY,
    ProcName  SYSNAME      NOT NULL,
    Version   VARCHAR(16)  NOT NULL,
    Ticket    VARCHAR(16)  NULL,
    Kind      VARCHAR(12)  NOT NULL,  -- baseline | regression | fix
    AppliedAt DATETIME2(0) NOT NULL CONSTRAINT DF_FareSearchReleaseLog_AppliedAt DEFAULT SYSUTCDATETIME()
);
GO

-- ---------------------------------------------------------------------------
-- Flight schedule: RA1000..RA2199, one departure per flight per day, 30 days
-- ---------------------------------------------------------------------------
IF NOT EXISTS (SELECT 1 FROM dbo.FlightSchedule)
BEGIN
    DECLARE @base DATE = CAST(SYSUTCDATETIME() AS DATE);
    ;WITH n AS (
        SELECT TOP (1200) ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) - 1 AS i
        FROM sys.all_objects a CROSS JOIN sys.all_objects b
    ), d AS (
        SELECT TOP (30) ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) - 1 AS day_offset
        FROM sys.all_objects
    ), airports AS (
        SELECT * FROM (VALUES (0,'JFK'),(1,'LAX'),(2,'ORD'),(3,'ATL'),(4,'DFW'),(5,'SFO'),
                              (6,'SEA'),(7,'MIA'),(8,'BOS'),(9,'DEN'),(10,'LHR'),(11,'CDG')) v(k, code)
    )
    INSERT INTO dbo.FlightSchedule (FlightNumber, DepartureTime, Origin, Destination)
    SELECT 'RA' + CAST(1000 + n.i AS VARCHAR(4)),
           DATEADD(MINUTE, 360 + (n.i % 64) * 15, CAST(DATEADD(DAY, d.day_offset, @base) AS DATETIME2(0))),
           o.code, x.code
    FROM n CROSS JOIN d
    JOIN airports o ON o.k = n.i % 12
    JOIN airports x ON x.k = (n.i % 12 + 1 + (n.i / 12) % 11) % 12;  -- offset 1..11, never the origin
    PRINT 'FlightSchedule loaded: ' + CAST(@@ROWCOUNT AS VARCHAR(12)) + ' rows';
END
ELSE
    PRINT 'FlightSchedule already loaded. Skipping.';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_FlightSchedule_Route' AND object_id = OBJECT_ID('dbo.FlightSchedule'))
    CREATE NONCLUSTERED INDEX IX_FlightSchedule_Route
        ON dbo.FlightSchedule (Origin, Destination, DepartureTime) INCLUDE (FlightNumber);
GO

-- ---------------------------------------------------------------------------
-- Seat inventory: 43 rows x seats A-D = 172 seats per departure (~6.2M rows).
-- Loaded one departure day at a time to keep each transaction small.
-- ---------------------------------------------------------------------------
IF NOT EXISTS (SELECT 1 FROM dbo.SeatInventory)
BEGIN
    DECLARE @day DATE, @last DATE, @rows BIGINT = 0;
    SELECT @day = MIN(CAST(DepartureTime AS DATE)), @last = MAX(CAST(DepartureTime AS DATE)) FROM dbo.FlightSchedule;
    WHILE @day <= @last
    BEGIN
        ;WITH seat_rows AS (
            SELECT TOP (43) ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) AS r FROM sys.all_objects
        ), letters AS (
            SELECT * FROM (VALUES ('A'),('B'),('C'),('D')) v(l)
        )
        INSERT INTO dbo.SeatInventory WITH (TABLOCK)
               (FlightNumber, DepartureTime, SeatNumber, CabinClass, FareClass, Price, Status)
        SELECT f.FlightNumber, f.DepartureTime,
               CAST(s.r AS VARCHAR(2)) + l.l,
               CASE WHEN s.r <= 4 THEN 'First' WHEN s.r <= 10 THEN 'Business' ELSE 'Economy' END,
               CASE WHEN s.r <= 4 THEN 'F' WHEN s.r <= 10 THEN 'J' ELSE 'Y' END,
               CAST(CASE WHEN s.r <= 4 THEN 1800 WHEN s.r <= 10 THEN 900 ELSE 180 END
                    + ABS(CHECKSUM(f.FlightScheduleID, s.r, l.l)) % 120 AS DECIMAL(10,2)),
               CASE WHEN ABS(CHECKSUM(f.FlightScheduleID * 7, s.r, l.l)) % 10 < 7 THEN 'Available' ELSE 'Sold' END
        FROM dbo.FlightSchedule f
        CROSS JOIN seat_rows s CROSS JOIN letters l
        WHERE f.DepartureTime >= @day AND f.DepartureTime < DATEADD(DAY, 1, @day);
        SET @rows += @@ROWCOUNT;
        SET @day = DATEADD(DAY, 1, @day);
    END
    PRINT 'SeatInventory loaded: ' + CAST(@rows AS VARCHAR(20)) + ' rows';
END
ELSE
    PRINT 'SeatInventory already loaded. Skipping.';
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_SeatInventory_Flight_Departure' AND object_id = OBJECT_ID('dbo.SeatInventory'))
    CREATE NONCLUSTERED INDEX IX_SeatInventory_Flight_Departure
        ON dbo.SeatInventory (FlightNumber, DepartureTime)
        INCLUDE (SeatNumber, CabinClass, FareClass, Price, Status);
GO

-- ---------------------------------------------------------------------------
-- Baseline (good) procedures. The console ships regressions and fixes later.
-- ---------------------------------------------------------------------------
CREATE OR ALTER PROCEDURE dbo.usp_GetSeatMap
    @FlightNumber VARCHAR(8), @DepartureDate DATE
AS
BEGIN
    SET NOCOUNT ON;
    -- Baseline: the column collation is case-insensitive, so '=' matches 'ra1042'.
    SELECT s.SeatNumber, s.CabinClass, s.FareClass, s.Price, s.Status
    FROM dbo.SeatInventory AS s
    WHERE s.FlightNumber = @FlightNumber
      AND s.DepartureTime >= @DepartureDate
      AND s.DepartureTime <  DATEADD(DAY, 1, @DepartureDate)
      AND s.Status = 'Available'
    ORDER BY s.CabinClass, s.SeatNumber;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_FindSeatsByFlight
    @Flight VARCHAR(8), @DepartureDate DATE
AS
BEGIN
    SET NOCOUNT ON;
    -- Baseline: exact flight number only (for example RA1042).
    SELECT TOP (60) s.FlightNumber, s.SeatNumber, s.CabinClass, s.FareClass, s.Price
    FROM dbo.SeatInventory AS s
    WHERE s.FlightNumber = @Flight
      AND s.DepartureTime >= @DepartureDate
      AND s.DepartureTime <  DATEADD(DAY, 1, @DepartureDate)
      AND s.Status = 'Available'
    ORDER BY s.Price;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_HoldSeat
    @FlightNumber VARCHAR(8), @DepartureTime DATETIME2(0), @SeatNumber VARCHAR(4)
AS
BEGIN
    SET NOCOUNT ON;
    UPDATE dbo.SeatInventory SET Status = 'Held'
    WHERE FlightNumber = @FlightNumber
      AND DepartureTime = @DepartureTime
      AND SeatNumber = @SeatNumber
      AND Status = 'Available';
    SELECT @@ROWCOUNT AS SeatsHeld;
END;
GO

IF NOT EXISTS (SELECT 1 FROM dbo.FareSearchReleaseLog)
    INSERT INTO dbo.FareSearchReleaseLog (ProcName, Version, Ticket, Kind) VALUES
        ('usp_GetSeatMap', '4.11', NULL, 'baseline'),
        ('usp_FindSeatsByFlight', '4.11', NULL, 'baseline'),
        ('usp_HoldSeat', '4.11', NULL, 'baseline');
GO

ALTER DATABASE TravelHub SET QUERY_STORE = ON;
GO

PRINT 'FareSearch objects ready.';
GO
