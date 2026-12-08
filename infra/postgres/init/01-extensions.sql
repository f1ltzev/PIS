-- Runs once, when the database volume is first created.
-- PostGIS in the main database (migrations also ensure it), plus a separate database for tests.
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE DATABASE pis_test;
\connect pis_test
CREATE EXTENSION IF NOT EXISTS postgis;
