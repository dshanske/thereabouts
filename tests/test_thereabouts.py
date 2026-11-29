import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer

from thereabouts import geometry, hours
from thereabouts.server import Handler
from thereabouts.venues import Library, fts_query, wikipedia_url

from tests import fixture


class Hours(unittest.TestCase):
    def check(self, value, when, expected):
        self.assertEqual(hours.is_open(value, datetime.fromisoformat(when)), expected, f"{value} at {when}")

    def test_common_forms(self):
        v = "Mo-Fr 08:00-12:00,13:00-18:00; Sa 10:00-14:00"
        self.check(v, "2026-11-30T09:00", True)     # Monday
        self.check(v, "2026-11-30T12:30", False)    # lunch break
        self.check(v, "2026-11-28T13:59", True)     # Saturday
        self.check(v, "2026-11-29T11:00", False)    # Sunday: not listed
        self.check("24/7", "2026-11-29T03:00", True)
        self.check("off", "2026-11-29T03:00", False)

    def test_past_midnight_and_overrides(self):
        self.check("Fr,Sa 18:00-02:00", "2026-11-29T01:30", True)   # Sunday 01:30, from Saturday
        self.check("Fr,Sa 18:00-02:00", "2026-11-29T02:30", False)
        self.check("Mo-Su 09:00-17:00; We off", "2026-12-02T10:00", False)
        self.check("Mo-Su 09:00-17:00; PH off", "2026-12-02T10:00", True)

    def test_unknown(self):
        self.check("Jan-Mar Mo-Fr 09:00-17:00", "2026-12-02T10:00", None)
        self.check("sunrise-sunset", "2026-12-02T10:00", None)
        self.check("", "2026-12-02T10:00", None)


class Geometry(unittest.TestCase):
    def test_contains_and_distance(self):
        polys = geometry.parse_wkb(fixture.polygon_wkb(fixture.square(10, 50, 0.01)))
        self.assertTrue(geometry.contains(polys, 50.005, 10.005))
        self.assertFalse(geometry.contains(polys, 50.02, 10.0))
        self.assertAlmostEqual(geometry.distance_m(50, 10, 50.001, 10), 111.2, delta=0.5)

    def test_helpers(self):
        self.assertEqual(fts_query("pergam mus!"), '"pergam"* "mus"*')
        self.assertEqual(wikipedia_url("de:Bode Museum"), "https://de.wikipedia.org/wiki/Bode_Museum")
        self.assertIsNone(wikipedia_url("Bode Museum"))


class Queries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path = os.path.join(cls.tmp, "region", "venues.sqlite")
        os.makedirs(os.path.dirname(cls.path))
        fixture.build(cls.path)
        cls.lib = Library([cls.tmp])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_nearby_prefers_the_venue_you_are_in(self):
        items = self.lib.nearby(40.0001, -75.0001, radius=500)
        self.assertEqual(items[0]["name"], "Park Café")
        self.assertEqual(items[0]["street-address"], "12 River Road")
        names = [c["name"] for c in items]
        self.assertIn("Riverside Park", names)
        self.assertTrue(next(c for c in items if c["name"] == "Riverside Park")["inside"])

    def test_smaller_container_ranks_first(self):
        from thereabouts.venues import Library as L
        big = {"area": 50_000_000, "prominence": 0.5, "opening_hours": None}
        small = {"area": 600_000, "prominence": 0.5, "opening_hours": None}
        self.assertGreater(L._score(small, 0, True, 250, None)["score"], L._score(big, 0, True, 250, None)["score"])

    def test_closed_venues_rank_lower(self):
        at = datetime(2026, 11, 30, 10, 0)
        items = self.lib.nearby(40.0, -74.9945, radius=1000, at=at)
        museum = next(c for c in items if c["name"] == "Museum of Things")
        self.assertFalse(museum["open"])
        cafe = next(c for c in items if c["name"] == "Park Café")
        self.assertTrue(cafe["open"])

    def test_name_filter_kinds_and_sort(self):
        self.assertEqual([c["name"] for c in self.lib.nearby(40.0, -75.0, radius=1000, q="cafe")], ["Park Café"])
        self.assertEqual([c["name"] for c in self.lib.nearby(40.0, -75.0, radius=1000, q="the park")], ["Park Café"])
        shops = self.lib.nearby(40.0, -75.0, radius=1000, kinds=["shop"])
        self.assertEqual([c["name"] for c in shops], ["Corner Shop"])
        by_distance = self.lib.nearby(40.0, -75.0, radius=1000, sort="distance")
        self.assertEqual([c["distance"] for c in by_distance], sorted(c["distance"] for c in by_distance))

    def test_containing_and_get(self):
        self.assertEqual([c["name"] for c in self.lib.containing(40.0, -74.994)], ["Museum of Things"])
        card = self.lib.get("osm:way/3", outline=True)
        self.assertEqual(card["outline"]["type"], "Polygon")
        self.assertEqual(card["url"], "https://en.wikipedia.org/wiki/Museum_of_Things")
        self.assertIsNone(self.lib.get("osm:way/404"))

    def test_closed_venues_only_when_asked(self):
        self.assertNotIn("Old Diner", [c["name"] for c in self.lib.nearby(40.0002, -75.0002, radius=200)])
        self.assertNotIn("Old Diner", [c["name"] for c in self.lib.containing(40.0002, -75.0002)])
        items = self.lib.nearby(40.0002, -75.0002, radius=200, closed=True)
        diner = next(c for c in items if c["name"] == "Old Diner")
        self.assertEqual(diner["status"], "closed")
        self.assertNotIn("status", next(c for c in items if c["name"] == "Park Café"))
        self.assertEqual([c["name"] for c in self.lib.containing(40.0002, -75.0002, closed=True)],
                         ["Old Diner", "Riverside Park"])
        self.assertEqual(self.lib.get("osm:node/5")["status"], "closed")

    def test_duplicates_fold_and_aliases(self):
        items = self.lib.nearby(40.002, -75.0, radius=1000)
        shops = [c for c in items if c["name"].lower() == "corner shop"]
        self.assertEqual(len(shops), 1)
        self.assertEqual(shops[0]["uid"], "overture:abc")
        self.assertEqual(shops[0]["aliases"], ["overture:dup"])
        card = self.lib.get("overture:cafe")
        self.assertEqual(card["uid"], "osm:node/2")
        self.assertEqual(card["aliases"], ["overture:cafe"])

    def test_lang(self):
        cafe = self.lib.get("osm:node/2", lang="de")
        self.assertEqual((cafe["name"], cafe["local-name"]), ("Parkcafé", "Park Café"))
        self.assertEqual(self.lib.get("osm:node/2", lang="de-AT")["name"], "Parkcafé")
        shop = self.lib.get("overture:abc", lang="de")
        self.assertEqual(shop["name"], "Corner Shop")
        self.assertNotIn("local-name", shop)

    def test_children_and_ancestors(self):
        self.assertEqual([c["name"] for c in self.lib.children("osm:way/1")], ["Park Café"])
        self.assertEqual([c["name"] for c in self.lib.children("osm:way/1", closed=True)], ["Park Café", "Old Diner"])
        self.assertEqual(self.lib.children("osm:way/1", kinds=["shop"]), [])
        self.assertEqual(self.lib.children("osm:way/3"), [])
        self.assertIsNone(self.lib.children("osm:way/404"))
        cafe = self.lib.get("overture:cafe")
        self.assertEqual(cafe["ancestors"], [{"uid": "osm:way/1", "name": "Riverside Park", "category": "park",
                                              "category-key": "leisure"}])
        self.assertNotIn("ancestors", self.lib.get("osm:way/1"))

    def test_file_without_status_column(self):
        tmp = tempfile.mkdtemp()
        try:
            fixture.build(os.path.join(tmp, "old.sqlite"), status=False)
            lib = Library([tmp])
            self.assertEqual(lib.status()["databases"][0]["schema_version"], "1")
            names = [c["name"] for c in lib.nearby(40.0002, -75.0002, radius=200, closed=True)]
            self.assertIn("Park Café", names)
            self.assertNotIn("Old Diner", names)
        finally:
            shutil.rmtree(tmp)

    def test_replaced_file_is_reloaded(self):
        before = len(self.lib.nearby(40.0, -75.0, radius=1000))
        new = self.path + ".new"
        shutil.copy(self.path, new)
        db = sqlite3.connect(new)
        db.execute("DELETE FROM venue WHERE uid = 'osm:way/3'")
        db.commit()
        db.close()
        db = sqlite3.connect(new)
        db.execute("UPDATE meta SET value = '4' WHERE key = 'count'")
        db.commit()
        db.close()
        os.replace(new, self.path)
        self.assertEqual(self.lib.status()["databases"][0]["count"], "4")  # before any query
        self.assertEqual(len(self.lib.nearby(40.0, -75.0, radius=1000)), before - 1)
        fixture.build(new)
        os.replace(new, self.path)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        fixture.build(os.path.join(cls.tmp, "venues.sqlite"))
        Handler.library = Library([cls.tmp])
        Handler.keys = {"secret"}
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        shutil.rmtree(cls.tmp)

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_health_needs_no_key(self):
        self.assertEqual(self.get("/health")[0], 200)

    def test_keys(self):
        self.assertEqual(self.get("/v1/nearby?lat=40&lon=-75")[0], 401)
        status, body = self.get("/v1/nearby?lat=40&lon=-75&radius=1000&key=secret&at=2026-11-30T10:00")
        self.assertEqual(status, 200)
        self.assertTrue(body["items"])
        self.assertEqual(body["attribution"], "test data")

    def test_bad_input(self):
        self.assertEqual(self.get("/v1/nearby?lat=x&lon=-75&key=secret")[0], 400)
        self.assertEqual(self.get("/v1/nearby?lat=40&lon=-75&at=tomorrow&key=secret")[0], 400)
        self.assertEqual(self.get("/v1/nope?key=secret")[0], 404)

    def test_pelias_compatible(self):
        status, body = self.get("/pelias/v1/reverse?point.lat=40.0001&point.lon=-75.0001"
                                "&boundary.circle.radius=0.5&size=3&api_key=secret")
        self.assertEqual(status, 200)
        f = body["features"][0]
        self.assertEqual(f["properties"]["layer"], "venue")
        self.assertIn("source_id", f["properties"])
        status, body = self.get("/pelias/v1/search?text=corner&focus.point.lat=40&focus.point.lon=-75"
                                "&boundary.circle.radius=1&api_key=secret")
        self.assertEqual([x["properties"]["name"] for x in body["features"]], ["Corner Shop"])
        self.assertEqual(body["features"][0]["properties"]["category"], ["retail"])
        status, body = self.get("/pelias/v1/reverse?point.lat=40.0002&point.lon=-75.0002&size=10&api_key=secret")
        self.assertNotIn("Old Diner", [x["properties"]["name"] for x in body["features"]])

    def test_lang_parameter(self):
        _, body = self.get("/v1/nearby?lat=40.0001&lon=-75.0001&lang=de&key=secret")
        self.assertIn("Parkcafé", [c["name"] for c in body["items"]])
        _, body = self.get("/pelias/v1/reverse?point.lat=40.0001&point.lon=-75.0001&lang=de&api_key=secret")
        self.assertIn("Parkcafé", [f["properties"]["name"] for f in body["features"]])

    def test_children_endpoint(self):
        status, body = self.get("/v1/venue/osm:way/1/children?key=secret")
        self.assertEqual((status, [c["name"] for c in body["items"]]), (200, ["Park Café"]))
        self.assertEqual(self.get("/v1/venue/osm:way/404/children?key=secret")[0], 404)
        status, body = self.get("/v1/venue/osm:node/2?key=secret")
        self.assertEqual(body["item"]["ancestors"][0]["uid"], "osm:way/1")

    def test_closed_parameter(self):
        q = "lat=40.0002&lon=-75.0002&radius=200&key=secret"
        _, body = self.get("/v1/nearby?" + q)
        self.assertNotIn("Old Diner", [c["name"] for c in body["items"]])
        _, body = self.get("/v1/nearby?closed=1&" + q)
        self.assertIn("Old Diner", [c["name"] for c in body["items"]])
        _, body = self.get("/v1/containing?closed=1&" + q)
        self.assertEqual(body["items"][0]["status"], "closed")


if __name__ == "__main__":
    unittest.main()
