"""Venue databases (schema version 1, docs/schema.md): finding, reloading and querying them."""

import glob
import json
import math
import os
import re
import sqlite3
import threading
import unicodedata

from . import geometry, hours

SCHEMA_VERSIONS = {1}
MAX_RADIUS = 5000
MAX_LIMIT = 50
# Countries writing the house number after the street.
NUMBER_AFTER = {"AT", "BA", "BE", "BG", "CH", "CZ", "DE", "DK", "EE", "ES", "FI", "GR", "HR", "HU", "IS", "IT",
                "LT", "LV", "NL", "NO", "PL", "PT", "RO", "RS", "SE", "SI", "SK", "TR", "BR", "AR", "CL", "MX"}


class Database:
    """One venues.sqlite file. Reopened when the file is replaced (a new inode)."""

    def __init__(self, path):
        self.path = path
        self._local = threading.local()
        self.meta = {}
        self.inode = None
        self.has_status = self.has_alias = False
        self._load_meta()

    def _load_meta(self):
        st = os.stat(self.path)
        with sqlite3.connect(f"file:{self.path}?mode=ro", uri=True) as db:
            meta = dict(db.execute("SELECT key, value FROM meta"))
            # Files built before closed venues existed have no status column.
            has_status = "status" in {r[1] for r in db.execute("PRAGMA table_info(venue)")}
            has_alias = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'venue_alias'").fetchone() is not None
        version = int(meta.get("schema_version", 0))
        if version not in SCHEMA_VERSIONS:
            raise ValueError(f"{self.path}: schema version {version}, this server reads {sorted(SCHEMA_VERSIONS)}")
        for k in ("features", "regions"):
            if k in meta:
                try:
                    meta[k] = json.loads(meta[k])
                except ValueError:
                    pass
        self.meta, self.inode, self.has_status, self.has_alias = meta, st.st_ino, has_status, has_alias

    def conn(self):
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            st = None
        if st is not None and st.st_ino != self.inode:
            self._load_meta()
        c = getattr(self._local, "conn", None)
        if c is None or getattr(self._local, "inode", None) != self.inode:
            c = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
            c.row_factory = sqlite3.Row
            self._local.conn, self._local.inode = c, self.inode
        return c


FOLD_M = 150


def _fold_key(name):
    s = unicodedata.normalize("NFKD", (name or "").lower())
    return " ".join("".join(ch if ch.isalnum() else " " for ch in s if not unicodedata.combining(ch)).split())


def _inside(outer, row):
    if outer["outline"] is None:
        return False
    try:
        return geometry.contains(geometry.parse_wkb(outer["outline"]), row["lat"], row["lon"])
    except ValueError:
        return False


def _fold(items):
    """Drop a venue that repeats a better-ranked one: the same name, status and kind (any
    kind for an Overture-only place, whose categories map loosely), within
    FOLD_M metres or one inside the other's outline (an OSM venue and an Overture copy the merge missed). Its
    uid goes into the kept venue's aliases."""
    kept, by_name = [], {}
    for c in items:
        row = c["_row"]
        status = row["status"] if "status" in row.keys() else None
        same = by_name.setdefault((_fold_key(row["name"]), status), [])
        for k in same:
            krow = k["_row"]
            if krow["category_key"] != row["category_key"] and "overture" not in (krow["source"], row["source"]):
                continue  # the station under a square of the same name is its own place
            if (geometry.distance_m(row["lat"], row["lon"], krow["lat"], krow["lon"]) <= FOLD_M
                    or row["parent"] == krow["uid"] or krow["parent"] == row["uid"]
                    or _inside(krow, row) or _inside(row, krow)):
                k.setdefault("aliases", []).append(row["uid"])
                break
        else:
            same.append(c)
            kept.append(c)
    return kept


def _open_only(db, closed):
    """The SQL condition leaving out closed venues, unless they were asked for."""
    return " AND v.status IS NULL" if db.has_status and not closed else ""


class Library:
    """All databases found under the configured paths (files, or folders searched for *.sqlite)."""

    def __init__(self, paths):
        self.paths = paths
        self.dbs = {}
        self.errors = {}
        self.scan()

    def scan(self):
        found = []
        for p in self.paths:
            if os.path.isdir(p):
                found += sorted(glob.glob(os.path.join(p, "**", "*.sqlite"), recursive=True))
            elif os.path.exists(p):
                found.append(p)
        for f in found:
            if f not in self.dbs:
                try:
                    self.dbs[f] = Database(f)
                    self.errors.pop(f, None)
                except (ValueError, sqlite3.Error, OSError) as e:
                    self.errors[f] = str(e)
        for f in list(self.dbs):
            if f not in found:
                del self.dbs[f]

    def status(self):
        for d in self.dbs.values():
            try:
                d.conn()  # picks up a replaced file, so the status isn't the old one's
            except (OSError, sqlite3.Error, ValueError):
                pass
        return {"databases": [{"path": d.path, **{k: d.meta.get(k) for k in ("schema_version", "count", "closed",
                                                                              "built_at", "generator",
                                                                              "generator_version", "regions",
                                                                              "features", "attribution")}}
                              for d in self.dbs.values()],
                "errors": self.errors}

    def attribution(self):
        return "; ".join(sorted({d.meta.get("attribution", "") for d in self.dbs.values()} - {""}))

    # --- Queries --------------------------------------------------------------------------

    def nearby(self, lat, lon, radius=250, limit=10, q="", at=None, kinds=None, sort="rank", outline=False,
               closed=False, lang=None):
        """Venues near the point, best first. Closed venues (status set) only with closed=True."""
        radius = max(10, min(float(radius), MAX_RADIUS))
        limit = max(1, min(int(limit), MAX_LIMIT))
        x0, x1, y0, y1 = geometry.bbox(lat, lon, radius)
        where, args = ["t.max_lon >= ? AND t.min_lon <= ? AND t.max_lat >= ? AND t.min_lat <= ?"], [x0, x1, y0, y1]
        match = fts_query(q)
        if match:
            where.append("v.id IN (SELECT rowid FROM venue_fts WHERE venue_fts MATCH ?)")
            args.append(match)
        if kinds:
            where.append(f"v.category_key IN ({', '.join('?' for _ in kinds)})")
            args += list(kinds)
        sql = f"SELECT v.* FROM venue v JOIN venue_rtree t ON t.id = v.id WHERE {' AND '.join(where)}"
        found = []
        for db in self.dbs.values():
            conn = db.conn()
            for row in conn.execute(sql + _open_only(db, closed), args):
                d, inside = self._distance(row, lat, lon)
                if d > radius:
                    continue
                found.append((row, d, inside))
        items = [self._score(row, d, inside, radius, at) for row, d, inside in found]
        key = (lambda c: (c["distance"], -c["score"])) if sort == "distance" else (lambda c: -c["score"])
        items.sort(key=key)
        items = _fold(items)
        return [self.card(c.pop("_row"), c, outline, lang) for c in items[:limit]]

    def containing(self, lat, lon, limit=10, outline=False, closed=False, lang=None):
        """Venues whose outline holds the point, smallest first. Closed ones only with closed=True."""
        limit = max(1, min(int(limit), MAX_LIMIT))
        sql = ("SELECT v.* FROM venue v JOIN venue_rtree t ON t.id = v.id WHERE v.outline IS NOT NULL "
               "AND t.min_lon <= ? AND t.max_lon >= ? AND t.min_lat <= ? AND t.max_lat >= ?")
        hits = []
        for db in self.dbs.values():
            conn = db.conn()
            for row in conn.execute(sql + _open_only(db, closed), (lon, lon, lat, lat)):
                if geometry.contains(geometry.parse_wkb(row["outline"]), lat, lon):
                    hits.append(row)
        hits.sort(key=lambda r: r["area"] or 0)
        return [self.card(r, {"distance": 0, "inside": True}, outline, lang) for r in hits[:limit]]

    def _find(self, uid):
        """(database, row) of a venue by its uid or an alias, or (None, None)."""
        for db in self.dbs.values():
            conn = db.conn()
            row = conn.execute("SELECT * FROM venue WHERE uid = ?", (uid,)).fetchone()
            if row is None and db.has_alias:
                row = conn.execute("SELECT v.* FROM venue_alias a JOIN venue v ON v.id = a.id WHERE a.uid = ?",
                                   (uid,)).fetchone()
            if row:
                return db, row
        return None, None

    def get(self, uid, outline=False, lang=None):
        """One venue by its uid, or by an alias (the Overture id of a place merged into an
        OSM venue); the card then has the venue's own uid. With its ancestors: the venues
        it is part of, nearest first (the terminal, then the airport)."""
        db, row = self._find(uid)
        if row is None:
            return None
        extra = {}
        conn = db.conn()
        if db.has_alias:
            aliases = [r[0] for r in conn.execute("SELECT uid FROM venue_alias WHERE id = ?", (row["id"],))]
            if aliases:
                extra["aliases"] = aliases
        ancestors, parent, seen = [], row["parent"], {row["uid"]}
        while parent and parent not in seen and len(ancestors) < 10:
            seen.add(parent)
            pdb, prow = self._find(parent)
            if prow is None:
                break
            brief = self.card(prow, {}, False, lang)
            ancestors.append({k: brief[k] for k in ("uid", "name", "category", "category-key") if k in brief})
            parent = prow["parent"]
        if ancestors:
            extra["ancestors"] = ancestors
        return self.card(row, extra, outline, lang)

    def children(self, uid, limit=50, kinds=None, closed=False, lang=None, outline=False):
        """The venues whose parent is this one (by uid or alias), most prominent first, closed
        ones (with closed=True) last.
        None when the venue is unknown."""
        _, row = self._find(uid)
        if row is None:
            return None
        limit = max(1, min(int(limit), 200))
        sql, args = "SELECT v.* FROM venue v WHERE v.parent = ?", [row["uid"]]
        if kinds:
            sql += f" AND v.category_key IN ({', '.join('?' for _ in kinds)})"
            args += list(kinds)
        found = []
        for db in self.dbs.values():
            conn = db.conn()
            found += conn.execute(sql + _open_only(db, closed), args).fetchall()
        found.sort(key=lambda r: ("status" in r.keys() and r["status"] is not None,
                                  -(r["prominence"] or 0), -(r["area"] or 0), r["name"]))
        return [self.card(r, {}, outline, lang) for r in found[:limit]]

    # --- Ranking and cards ---------------------------------------------------------------------

    @staticmethod
    def _distance(row, lat, lon):
        if row["outline"] is not None:
            try:
                if geometry.contains(geometry.parse_wkb(row["outline"]), lat, lon):
                    return 0.0, True
            except ValueError:
                pass
        return geometry.distance_m(lat, lon, row["lat"], row["lon"]), False

    @staticmethod
    def _score(row, d, inside, radius, at):
        """Higher is better: closeness, prominence, being inside, and open at the given local
        time. A venue you're inside counts as about a quarter of its width away, but never more
        than half the radius: a small building is as good as at hand, a large park ranks behind the
        café you're standing at in it, and an airport still ranks with the shops in its terminal."""
        # Capped at half the radius, plus up to 2.5% of the radius more for larger venues, so
        # of two large venues you're inside the smaller ranks first (a theme park above the
        # resort around it) without moving them against the venues inside them.
        half = radius / 2
        quarter_width = math.sqrt(row["area"] or 0) / 4
        effective = (min(quarter_width, half) + 0.05 * half * math.tanh(quarter_width / (4 * half))) if inside else d
        closeness = max(0.0, 1 - effective / radius)
        prominence = row["prominence"] if row["prominence"] is not None else 0.3
        score = 0.6 * closeness + 0.4 * prominence + (0.1 if inside else 0.0)
        open_now = None
        if at is not None and row["opening_hours"]:
            open_now = hours.is_open(row["opening_hours"], at)
            if open_now is False:
                score *= 0.8 if inside else 0.4  # inside it: the hours may be out of date
            elif open_now:
                score += 0.05
        return {"_row": row, "distance": round(d), "inside": inside, "score": round(score, 4), "open": open_now}

    def card(self, row, extra, outline=False, lang=None):
        cc = row["country_code"]
        number, street = row["street_number"], row["street"]
        street_address = None
        if street:
            street_address = (f"{street} {number}" if cc in NUMBER_AFTER else f"{number} {street}") if number else street
        card = {
            "type": "card", "uid": row["uid"], "name": row["name"], "source": row["source"],
            "category": row["category"], "category-key": row["category_key"],
            "overture-category": row["overture_category"],
            "latitude": row["lat"], "longitude": row["lon"],
            "street-number": number, "street": street, "street-address": street_address,
            "locality": row["locality"], "region": row["region"],
            "region-code": row["region"] if row["region"] and re.match(r"^[A-Z]{2}$", row["region"]) else None,
            "postal-code": row["postcode"], "country-code": cc,
            "url": row["url"] or wikipedia_url(row["wikipedia"]), "tel": row["phone"], "email": row["email"],
            "photo": row["photo"], "wikipedia": row["wikipedia"], "wikidata": row["wikidata"],
            "brand": row["brand"], "cuisine": row["cuisine"], "opening-hours": row["opening_hours"],
            "names": _json(row["names"]), "alt-names": _json(row["alt_names"]), "socials": _json(row["socials"]),
            "extra": _json(row["extra"]), "prominence": row["prominence"], "confidence": row["confidence"],
            "area": round(row["area"]) if row["area"] else None, "parent": row["parent"],
        }
        if "status" in row.keys() and row["status"]:
            card["status"] = row["status"]
        for k in ("distance", "inside", "score", "open", "aliases", "ancestors"):
            if k in extra:
                card[k] = extra[k]
        if lang:
            # The name in the requested language, when the database has it; the local
            # name stays in local-name.
            for code in (lang, lang.split("-")[0]):
                other = (card["names"] or {}).get(code)
                if other and other != card["name"]:
                    card["local-name"], card["name"] = card["name"], other
                    break
        if outline and row["outline"] is not None:
            card["outline"] = geometry.to_geojson(geometry.parse_wkb(row["outline"]))
        return {k: v for k, v in card.items() if v is not None and v != ""}


def _json(v):
    if not v:
        return None
    try:
        return json.loads(v)
    except ValueError:
        return None


def wikipedia_url(tag):
    """https://de.wikipedia.org/wiki/... from an OSM wikipedia tag such as "de:Pergamonmuseum"."""
    if not tag or ":" not in tag:
        return None
    lang, title = tag.split(":", 1)
    if not re.match(r"^[a-z-]{2,12}$", lang):
        return None
    return f"https://{lang}.wikipedia.org/wiki/{title.strip().replace(' ', '_')}"


def fts_query(q):
    """An FTS5 query matching every word of q as a prefix ("pergam mus" -> pergam* mus*)."""
    words = re.findall(r"\w+", q or "", re.UNICODE)
    return " ".join(f'"{w}"*' for w in words[:8])
