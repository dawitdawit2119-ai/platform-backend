# Setting Up PostGIS with PostgreSQL 12 in Docker
Last updated: January 2026

## Goal
Enable PostGIS so you can use GeoAlchemy2 Geometry columns (POINT, POLYGON, etc.) in your PostgreSQL 12 database running in Docker.

Without PostGIS you get errors like:
" type "geometry" does not exist "

## Recommended Way – Use official PostGIS image

Update your docker-compose.yml:

version: "3.9"
services:
  db:
    image: postgis/postgis:12-3.3     # or :12-3.4
    container_name: we_truck_postgis
    restart: always
    environment:
      POSTGRES_USER:     your_username
      POSTGRES_PASSWORD: your_password
      POSTGRES_DB:       your_database_name
    ports:
      - "5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data

volumes:
  pgdata:

Then run:

docker compose down
docker compose up -d

## Alternative (temporary) – Install PostGIS into existing postgres:12 container

docker exec -it your_container_name bash

# Inside container:
`apt-get update`


`apt-get install -y postgis postgresql-12-postgis-3`

`exit`

Warning: This disappears when you recreate the container. Use the PostGIS image instead for long-term.

## Enable PostGIS extension

Connect to database:

`docker exec -it we_truck_postgis psql -U your_username -d your_database_name`

Inside psql run:

`CREATE EXTENSION IF NOT EXISTS postgis;`

-- Check it worked
`SELECT PostGIS_Version();`

You should see something like:
3.3 USE_GEOS=1 USE_PROJ=1 USE_STATS=1 ...

## Quick test that geometry type exists

\dT+ geometry

You should see "geometry" listed in public schema.

## Summary – 4 steps checklist

1. Change image to postgis/postgis:12-3.3 in docker-compose.yml
2. docker compose down && docker compose up -d
3. docker exec -it <container> psql -U <user> -d <db> 
   → CREATE EXTENSION postgis;
4. Run alembic upgrade head again

Now your migrations with Geometry("POINT", srid=4326) should pass.
