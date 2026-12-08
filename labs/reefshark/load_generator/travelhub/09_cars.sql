-- =============================================================================
-- 09_cars.sql
-- Adds rental Cars to TravelHub so the ReefShark app can offer the full set of
-- trip components (Flights, Hotels, Activities, Cars). Plain TEXT SEARCH; no
-- semantic / no TravelAI. Additive + idempotent: safe to re-run.
-- =============================================================================
USE TravelHub;
GO
SET NOCOUNT ON;
GO

-- ---------------------------------------------------------------------------
-- 1. Cars table (one fleet of vehicles per real city).
-- ---------------------------------------------------------------------------
IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'Cars')
CREATE TABLE dbo.Cars (
    CarID         INT IDENTITY(1,1) PRIMARY KEY,
    DestinationID INT NOT NULL,
    City          NVARCHAR(120) NULL,
    Company       NVARCHAR(60)  NOT NULL,
    CarType       NVARCHAR(40)  NOT NULL,   -- Economy | Compact | SUV | Luxury | Van
    Model         NVARCHAR(80)  NULL,
    Seats         INT           NOT NULL DEFAULT 5,
    Transmission  NVARCHAR(20)  NOT NULL DEFAULT 'Automatic',
    PricePerDay   DECIMAL(10,2) NOT NULL,
    Available     BIT           NOT NULL DEFAULT 1,
    FOREIGN KEY (DestinationID) REFERENCES dbo.Destinations(DestinationID)
);
GO

-- ---------------------------------------------------------------------------
-- 2. Seed: 5 vehicle classes for each distinct display city (idempotent).
-- ---------------------------------------------------------------------------
IF NOT EXISTS (SELECT 1 FROM dbo.Cars)
BEGIN
    ;WITH cities AS (
        SELECT DestinationID, DisplayName,
               ROW_NUMBER() OVER (PARTITION BY DisplayName ORDER BY PopularityScore DESC) AS rn
        FROM dbo.Destinations
        WHERE DisplayName IS NOT NULL
    ),
    classes AS (
        SELECT * FROM (VALUES
            (N'Economy', N'Toyota Yaris',      4, N'Manual',    32.0),
            (N'Compact', N'Volkswagen Golf',   5, N'Automatic', 45.0),
            (N'SUV',     N'Toyota RAV4',        5, N'Automatic', 72.0),
            (N'Luxury',  N'BMW 5 Series',       5, N'Automatic', 129.0),
            (N'Van',     N'Mercedes Vito',      8, N'Automatic', 98.0)
        ) v(CarType, Model, Seats, Transmission, BasePrice)
    ),
    companies AS (
        SELECT * FROM (VALUES (N'Hertz'),(N'Avis'),(N'Enterprise'),(N'Sixt'),(N'Budget')) c(Company)
    )
    INSERT INTO dbo.Cars (DestinationID, City, Company, CarType, Model, Seats, Transmission, PricePerDay, Available)
    SELECT ci.DestinationID, ci.DisplayName,
           co.Company, cl.CarType, cl.Model, cl.Seats, cl.Transmission,
           CAST(cl.BasePrice * (0.9 + (ABS(CHECKSUM(ci.DisplayName + co.Company)) % 30) / 100.0) AS DECIMAL(10,2)),
           1
    FROM cities ci
    CROSS JOIN classes cl
    JOIN companies co ON co.Company = (
        SELECT TOP 1 Company FROM companies
        ORDER BY ABS(CHECKSUM(ci.DisplayName + cl.CarType)) )
    WHERE ci.rn = 1;
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_Cars_City' AND object_id = OBJECT_ID('dbo.Cars'))
    CREATE INDEX IX_Cars_City ON dbo.Cars(City);
GO

-- ---------------------------------------------------------------------------
-- 3. Search proc: by city text + optional type/seats.
-- ---------------------------------------------------------------------------
CREATE OR ALTER PROCEDURE dbo.usp_App_SearchCars
    @Search   NVARCHAR(400) = N'',
    @CarType  NVARCHAR(40)  = N'',
    @Seats    INT           = 1,
    @TopK     INT           = 8
AS
BEGIN
    SET NOCOUNT ON;
    IF @Seats IS NULL OR @Seats < 1 SET @Seats = 1;
    SELECT TOP (@TopK)
        c.Company, c.CarType, c.Model, c.Seats, c.Transmission, c.PricePerDay, c.City, d.Country
    FROM dbo.Cars c
    JOIN dbo.Destinations d ON c.DestinationID = d.DestinationID
    WHERE c.Available = 1
      AND (LTRIM(RTRIM(@Search)) = N'' OR EXISTS (
            SELECT 1 FROM STRING_SPLIT(REPLACE(REPLACE(@Search, '-', ' '), ',', ' '), ' ') s
            WHERE LEN(s.value) >= 1
              AND (c.City LIKE '%' + s.value + '%'
                   OR c.Company LIKE '%' + s.value + '%'
                   OR c.CarType LIKE '%' + s.value + '%'
                   OR d.Country LIKE '%' + s.value + '%')))
      AND (LTRIM(RTRIM(@CarType)) = N'' OR c.CarType = @CarType)
      AND (c.Seats >= @Seats)
    ORDER BY c.PricePerDay ASC;
END
GO

PRINT 'Cars table, seed data, and usp_App_SearchCars created.';
GO
