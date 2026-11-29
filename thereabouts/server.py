"""Thereabouts: a small HTTP server answering "what venues are near here?" from venue
databases built by Geogrist (or anything writing docs/schema.md).

Settings (environment):
  THEREABOUTS_DATA        colon-separated database files or folders (searched for *.sqlite);
                          default /data
  THEREABOUTS_LISTEN      host:port, default 0.0.0.0:8080
  THEREABOUTS_USERS       a users file (JSON, written by the server): users, their API keys
                          and rate limits, managed on the web page at / (accounts.py).
                          Create the first admin with `python -m thereabouts user add NAME
                          --admin`, or set THEREABOUTS_ADMIN_PASSWORD for a user "admin"
                          created when the file has no users.
  THEREABOUTS_KEYS        comma-separated API keys without limits, and/or
  THEREABOUTS_KEYS_FILE   a file with one such key per line (# comments). Without keys or a
                          users file the server answers anyone: bind it to localhost or a
                          private network.
  THEREABOUTS_TRUST_PROXY the reverse proxy's addresses or networks, comma-separated: on
                          connections from them, the client address comes from
                          X-Forwarded-For (for per-address limits and sign-in throttling) and
                          X-Forwarded-Proto marks the cookie Secure. "1" trusts any client,
                          only for a server nothing but the proxy can reach.
  THEREABOUTS_RESCAN      seconds between looking for new or removed databases (60)
"""

import ipaddress
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, admin, hours, pelias
from .accounts import SESSION_SECONDS, Accounts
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
    accounts = None
    trust_proxy = None    # None, "any", or a list of ip_network (see parse_trusted)

    def log_message(self, fmt, *args):  # no coordinates in logs
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args if "%s" in fmt else fmt))

    def log_request(self, code="-", size="-"):
        path = urlparse(self.path).path
        sys.stderr.write(f"{self.log_date_time_string()} {self.command} {path} {code}\n")

    def send_json(self, status, body, headers=None):
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    # --- The web page for keys and users ------------------------------------------------

    def send_html(self, status, html, cookie=None):
        data = html.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, where, cookie=None):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def cookie(self, sid, max_age):
        secure = "; Secure" if self.from_proxy() and self.headers.get("X-Forwarded-Proto", "") == "https" else ""
        return f"thereabouts_session={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}"

    def current_session(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except Exception:
            return None, None
        sid = jar["thereabouts_session"].value if "thereabouts_session" in jar else None
        return sid, self.accounts.session(sid)

    def page_get(self, path):
        sid, session = self.current_session()
        if session is None:
            return self.send_html(200, admin.login_page())
        if path == "/login":
            return self.redirect("/")
        flash = session.pop("flash", {})
        status = self.library.status() if self.accounts.is_admin(session["login"]) else {}
        return self.send_html(200, admin.dashboard(self.accounts, session, status,
                                                   new_token=flash.get("token"), message=flash.get("error", "")))

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if self.accounts is None:
            return self.error(404, "no web page: set THEREABOUTS_USERS")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 16384:
            return self.error(413, "form too large")
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8", "replace")).items()}
        if path == "/login":
            sid = self.accounts.sign_in(form.get("login", "").strip(), form.get("password", ""), self.client_ip())
            if sid is None:
                return self.send_html(401, admin.login_page("Wrong login or password, or too many tries."))
            return self.redirect("/", self.cookie(sid, SESSION_SECONDS))
        sid, session = self.current_session()
        if session is None:
            return self.redirect("/login")
        if form.get("csrf") != session["csrf"]:
            return self.send_html(403, admin.page("Forbidden", "<p>The form expired. Reload the page.</p>"))
        login, accounts = session["login"], self.accounts
        is_admin = accounts.is_admin(login)
        try:
            if path == "/logout":
                accounts.sign_out(sid)
                return self.redirect("/login", self.cookie("", 0))
            if path == "/tokens":
                session["flash"] = {"token": accounts.add_token(login, form.get("label", ""))}
            elif path == "/tokens/delete":
                accounts.delete_token(form.get("token", ""), login)
            elif path == "/password":
                from .accounts import check_password
                if not check_password(form.get("current_password", ""), accounts.users[login]["password_hash"]):
                    raise ValueError("The current password is wrong.")
                accounts.set_password(login, form.get("new_password", ""))
            elif path in ("/users", "/users/delete", "/users/limits") and not is_admin:
                return self.send_html(403, admin.page("Forbidden", "<p>Only an admin can do that.</p>"))
            elif path == "/users":
                accounts.add_user(form.get("login", ""), form.get("password", ""), admin="admin" in form,
                                  per_second=int(form.get("rate_per_second") or 0),
                                  per_day=int(form.get("rate_per_day") or 0), by_ip=form.get("rate_by_ip") == "on")
            elif path == "/users/delete":
                if form.get("login") == login:
                    raise ValueError("You can't delete yourself.")
                accounts.delete_user(form.get("login", ""))
            elif path == "/users/limits":
                accounts.set_limits(form.get("login", ""), int(form.get("rate_per_second") or 0),
                                    int(form.get("rate_per_day") or 0), form.get("rate_by_ip") == "on")
            else:
                return self.error(404, "unknown form")
        except (ValueError, KeyError) as e:
            session["flash"] = {"error": str(e).strip("'") or "That didn't work."}
        except OSError as e:
            session["flash"] = {"error": f"Couldn't save the users file: {e.strerror}"}
        return self.redirect("/")

    def error(self, status, message):
        self.send_json(status, {"error": message})

    def from_proxy(self):
        """Whether this connection comes from a trusted reverse proxy."""
        return trusted(self.trust_proxy, self.client_address[0])

    def client_ip(self):
        """The client's address: from a trusted proxy, the rightmost X-Forwarded-For address
        that isn't itself a trusted proxy (proxies append the address they saw, so earlier
        entries are whatever the client sent); otherwise the connection's own."""
        if self.from_proxy():
            hops = [h.strip() for h in self.headers.get("X-Forwarded-For", "").split(",") if h.strip()]
            for hop in reversed(hops):
                if not trusted(self.trust_proxy, hop):
                    return hop
        return self.client_address[0]

    def check_key(self, qs):
        """(status, message, retry_after): 200 when the request may go ahead."""
        if not self.keys and self.accounts is None:
            return 200, "", 0
        given = (qs.get("key") or qs.get("api_key") or [""])[0]
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            given = auth[7:].strip()
        if given and given in self.keys:
            return 200, "", 0
        if self.accounts is not None:
            return self.accounts.check(given, self.client_ip())
        return 401, "missing or wrong API key", 0

    def do_GET(self):
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        path = url.path.rstrip("/") or "/"
        if path == "/health":
            return self.send_json(200, {"status": "ok", "databases": len(self.library.dbs)})
        if self.accounts is not None and path in ("/", "/login"):
            return self.page_get(path)
        status, message, retry = self.check_key(qs)
        if status != 200:
            if retry:
                return self.send_json(status, {"error": message}, {"Retry-After": str(retry)})
            return self.error(status, message)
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


def parse_trusted(value):
    """THEREABOUTS_TRUST_PROXY: proxy addresses or networks, comma-separated ("192.0.2.10",
    "10.0.0.0/24"); "1" trusts any client, for a server only a proxy can reach; empty: none."""
    value = (value or "").strip()
    if not value or value.lower() in ("0", "false", "no"):
        return None
    if value.lower() in ("1", "true", "yes", "any"):
        return "any"
    try:
        return [ipaddress.ip_network(v.strip(), strict=False) for v in value.split(",") if v.strip()]
    except ValueError as e:
        raise SystemExit(f"THEREABOUTS_TRUST_PROXY: {e}")


def trusted(setting, address):
    if setting is None:
        return False
    if setting == "any":
        return True
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in setting)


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
    Handler.trust_proxy = parse_trusted(os.environ.get("THEREABOUTS_TRUST_PROXY", ""))
    users = os.environ.get("THEREABOUTS_USERS")
    if users:
        Handler.accounts = Accounts(users)
        password = os.environ.get("THEREABOUTS_ADMIN_PASSWORD")
        if password and not Handler.accounts.users:
            Handler.accounts.add_user("admin", password, admin=True)
            print("created the admin user \"admin\" from THEREABOUTS_ADMIN_PASSWORD", file=sys.stderr)
    for f, e in library.errors.items():
        print(f"skipping {f}: {e}", file=sys.stderr)
    print(f"Thereabouts {__version__}: {len(library.dbs)} database(s) from {', '.join(paths)}; "
          f"{'API keys required' if Handler.keys or Handler.accounts else 'NO API KEYS: open to anyone who can reach it'}"
          f"{' (users file ' + users + ', web page at /)' if Handler.accounts else ''}; "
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
