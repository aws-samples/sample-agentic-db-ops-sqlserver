-- Pattern 4b: the data behind Bob's July beach trip. Safe to run more than once.
--   1. Five European beach destinations, with embeddings made in SQL Server (bedrock_embed).
--   2. A bedrooms column on Properties: empty for the original stays, filled for the new ones.
--   3. One or more stays for each new destination, written the way hosts write.
--   4. dbo.Places: places near a stay, such as a dog-friendly beach bar.
--   5. TravelHub: direct July flights from London to Mallorca and Crete.
-- Usage: sql -i sql/seed_bob_trip.sql
SET QUOTED_IDENTIFIER ON;
SET NOCOUNT ON;
GO
USE TravelAI;
GO

-- 1. Destinations ---------------------------------------------------------------
-- A table with a DiskANN vector index is read-only on this build, so drop the index, add rows, rebuild it.
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_Destinations_Vector')
    DROP INDEX IX_Destinations_Vector ON dbo.Destinations;
GO
MERGE dbo.Destinations AS t
USING (VALUES
  (N'Mallorca', 'ES', N'Balearic Islands', N'summer',
   N'A Mediterranean island of turquoise coves with calm, shallow water, sandy beaches, pine-backed bays and old stone villages.'),
  (N'Crete', 'GR', N'Crete', N'summer',
   N'The largest Greek island, with shingle and sand beaches, Minoan ruins, mountain gorges and harbour towns.'),
  (N'Algarve', 'PT', N'Faro', N'summer',
   N'Portugal''s southern coast of golden cliffs, sea caves, surf beaches and fishing villages.'),
  (N'Amalfi Coast', 'IT', N'Campania', N'summer',
   N'A dramatic Italian coastline of cliffside villages, lemon groves, pebble coves and winding sea roads.'),
  (N'Nice', 'FR', N'Provence-Alpes-Cote d''Azur', N'summer',
   N'A city on the French Riviera with a long seafront promenade, pebble beaches, an old town and a flower market.')
) AS s (name, country_code, region, best_season, description)
ON t.name = s.name
WHEN NOT MATCHED THEN
  INSERT (name, destination_type, country_code, region, description, popularity_score, attributes)
  VALUES (s.name, N'region', s.country_code, s.region, s.description, 70,
          JSON_OBJECT('climate': 'mediterranean', 'best_season': s.best_season));

UPDATE dbo.Destinations
SET description_vector = AI_GENERATE_EMBEDDINGS(description USE MODEL bedrock_embed)
WHERE name IN (N'Mallorca', N'Crete', N'Algarve', N'Amalfi Coast', N'Nice') AND description_vector IS NULL;
GO
CREATE VECTOR INDEX IX_Destinations_Vector ON dbo.Destinations(description_vector) WITH (METRIC = 'cosine');
GO

-- 2. Bedrooms ---------------------------------------------------------------------
IF COL_LENGTH('dbo.Properties', 'bedrooms') IS NULL
    ALTER TABLE dbo.Properties ADD bedrooms TINYINT NULL;   -- NULL means not on record
GO

-- 3. Stays ------------------------------------------------------------------------
MERGE dbo.Properties AS t
USING (
  SELECT d.destination_id, s.* FROM (VALUES
    (N'Mallorca', N'Cala d''Or Family Suites', N'apartment', 4, 230.00, 2,
     N'Family suites with an oceanfront balcony over a calm, shallow bay, a 6-minute walk to the beach. Dogs welcome.',
     N'{"pool":1,"wifi":true,"pet_friendly":1,"family_suites":1,"kitchen":true}'),
    (N'Crete', N'Elounda Seaside Villas', N'villa', 4, 210.00, 2,
     N'Two-bedroom villas with a garden terrace, an 8-minute walk to a shingle beach. Dogs welcome.',
     N'{"pool":1,"wifi":true,"pet_friendly":1,"family_rooms":1}'),
    (N'Algarve', N'Lagos Cliff Retreat', N'hotel', 5, 190.00, 1,
     N'A quiet clifftop retreat for adults, with sea-view rooms and a spa.',
     N'{"pool":1,"wifi":true,"pet_friendly":1,"adults_only":1,"spa":true}'),
    (N'Amalfi Coast', N'Positano Terrace Hotel', N'hotel', 5, 420.00, 2,
     N'Terraced rooms above the sea in Positano, a short walk down to a pebble cove.',
     N'{"pool":1,"wifi":true,"pet_friendly":1,"family_rooms":1}'),
    (N'Nice', N'Promenade Family Apartments', N'apartment', 4, 200.00, 2,
     N'Apartments one street from the Promenade des Anglais and the pebble beach. Dogs welcome.',
     N'{"pool":0,"wifi":true,"pet_friendly":1,"family_rooms":1,"kitchen":true}')
  ) AS s (dest, name, property_type, star_rating, price, bedrooms, description, amenities)
  JOIN dbo.Destinations d ON d.name = s.dest
) AS s
ON t.name = s.name
WHEN NOT MATCHED THEN
  INSERT (destination_id, name, property_type, star_rating, nightly_price_usd, bedrooms, description, amenities)
  VALUES (s.destination_id, s.name, s.property_type, s.star_rating, s.price, s.bedrooms, s.description, s.amenities);
GO

-- 4. Places near a stay -------------------------------------------------------------
IF OBJECT_ID('dbo.Places') IS NULL
    CREATE TABLE dbo.Places (
        place_id     INT IDENTITY(1,1) CONSTRAINT PK_Places PRIMARY KEY,
        property_id  INT NOT NULL CONSTRAINT FK_Places_Properties REFERENCES dbo.Properties(property_id),
        name         NVARCHAR(200) NOT NULL,
        place_type   NVARCHAR(50)  NOT NULL,     -- the word the data uses: chiringuito, taverna, cafe
        dog_friendly BIT NOT NULL,
        meters       INT NOT NULL                -- walking distance from the stay
    );
GO
MERGE dbo.Places AS t
USING (
  SELECT p.property_id, s.* FROM (VALUES
    (N'Cala d''Or Family Suites', N'Chiringuito Cala Gran', N'chiringuito', 1, 120),
    (N'Elounda Seaside Villas',  N'Taverna Elounda',        N'taverna',     0, 300),
    (N'Barceloneta Beach Apartments', N'Xiringuito Barceloneta', N'chiringuito', 0, 200)
  ) AS s (stay, name, place_type, dog_friendly, meters)
  JOIN dbo.Properties p ON p.name = s.stay
) AS s
ON t.name = s.name
WHEN NOT MATCHED THEN
  INSERT (property_id, name, place_type, dog_friendly, meters) VALUES (s.property_id, s.name, s.place_type, s.dog_friendly, s.meters);
GO

-- 5. TravelHub: direct July flights from London -----------------------------------------
USE TravelHub;
GO
INSERT INTO dbo.Flights (Airline, FlightNumber, Origin, Destination, DepartDate, DepartTime, ArriveTime,
                         DurationMinutes, Price, SeatsAvailable, Aircraft, OriginCity, DestCity, CabinClass)
SELECT s.* FROM (VALUES
  (N'British Airways', N'BA2702', N'Lon', N'Mal', CAST('2027-07-10' AS DATE), CAST('17:05' AS TIME), CAST('20:25' AS TIME), 140, 189.00, 60, N'Airbus A320', N'London', N'Mallorca', N'Economy'),
  (N'British Airways', N'BA2706', N'Lon', N'Mal', CAST('2027-07-10' AS DATE), CAST('12:40' AS TIME), CAST('16:00' AS TIME), 140, 239.00, 4,  N'Airbus A320', N'London', N'Mallorca', N'Economy'),
  (N'British Airways', N'BA2708', N'Lon', N'Mal', CAST('2027-07-11' AS DATE), CAST('07:10' AS TIME), CAST('10:30' AS TIME), 140, 209.00, 40, N'Airbus A320', N'London', N'Mallorca', N'Economy'),
  (N'British Airways', N'BA2704', N'Lon', N'Mal', CAST('2027-07-17' AS DATE), CAST('08:15' AS TIME), CAST('11:35' AS TIME), 140, 199.00, 60, N'Airbus A320', N'London', N'Mallorca', N'Economy'),
  (N'Aegean Airlines', N'A3603',  N'Lon', N'Cre', CAST('2027-07-10' AS DATE), CAST('07:40' AS TIME), CAST('13:55' AS TIME), 255, 245.00, 48, N'Airbus A321', N'London', N'Crete',    N'Economy')
) AS s (Airline, FlightNumber, Origin, Destination, DepartDate, DepartTime, ArriveTime, DurationMinutes, Price, SeatsAvailable, Aircraft, OriginCity, DestCity, CabinClass)
WHERE NOT EXISTS (SELECT 1 FROM dbo.Flights f WHERE f.FlightNumber = s.FlightNumber AND f.DepartDate = s.DepartDate);
-- Bob's flight leaves in the evening, and is the cheapest London-Mallorca fare in July
UPDATE dbo.Flights SET DepartTime = '17:05', ArriveTime = '20:25'
WHERE FlightNumber = N'BA2702' AND DepartDate = '2027-07-10' AND DestCity = N'Mallorca';
UPDATE dbo.Flights SET Price = 209.00
WHERE FlightNumber = N'BA2708' AND DepartDate = '2027-07-11' AND DestCity = N'Mallorca';
GO

USE TravelAI;
SELECT d.name AS destination, p.name AS stay, CAST(p.nightly_price_usd AS INT) AS price,
       ISNULL(CAST(p.bedrooms AS NVARCHAR(3)), N'?') AS bedrooms, p.pet_friendly AS dogs
FROM dbo.Properties p JOIN dbo.Destinations d ON d.destination_id = p.destination_id
WHERE d.name IN (N'Mallorca', N'Crete', N'Algarve', N'Amalfi Coast', N'Nice', N'Barcelona')
ORDER BY d.name, p.nightly_price_usd;
GO

-- 6. Search requests: prepare_request.py saves Bob's agreed request here; the searches read it.
IF OBJECT_ID('dbo.SearchRequests') IS NULL
    CREATE TABLE dbo.SearchRequests (
        request_id INT IDENTITY(1,1) CONSTRAINT PK_SearchRequests PRIMARY KEY,
        request    JSON NOT NULL,                  -- {"queries": {...}, "facets": {...}, "original": "..."}
        created_at DATETIME2 NOT NULL CONSTRAINT DF_SearchRequests_created DEFAULT SYSUTCDATETIME(),
        traveler_id NVARCHAR(128) NULL             -- the Atlas traveler who agreed it; NULL from prepare_request.py
    );
GO
IF COL_LENGTH('dbo.SearchRequests', 'traveler_id') IS NULL
    ALTER TABLE dbo.SearchRequests ADD traveler_id NVARCHAR(128) NULL;
GO
-- The Atlas chat saves the request a traveler agrees as Kai's login (create_kai_login.py): INSERT here, nothing else
IF DATABASE_PRINCIPAL_ID(N'dbops_kai_agent') IS NOT NULL
    GRANT INSERT ON OBJECT::dbo.SearchRequests TO [dbops_kai_agent];
GO

-- 7. Bob's booked trip (Flight delay 3/3): package 1, with the desk hours the delay is checked against
IF OBJECT_ID('dbo.Trips') IS NULL
    CREATE TABLE dbo.Trips (
        trip_id          INT IDENTITY(1,1) CONSTRAINT PK_Trips PRIMARY KEY,
        traveler         NVARCHAR(100) NOT NULL,
        party            NVARCHAR(200) NOT NULL,
        flight_id        INT NOT NULL,              -- TravelHub.dbo.Flights
        property_id      INT NOT NULL CONSTRAINT FK_Trips_Properties REFERENCES dbo.Properties(property_id),
        check_in         DATE NOT NULL,
        nights           TINYINT NOT NULL,
        reception_closes TIME(0) NOT NULL,          -- after this, the stay needs notice of a late arrival
        car_desk         NVARCHAR(200) NOT NULL,
        car_desk_closes  TIME(0) NOT NULL,
        car_hold_until   TIME(0) NULL               -- latest the desk will hold a car when told in advance
    );
GO
IF OBJECT_ID('dbo.FlightDelays') IS NULL
    CREATE TABLE dbo.FlightDelays (
        delay_id      INT IDENTITY(1,1) CONSTRAINT PK_FlightDelays PRIMARY KEY,
        flight_id     INT NOT NULL,                 -- TravelHub.dbo.Flights
        delay_minutes INT NOT NULL,
        reported_at   DATETIME2 NOT NULL CONSTRAINT DF_FlightDelays_reported DEFAULT SYSUTCDATETIME()
    );
GO
INSERT dbo.Trips (traveler, party, flight_id, property_id, check_in, nights, reception_closes, car_desk, car_desk_closes, car_hold_until)
SELECT N'Bob', N'2 adults, 1 toddler, 1 dog', f.FlightID, p.property_id, '2027-07-10', 3, '22:00',
       N'Palma airport car desk, Terminal A', '22:00', '23:30'
FROM TravelHub.dbo.Flights f, dbo.Properties p
WHERE f.FlightNumber = N'BA2702' AND f.DepartDate = '2027-07-10' AND f.DestCity = N'Mallorca'
  AND p.name = N'Cala d''Or Family Suites'
  AND NOT EXISTS (SELECT 1 FROM dbo.Trips WHERE traveler = N'Bob');
GO
