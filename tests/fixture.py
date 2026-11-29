"""A tiny venue database in schema version 1, for tests."""

import json
import sqlite3
import struct

DDL = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE venue (
    id INTEGER PRIMARY KEY, uid TEXT UNIQUE NOT NULL, source TEXT NOT NULL, name TEXT NOT NULL,
    category_key TEXT, category TEXT, overture_category TEXT, lat REAL NOT NULL, lon REAL NOT NULL,
    street_number TEXT, street TEXT, locality TEXT, region TEXT, postcode TEXT, country_code TEXT,
    url TEXT, phone TEXT, email TEXT, photo TEXT, wikipedia TEXT, wikidata TEXT, brand TEXT,
    cuisine TEXT, opening_hours TEXT, names TEXT, alt_names TEXT, socials TEXT, extra TEXT,
    confidence REAL, prominence REAL, area REAL, parent TEXT, outline BLOB{status});
CREATE TABLE venue_alias (uid TEXT PRIMARY KEY, id INTEGER NOT NULL) WITHOUT ROWID;
CREATE VIRTUAL TABLE venue_rtree USING rtree(id, min_lon, max_lon, min_lat, max_lat);
CREATE VIRTUAL TABLE venue_fts USING fts5(name, alt_names, content='venue', content_rowid='id',
                                          tokenize='unicode61 remove_diacritics 2');
"""


def polygon_wkb(ring):
    data = struct.pack("<BII", 1, 3, 1) + struct.pack("<I", len(ring))
    for lon, lat in ring:
        data += struct.pack("<dd", lon, lat)
    return data


def square(lon, lat, half):
    return [(lon - half, lat - half), (lon + half, lat - half), (lon + half, lat + half),
            (lon - half, lat + half), (lon - half, lat - half)]


# A park with a café inside it, a museum next door closed by its hours, a shop further away,
# an Overture copy of the shop the merge missed, and a diner in the park that has closed
# for good (left out with status=False).
VENUES = [
    dict(uid="osm:way/1", source="osm", name="Riverside Park", category_key="leisure", category="park",
         lat=40.0, lon=-75.0, prominence=0.6, area=1_000_000, outline=square(-75.0, 40.0, 0.005)),
    dict(uid="osm:node/2", source="osm+overture", name="Park Café", category_key="amenity", category="cafe",
         lat=40.0001, lon=-75.0001, street_number="12", street="River Road", country_code="US",
         opening_hours="Mo-Fr 08:00-18:00; Sa,Su 09:00-14:00", parent="osm:way/1", prominence=0.3,
         names={"de": "Parkcafé"}, alt_names=["The Park Cafe"]),
    dict(uid="osm:way/3", source="osm", name="Museum of Things", category_key="tourism", category="museum",
         lat=40.0, lon=-74.994, opening_hours="off", wikipedia="en:Museum of Things", prominence=0.9,
         area=5000, outline=square(-74.994, 40.0, 0.0003)),
    dict(uid="overture:abc", source="overture", name="Corner Shop", category_key="shop", category="convenience",
         lat=40.002, lon=-75.0, confidence=0.9, prominence=0.29, country_code="US"),
    dict(uid="overture:dup", source="overture", name="Corner shop", category_key="shop", category="convenience",
         lat=40.0025, lon=-75.0, prominence=0.2, country_code="US"),
    dict(uid="osm:node/5", source="osm", name="Old Diner", category_key="amenity", category="restaurant",
         lat=40.0002, lon=-75.0002, parent="osm:way/1", prominence=0.3, status="closed",
         outline=square(-75.0002, 40.0002, 0.00005)),
]


def build(path, status=True):
    db = sqlite3.connect(path)
    db.executescript(DDL.format(status=", status TEXT" if status else ""))
    venues = [v for v in VENUES if status or "status" not in v]
    for i, v in enumerate(venues, 1):
        row = dict(v)
        ring = row.pop("outline", None)
        if ring:
            row["outline"] = polygon_wkb(ring)
        for k in ("names", "alt_names"):
            if k in row:
                row[k] = json.dumps(row[k])
        cols = ", ".join(["id"] + list(row))
        db.execute(f"INSERT INTO venue ({cols}) VALUES ({', '.join('?' for _ in range(len(row) + 1))})",
                   [i] + list(row.values()))
        if ring:
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            box = (min(xs), max(xs), min(ys), max(ys))
        else:
            box = (v["lon"], v["lon"], v["lat"], v["lat"])
        db.execute("INSERT INTO venue_rtree VALUES (?, ?, ?, ?, ?)", (i, *box))
    db.execute("INSERT INTO venue_alias VALUES ('overture:cafe', 2)")
    db.execute("INSERT INTO venue_fts (rowid, name, alt_names) SELECT id, name, coalesce(alt_names, '') FROM venue")
    db.executemany("INSERT INTO meta VALUES (?, ?)", [("schema_version", "1"), ("count", str(len(venues))),
                                                      ("attribution", "test data")])
    db.commit()
    db.close()
