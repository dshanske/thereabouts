"""Thereabouts: a small HTTP server answering "what venues are near here?" from venue
databases built by Geogrist (or anything writing docs/schema.md).

Settings (environment):
  THEREABOUTS_DATA        colon-separated database files or folders (searched for *.sqlite);
                          default /data
  THEREABOUTS_LISTEN      host:port, default 0.0.0.0:8080
  THEREABOUTS_KEYS        comma-separated API keys, or
  THEREABOUTS_KEYS_FILE   a file with one key per line (# comments). Without keys the server
                          answers anyone: bind it to localhost or a private network.
  THEREABOUTS_RESCAN      seconds between looking for new or removed databases (60)
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, hours, pelias
from .venues import Library


def load_keys():
    keys = {k.strip() for k in os.environ.get("THEREABOUTS_KEYS", "").split(",") if k.strip()}
    path = os.environ.get("THEREABOUTS_KEYS_FILE")
    if path:
        with open(path) as fh:
            keys |= {line.split("#", 1)[0].strip() for line in fh} - {""}
    return keys


class Handler(BaseHTTPRequestHandler):
    server_version = f"Thereabouts/{__version__}"
    library = None
    keys = set()

    def log_message(self, fmt, *args):  # no coordinates in logs
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args if "%s" in fmt else fmt))

    def log_request(self, code="-", size="-"):
        path = urlparse(self.path).path
        sys.stderr.write(f"{self.log_date_time_string()} {self.command} {path} {code}\n")

    def send_json(self, status, body):
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, message):
        self.send_json(status, {"error": message})

    def authorized(self, qs):
        if not self.keys:
            return True
        given = (qs.get("key") or qs.get("api_key") or [""])[0]
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            given = auth[7:].strip()
        return given in self.keys

    def do_GET(self):
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        path = url.path.rstrip("/") or "/"
        if path == "/health":
            return self.send_json(200, {"status": "ok", "databases": len(self.library.dbs)})
        if not self.authorized(qs):
            return self.error(401, "missing or wrong API key")
        try:
            if path == "/v1/status":
                return self.send_json(200, {"version": __version__, **self.library.status()})
            if path == "/v1/nearby":
                lat, lon = coords(qs, "lat", "lon")
                items = self.library.nearby(
                    lat, lon, radius=num(qs, "radius", 250), limit=num(qs, "limit", 10), q=arg(qs, "q"),
                    at=hours.parse_when(arg(qs, "at")), kinds=[k for k in arg(qs, "kinds").split(",") if k],
                    sort=arg(qs, "sort") or "rank", outline=arg(qs, "outline") in ("1", "true"),
                    closed=arg(qs, "closed") in ("1", "true"), lang=lang(qs))
                return self.send_json(200, {"items": items, "attribution": self.library.attribution()})
            if path == "/v1/containing":
                lat, lon = coords(qs, "lat", "lon")
                items = self.library.containing(lat, lon, limit=num(qs, "limit", 10),
                                                outline=arg(qs, "outline") in ("1", "true"),
                                                closed=arg(qs, "closed") in ("1", "true"), lang=lang(qs))
                return self.send_json(200, {"items": items, "attribution": self.library.attribution()})
            if path.startswith("/v1/venue/") and path.endswith("/children"):
                items = self.library.children(
                    unquote(path[len("/v1/venue/"):-len("/children")]), limit=num(qs, "limit", 50),
                    kinds=[k for k in arg(qs, "kinds").split(",") if k], closed=arg(qs, "closed") in ("1", "true"),
                    lang=lang(qs), outline=arg(qs, "outline") in ("1", "true"))
                if items is None:
                    return self.error(404, "no such venue")
                return self.send_json(200, {"items": items, "attribution": self.library.attribution()})
            if path.startswith("/v1/venue/"):
                card = self.library.get(unquote(path[len("/v1/venue/"):]), outline=arg(qs, "outline") != "0",
                                        lang=lang(qs))
                if card is None:
                    return self.error(404, "no such venue")
                return self.send_json(200, {"item": card, "attribution": self.library.attribution()})
            if path in ("/pelias/v1/reverse", "/pelias/v1/search"):
                return self.pelias(path, qs)
        except ValueError as e:
            return self.error(400, str(e))
        return self.error(404, "unknown endpoint; see /v1/nearby, /v1/containing, /v1/venue/{uid}, /v1/venue/{uid}/children, /v1/status")

    def pelias(self, path, qs):
        if path.endswith("/reverse"):
            lat, lon = coords(qs, "point.lat", "point.lon")
            q = ""
        else:
            lat, lon = coords(qs, "focus.point.lat", "focus.point.lon")
            q = arg(qs, "text")
        radius_km = num(qs, "boundary.circle.radius", 0.25)
        cards = self.library.nearby(lat, lon, radius=radius_km * 1000, limit=num(qs, "size", 10), q=q,
                                    sort="distance", lang=lang(qs))
        return self.send_json(200, pelias.collection(cards, self.library.attribution()))


def lang(qs):
    """The language asked for: lang= (Pelias and Thereabouts), or none."""
    v = arg(qs, "lang").lower()
    return v if v and len(v) <= 12 and all(ch.isalnum() or ch == "-" for ch in v) else None


def arg(qs, name):
    return (qs.get(name) or [""])[0].strip()


def num(qs, name, default):
    v = arg(qs, name)
    if not v:
        return default
    try:
        return float(v)
    except ValueError:
        raise ValueError(f"{name} must be a number")


def coords(qs, lat_name, lon_name):
    try:
        lat, lon = float(arg(qs, lat_name)), float(arg(qs, lon_name))
    except ValueError:
        raise ValueError(f"{lat_name} and {lon_name} are required numbers")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("coordinates out of range")
    return lat, lon


def main():
    paths = [p for p in os.environ.get("THEREABOUTS_DATA", "/data").split(":") if p]
    host, _, port = os.environ.get("THEREABOUTS_LISTEN", "0.0.0.0:8080").rpartition(":")
    library = Library(paths)
    Handler.library = library
    Handler.keys = load_keys()
    for f, e in library.errors.items():
        print(f"skipping {f}: {e}", file=sys.stderr)
    print(f"Thereabouts {__version__}: {len(library.dbs)} database(s) from {', '.join(paths)}; "
          f"{'API keys required' if Handler.keys else 'NO API KEYS: open to anyone who can reach it'}; "
          f"listening on {host}:{port}", file=sys.stderr, flush=True)

    rescan = float(os.environ.get("THEREABOUTS_RESCAN", "60"))

    def rescan_loop():
        while True:
            time.sleep(rescan)
            library.scan()

    threading.Thread(target=rescan_loop, daemon=True).start()
    ThreadingHTTPServer((host or "0.0.0.0", int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main()
