-- =============================================================================
-- 08_app_search_enhancements.sql
-- Adds the columns + upgraded app-search stored procedures that let the ReefShark
-- main page wire up the remaining UI controls with REAL data:
--   * Flights : cabin class (Economy/Business/First) + passenger-count availability
--   * Hotels  : room / guest capacity
--
-- Plain TEXT SEARCH only (no semantic / no TravelAI). Additive + idempotent:
-- only ADDs nullable columns, backfills them, and CREATE OR ALTERs the
-- usp_App_Search* procedures. Safe to re-run. Does NOT touch the benchmark
-- sp_* anti-pattern procedures.
-- =============================================================================
USE TravelHub;
GO
SET NOCOUNT ON;
GO

-- ---------------------------------------------------------------------------
-- 1. Schema additions (guarded / idempotent)
-- ---------------------------------------------------------------------------
IF COL_LENGTH('dbo.Flights','CabinClass') IS NULL
    ALTER TABLE dbo.Flights ADD CabinClass NVARCHAR(20) NULL;
GO
IF COL_LENGTH('dbo.Hotels','MaxGuests') IS NULL
    ALTER TABLE dbo.Hotels ADD MaxGuests INT NULL;
GO
IF COL_LENGTH('dbo.Hotels','RoomsAvailable') IS NULL
    ALTER TABLE dbo.Hotels ADD RoomsAvailable INT NULL;
GO

-- ---------------------------------------------------------------------------
-- 2. Backfill (deterministic, based on existing keys so re-runs are stable)
-- ---------------------------------------------------------------------------
-- Cabin class: derive a spread from FlightID so each route has a mix.
UPDATE dbo.Flights
SET CabinClass = CASE (FlightID % 10)
        WHEN 0 THEN N'First'
        WHEN 1 THEN N'Business'
        WHEN 2 THEN N'Business'
        ELSE N'Economy'
    END
WHERE CabinClass IS NULL;
GO

-- Hotels: capacity from star rating + TotalRooms so filters are meaningful.
UPDATE dbo.Hotels
SET MaxGuests = CASE
        WHEN StarRating >= 5 THEN 6
        WHEN StarRating = 4 THEN 4
        ELSE 2
    END
WHERE MaxGuests IS NULL;
GO

UPDATE dbo.Hotels
SET RoomsAvailable = CASE
        WHEN TotalRooms IS NULL THEN 20
        WHEN TotalRooms > 200 THEN 200
        ELSE TotalRooms
    END
WHERE RoomsAvailable IS NULL;
GO

-- ---------------------------------------------------------------------------
-- 3. Upgraded procedures (superset params; all optional -> backward compatible)
-- ---------------------------------------------------------------------------

-- Flights: origin/destination text + optional date + cabin class + passengers.
CREATE OR ALTER PROCEDURE dbo.usp_App_SearchFlights
    @Origin      NVARCHAR(200) = N'',
    @Destination NVARCHAR(200) = N'',
    @DepartDate  DATE          = NULL,
    @CabinClass  NVARCHAR(20)  = N'',
    @Passengers  INT           = 1,
    @TopK        INT           = 8
AS
BEGIN
    SET NOCOUNT ON;
    IF @Passengers IS NULL OR @Passengers < 1 SET @Passengers = 1;
    SELECT TOP (@TopK)
        Airline, FlightNumber, OriginCity, DestCity, Origin, Destination,
        CONVERT(varchar(10), DepartDate, 23) AS DepartDate,
        CONVERT(varchar(5),  DepartTime, 108) AS DepartTime,
        CONVERT(varchar(5),  ArriveTime, 108) AS ArriveTime,
        DurationMinutes, Price, SeatsAvailable, Aircraft, CabinClass
    FROM dbo.Flights
    WHERE (LTRIM(RTRIM(@Origin)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(@Origin, '-', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (OriginCity LIKE '%' + s.value + '%' OR Origin LIKE '%' + s.value + '%')))
      AND (LTRIM(RTRIM(@Destination)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(@Destination, '-', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (DestCity LIKE '%' + s.value + '%' OR Destination LIKE '%' + s.value + '%')))
      AND (@DepartDate IS NULL OR DepartDate >= @DepartDate)
      AND (LTRIM(RTRIM(@CabinClass)) = N'' OR CabinClass = @CabinClass)
      AND (SeatsAvailable >= @Passengers)
    ORDER BY DepartDate ASC, Price ASC;
END
GO

-- Hotels: text search + room / guest capacity.
CREATE OR ALTER PROCEDURE dbo.usp_App_SearchHotels
    @Search NVARCHAR(400) = N'',
    @Rooms  INT           = 1,
    @Guests INT           = 1,
    @TopK   INT           = 8
AS
BEGIN
    SET NOCOUNT ON;
    IF @Rooms  IS NULL OR @Rooms  < 1 SET @Rooms  = 1;
    IF @Guests IS NULL OR @Guests < 1 SET @Guests = 1;
    DECLARE @GuestsPerRoom INT = CEILING(@Guests * 1.0 / @Rooms);
    SELECT TOP (@TopK)
        h.HotelName, h.City, d.Country, h.StarRating, h.PricePerNight,
        h.ReviewScore, h.Amenities, h.MaxGuests, h.RoomsAvailable
    FROM dbo.Hotels h
    JOIN dbo.Destinations d ON h.DestinationID = d.DestinationID
    WHERE (LTRIM(RTRIM(@Search)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(REPLACE(@Search, '-', ' '), ',', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (h.City LIKE '%' + s.value + '%'
                   OR h.HotelName LIKE '%' + s.value + '%'
                   OR ISNULL(h.Amenities, '') LIKE '%' + s.value + '%'
                   OR d.Country LIKE '%' + s.value + '%')))
      AND (h.MaxGuests IS NULL OR h.MaxGuests >= @GuestsPerRoom)
      AND (h.RoomsAvailable IS NULL OR h.RoomsAvailable >= @Rooms)
    ORDER BY h.ReviewScore DESC, h.PricePerNight ASC;
END
GO

PRINT 'App search enhancements (cabin class, passengers, rooms/guests) applied.';
GO
