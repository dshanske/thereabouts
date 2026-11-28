"""Just enough geometry, without dependencies: WKB polygons, point-in-polygon, distances."""

import math
import struct

EARTH_M = 6371008.8


def distance_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in metres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(a)))


def bbox(lat, lon, radius_m):
    """(min_lon, max_lon, min_lat, max_lat) around a point."""
    dlat = math.degrees(radius_m / EARTH_M)
    dlon = dlat / max(math.cos(math.radians(lat)), 0.01)
    return lon - dlon, lon + dlon, lat - dlat, lat + dlat


def parse_wkb(data):
    """Polygons of a WKB Polygon or MultiPolygon: [[ring, ...], ...], rings of (lon, lat)."""
    polygons = []

    def read(off):
        order = "<" if data[off] == 1 else ">"
        (gtype,) = struct.unpack_from(order + "I", data, off + 1)
        gtype %= 1000  # ISO Z/M variants
        off += 5
        if gtype == 3:
            (nrings,) = struct.unpack_from(order + "I", data, off)
            off += 4
            rings = []
            for _ in range(nrings):
                (n,) = struct.unpack_from(order + "I", data, off)
                off += 4
                coords = struct.unpack_from(order + "%dd" % (2 * n), data, off)
                off += 16 * n
                rings.append(list(zip(coords[0::2], coords[1::2])))
            polygons.append(rings)
            return off
        if gtype == 6:
            (n,) = struct.unpack_from(order + "I", data, off)
            off += 4
            for _ in range(n):
                off = read(off)
            return off
        raise ValueError(f"unsupported WKB geometry type {gtype}")

    read(0)
    return polygons


def _in_ring(lon, lat, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def contains(polygons, lat, lon):
    """Whether the point is inside any polygon (outside its holes)."""
    for rings in polygons:
        if rings and _in_ring(lon, lat, rings[0]) and not any(_in_ring(lon, lat, h) for h in rings[1:]):
            return True
    return False


def to_geojson(polygons):
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": [[list(p) for p in ring] for ring in polygons[0]]}
    return {"type": "MultiPolygon",
            "coordinates": [[[list(p) for p in ring] for ring in rings] for rings in polygons]}
