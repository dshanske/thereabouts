# Venue database, schema versions 1 and 2

Thereabouts serves SQLite files in this layout. [Geogrist](https://github.com/dshanske/geogrist) writes them (`venues = true`), but any tool can. A server reads every `*.sqlite` file under its data folders, so one server can answer for several regions, and a file can be replaced at any time by writing a new file and renaming it over the old one: the server switches to it on the next request.

## Tables

### `meta`

`key TEXT PRIMARY KEY, value TEXT`. Required: `schema_version` (`1`, or `2` when the file holds closed venues). Recommended: `closed` (how many venues are closed), `built_at` (ISO 8601 UTC), `generator`, `generator_version`, `count`, `regions` (JSON list), `features` (JSON object of what was stored), `attribution` (text clients should show, such as "© OpenStreetMap contributors (ODbL)").

### `venue`

One row per venue. Only `uid`, `source`, `name`, `lat` and `lon` are required; leave a column NULL when it isn't known or wasn't stored.

| Column | Type | |
|---|---|---|
| `id` | INTEGER PRIMARY KEY | row id, used by the indexes |
| `uid` | TEXT UNIQUE | stable identifier: `osm:node/123`, `osm:way/123`, `osm:relation/123`, `overture:<id>` |
| `source` | TEXT | `osm`, `overture`, or `osm+overture` (an OSM venue completed from Overture) |
| `name` | TEXT | primary name |
| `category_key`, `category` | TEXT | OSM-style kind: `amenity`/`cafe`, `tourism`/`museum`, `aeroway`/`aerodrome`; for an Overture place with no OSM equivalent, `overture`/its category |
| `overture_category` | TEXT | Overture's basic category, when known |
| `lat`, `lon` | REAL | a point on the venue (inside its outline, for areas) |
| `street_number`, `street`, `locality`, `region`, `postcode`, `country_code` | TEXT | address as tagged; `country_code` is ISO 3166-1 alpha-2 |
| `url`, `phone`, `email`, `photo` | TEXT | |
| `wikipedia` | TEXT | OSM form, `de:Pergamonmuseum` |
| `wikidata` | TEXT | `Q…` of the venue itself |
| `brand`, `cuisine` | TEXT | |
| `opening_hours` | TEXT | OSM `opening_hours` syntax |
| `names` | TEXT | JSON object, language code to name |
| `alt_names` | TEXT | JSON list of other names |
| `socials` | TEXT | JSON object, network to handle or URL |
| `extra` | TEXT | JSON object of other details (`operator`, `wheelchair`, `brand:wikidata`, ...) |
| `confidence` | REAL | 0–1, Overture's confidence that the place exists |
| `prominence` | REAL | 0–1, how likely this is the venue meant, all else equal |
| `area` | REAL | square metres of the outline |
| `parent` | TEXT | `uid` of the smallest venue whose outline contains this one |
| `outline` | BLOB | WKB Polygon or MultiPolygon, longitude/latitude (EPSG:4326) |
| `status` | TEXT | NULL for an open venue; `closed` (for good) or `temporarily_closed`. Servers leave closed venues out unless asked. |

### `venue_rtree`

`CREATE VIRTUAL TABLE venue_rtree USING rtree(id, min_lon, max_lon, min_lat, max_lat)`: one row per venue, `id` = `venue.id`, the bounding box of its outline, or its point.

### `venue_fts`

`CREATE VIRTUAL TABLE venue_fts USING fts5(name, alt_names, content='venue', content_rowid='id', tokenize='unicode61 remove_diacritics 2')`, filled after the venues.

## Compatibility

A new column, table or `meta` key keeps the version; servers ignore what they don't know. Removing or changing the meaning of anything above makes a new version, and a server refuses a version it doesn't read.

Version 2 adds closed venues. A version 1 server would show them as open, so a file that holds any is version 2. A file with the `status` column but no closed venues may stay version 1. Thereabouts 0.2 reads both.
