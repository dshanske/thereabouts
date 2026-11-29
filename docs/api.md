# Thereabouts API, version 1

All endpoints are `GET` and answer JSON. When the server has API keys (a users file or a keys list), every endpoint except `/health` needs one: `key=` (or `api_key=`) in the query, or `Authorization: Bearer KEY`. A missing or wrong key answers `401`; a key over its user's rate limit answers `429` with a `Retry-After` header (seconds). Coordinates are WGS 84 decimal degrees.

## `/v1/nearby`

Venues near a point, best first.

| Parameter | Default | |
|---|---|---|
| `lat`, `lon` | required | |
| `radius` | `250` | metres, 10–5000 |
| `limit` | `10` | 1–50 |
| `q` | | only venues whose name (or alternate name) has words starting with these words: `q=pergam mus` |
| `kinds` | | comma-separated category keys: `amenity,shop` |
| `at` | | local time at the location, `2026-11-28T14:30`, to rank venues closed then lower |
| `sort` | `rank` | `rank`, or `distance` (nearest first) |
| `outline` | `0` | `1` adds each venue's outline as GeoJSON |
| `lang` | | a language code (`en`, `de`, `pt-BR`): each venue's name in it where the database has one (`names`), with the local name in `local-name` |
| `closed` | `0` | `1` includes venues that have closed (`status` `closed` or `temporarily_closed`), when the database holds them; they rank like open venues |

Venues that repeat a better-ranked one are folded into it, with their uid in its `aliases`: the same name, status and kind (any kind for an Overture-only place), within 150 m or one inside the other's outline. These are mostly an OSM venue and an Overture copy the database's merge missed.

Ranking combines closeness, prominence (Wikidata, website, size, Overture confidence), whether the point is inside the venue's outline (a venue you're inside counts as a quarter of its width away, but at most half the radius, so a café in a park ranks above the park and an airport stays in the list at its gates), and, with `at`, whether it was open. A closed venue keeps 40% of its score, or 80% when you're inside it, since the hours may be out of date.

```json
{"items": [{"type": "card", "uid": "osm:way/313659704", "name": "Pergamonmuseum", "source": "osm+overture",
            "category": "museum", "category-key": "tourism", "latitude": 52.5209, "longitude": 13.3965,
            "street-address": "Bodestraße 1-3", "locality": "Berlin", "postal-code": "10178", "country-code": "DE",
            "url": "https://www.smb.museum/...", "wikidata": "Q154741", "opening-hours": "off",
            "parent": "osm:way/330840129", "area": 10834, "prominence": 0.918,
            "distance": 0, "inside": true, "score": 0.80, "open": false}],
 "attribution": "© OpenStreetMap contributors (ODbL); Overture Maps Foundation (CDLA-Permissive-2.0)"}
```

Field names follow [h-card](https://microformats.org/wiki/h-card) where one exists (`street-address`, `locality`, `postal-code`, `tel`, `url`, `photo`); the rest are Thereabouts' own: `uid`, `source`, `category`/`category-key` (OSM-style), `overture-category`, `email`, `wikipedia`, `wikidata`, `brand`, `cuisine`, `opening-hours`, `names` (language → name), `alt-names`, `socials`, `extra`, `prominence`, `confidence`, `area` (m²), `parent` (uid of the venue it's in), `distance` (m), `inside`, `score`, `aliases` (other uids of the same venue), `ancestors` (on `/v1/venue/{uid}`: the venues it is part of, nearest first, each with `uid`, `name`, `category`, `category-key`), `local-name` (the local name, when `lang` gave another), `open` (`true`/`false` by the opening hours at `at`, absent when unknown), `status` (`closed` or `temporarily_closed` for a venue that has closed; absent for an open one). Fields with no value are left out. What a database holds depends on what its builder stored (`/v1/status` lists its features).

## `/v1/containing`

Venues whose outline holds the point, smallest first: `lat`, `lon`, `limit` (10), `outline` (0), `closed` (0), `lang`.

## `/v1/venue/{uid}`

One venue, with its outline: `/v1/venue/osm:way/313659704`. An alias (such as the Overture id of a place merged into an OSM venue) finds the venue too, and the card then has the venue's own `uid` and its `aliases`, so a client can update the uid it saved. `outline=0` leaves it out; `lang` as above. A closed venue is returned with its `status`, whatever `closed` says, so a client can check whether a venue it saved has closed. 404 when unknown: not in any database, which after a rebuild may mean it is gone from the sources.

## `/v1/venue/{uid}/children`

The venues whose `parent` is this one (by uid or alias): the shops in a terminal, the museums on Museum Island. Most prominent first, closed ones last. `limit` (50, at most 200), `kinds`, `closed` (0), `lang`, `outline` (0). 404 when the venue is unknown; an empty list when nothing is inside it. Fast when the database has the `venue_parent` index.

## `/v1/status`

Server version and, for each database, its path, schema version, venue count, closed venue count, build time, builder, regions, stored features and attribution, plus files that couldn't be read.

## `/health`

`{"status": "ok", "databases": N}`, without a key, for container health checks.

## Pelias-compatible endpoints

`/pelias/v1/reverse` (`point.lat`, `point.lon`, `boundary.circle.radius` in km, `size`) and `/pelias/v1/search` (`text`, `focus.point.lat`, `focus.point.lon`, `boundary.circle.*`, `size`, `lang`) answer the subset of the [Pelias API](https://github.com/pelias/documentation) that venue clients use, as GeoJSON features with `layer`, `source`, `source_id`, `name`, address fields, `category` (Pelias taxonomy) and `addendum.osm`. For a client with a Pelias venue provider, set its Pelias URL to `http://HOST:PORT/pelias/v1`.

## Errors

`400` bad parameters, `401` missing or wrong key, `404` unknown endpoint or venue; the body is `{"error": "..."}`.
