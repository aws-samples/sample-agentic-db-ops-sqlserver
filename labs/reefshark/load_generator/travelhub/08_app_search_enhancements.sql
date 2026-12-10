-- =============================================================================
-- 08_app_search_enhancements.sql
-- Adds the columns + upgraded app-search stored procedures that let the Atlas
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
-- Route search: find a city pair's flights by date without scanning every flight
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_Flights_Route' AND object_id = OBJECT_ID('dbo.Flights'))
    CREATE NONCLUSTERED INDEX IX_Flights_Route ON dbo.Flights (OriginCity, DestCity, DepartDate)
    INCLUDE (Airline, FlightNumber, Origin, Destination, DepartTime, ArriveTime, DurationMinutes,
             Price, SeatsAvailable, Aircraft, CabinClass);
GO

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
    -- No date: flights from today on, not ones that already left
    IF @DepartDate IS NULL SET @DepartDate = CAST(GETDATE() AS DATE);
    DECLARE @o NVARCHAR(200) = LOWER(LTRIM(RTRIM(ISNULL(@Origin, N''))));
    DECLARE @d NVARCHAR(200) = LOWER(LTRIM(RTRIM(ISNULL(@Destination, N''))));

    -- The places flights serve: one row per city with its country and main airport
    -- (IATA code; Kyoto uses Osaka Kansai, Machu Picchu uses Cusco)
    DECLARE @airports TABLE (City NVARCHAR(200) PRIMARY KEY, Code CHAR(3));
    INSERT INTO @airports VALUES
    (N'Amsterdam','AMS'),(N'Bali','DPS'),(N'Bangkok','BKK'),(N'Barcelona','BCN'),(N'Cancun','CUN'),
    (N'Cape Town','CPT'),(N'Costa Rica','SJO'),(N'Dubai','DXB'),(N'Fiji','NAN'),(N'Hawaii','HNL'),
    (N'Istanbul','IST'),(N'Kyoto','KIX'),(N'Lisbon','LIS'),(N'London','LHR'),(N'Machu Picchu','CUZ'),
    (N'Maldives','MLE'),(N'Marrakech','RAK'),(N'New York','JFK'),(N'Paris','CDG'),(N'Phuket','HKT'),
    (N'Prague','PRG'),(N'Queenstown','ZQN'),(N'Reykjavik','KEF'),(N'Rio de Janeiro','GIG'),(N'Rome','FCO'),
    (N'Santorini','JTR'),(N'Singapore','SIN'),(N'Sydney','SYD'),(N'Tokyo','HND'),(N'Zanzibar','ZNZ');
    -- Other airports that serve the same city, so "EWR" or "LGW" finds it too
    DECLARE @alsoServes TABLE (Code CHAR(3) PRIMARY KEY, City NVARCHAR(200));
    INSERT INTO @alsoServes VALUES
    ('EWR',N'New York'),('LGA',N'New York'),('LGW',N'London'),('STN',N'London'),('LTN',N'London'),
    ('LCY',N'London'),('ORY',N'Paris'),('BVA',N'Paris'),('NRT',N'Tokyo'),('ITM',N'Kyoto'),
    ('DMK',N'Bangkok'),('SAW',N'Istanbul'),('CIA',N'Rome'),('DWC',N'Dubai'),('SDU',N'Rio de Janeiro'),
    ('EIN',N'Amsterdam'),('GRO',N'Barcelona'),('XSP',N'Singapore'),('OGG',N'Hawaii'),('KOA',N'Hawaii');
    DECLARE @places TABLE (City NVARCHAR(200) PRIMARY KEY, Country NVARCHAR(200), Code CHAR(3));
    INSERT INTO @places
    SELECT d.DisplayName, MAX(d.Country), MAX(a.Code)
    FROM dbo.Destinations d LEFT JOIN @airports a ON a.City = d.DisplayName
    WHERE d.DisplayName IS NOT NULL GROUP BY d.DisplayName;

    -- Turn what the traveler typed into cities: an airport code ("lhr"), the start of a city name ("new y",
    -- not "uk" inside "Phuket"), the country ("japan" -> Tokyo, Kyoto), or a near-miss
    -- spelling ("sydny", Jaro-Winkler 90+). An empty side means any city.
    DECLARE @from TABLE (City NVARCHAR(200) PRIMARY KEY, Code CHAR(3));
    DECLARE @to   TABLE (City NVARCHAR(200) PRIMARY KEY, Code CHAR(3));
    INSERT INTO @from SELECT City, Code FROM @places
    WHERE @o = N'' OR LOWER(Code) = @o OR City IN (SELECT City FROM @alsoServes WHERE LOWER(Code) = @o) OR LOWER(City) LIKE @o + N'%' OR LOWER(City) LIKE N'% ' + @o + N'%' OR LOWER(Country) = @o
          OR (LEN(@o) >= 4 AND (JARO_WINKLER_SIMILARITY(@o, LOWER(City)) >= 90
                                OR JARO_WINKLER_SIMILARITY(@o, LOWER(Country)) >= 90));
    INSERT INTO @to SELECT City, Code FROM @places
    WHERE @d = N'' OR LOWER(Code) = @d OR City IN (SELECT City FROM @alsoServes WHERE LOWER(Code) = @d) OR LOWER(City) LIKE @d + N'%' OR LOWER(City) LIKE N'% ' + @d + N'%' OR LOWER(Country) = @d
          OR (LEN(@d) >= 4 AND (JARO_WINKLER_SIMILARITY(@d, LOWER(City)) >= 90
                                OR JARO_WINKLER_SIMILARITY(@d, LOWER(Country)) >= 90));

    SELECT TOP (@TopK)
        f.FlightID, f.Airline, f.FlightNumber, f.OriginCity, f.DestCity, f.Origin, f.Destination,
        CONVERT(varchar(10), f.DepartDate, 23) AS DepartDate,
        CONVERT(varchar(5),  f.DepartTime, 108) AS DepartTime,
        CONVERT(varchar(5),  f.ArriveTime, 108) AS ArriveTime,
        f.DurationMinutes, f.Price, f.SeatsAvailable, f.Aircraft, f.CabinClass,
        fo.Code AS OriginAirport, tt.Code AS DestAirport
    -- One index seek (IX_Flights_Route) per city pair
    FROM @from fo
    CROSS JOIN @to tt
    JOIN dbo.Flights f ON f.OriginCity = fo.City AND f.DestCity = tt.City
    WHERE fo.City <> tt.City
      AND f.DepartDate >= @DepartDate
      AND (LTRIM(RTRIM(@CabinClass)) = N'' OR f.CabinClass = @CabinClass)
      AND f.SeatsAvailable >= @Passengers
    ORDER BY f.DepartDate ASC, f.Price ASC
    OPTION (RECOMPILE);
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
