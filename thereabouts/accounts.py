"""Users, API keys and rate limits, kept in a JSON file (THEREABOUTS_USERS).

The layout follows traccar-geocoder's geocoder.json: users by login, each with a password
hash, an admin flag and limits, and API keys ("tokens") pointing at their user:

  {"users": {"alice": {"password_hash": "scrypt$...", "admin": true,
                       "rate_per_second": 0, "rate_per_day": 0, "rate_by_ip": false}},
   "tokens": {"3f9c...": "alice"},
   "labels": {"3f9c...": "example.com"}}

Passwords are hashed with scrypt (Python's standard library), so the file can't share
traccar-geocoder's bcrypt hashes. A limit of 0 means none. Limits count per user, or per
user and client IP address with rate_by_ip. Counts are kept in memory and start again
when the server restarts.
"""

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time

SCRYPT = (2 ** 14, 8, 1)  # n, r, p
SESSION_SECONDS = 12 * 3600
LOGIN_FAILURES = 10        # per client IP address within LOGIN_WINDOW, then refused
LOGIN_WINDOW = 15 * 60


def hash_password(password):
    n, r, p = SCRYPT
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${digest.hex()}"


def check_password(password, stored):
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(digest) // 2)
        return hmac.compare_digest(got.hex(), digest)
    except (ValueError, TypeError):
        return False


class Accounts:
    """The users file, with in-memory rate counts, sessions and sign-in failures."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.users, self.tokens, self.labels = {}, {}, {}
        self.mtime = None
        self.counts = {}       # limit key -> [second, count in it, day, count in it]
        self.today = {}        # login -> [day, requests]
        self.sessions = {}     # session id -> {"login", "expires", "csrf"}
        self.failures = {}     # client IP -> [times]
        self.load()

    # --- File ------------------------------------------------------------------------

    def load(self):
        with self.lock:
            try:
                st = os.stat(self.path)
            except FileNotFoundError:
                self.users, self.tokens, self.labels, self.mtime = {}, {}, {}, None
                return
            if st.st_mtime == self.mtime:
                return
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.users = data.get("users", {})
            self.tokens = data.get("tokens", {})
            self.labels = data.get("labels", {})
            self.mtime = st.st_mtime

    def save(self):
        with self.lock:
            folder = os.path.dirname(os.path.abspath(self.path))
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".users-", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"users": self.users, "tokens": self.tokens, "labels": self.labels}, fh, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self.mtime = os.stat(self.path).st_mtime

    # --- Users and keys ---------------------------------------------------------------

    def add_user(self, login, password, admin=False, per_second=0, per_day=0, by_ip=False):
        login = login.strip()
        if not login or not password:
            raise ValueError("a login and a password are needed")
        with self.lock:
            self.load()
            if login in self.users:
                raise ValueError(f"{login} exists")
            self.users[login] = {"password_hash": hash_password(password), "admin": bool(admin),
                                 "rate_per_second": int(per_second), "rate_per_day": int(per_day),
                                 "rate_by_ip": bool(by_ip)}
            self.save()

    def set_limits(self, login, per_second, per_day, by_ip):
        with self.lock:
            self.load()
            user = self.users[login]
            user.update({"rate_per_second": max(0, int(per_second)), "rate_per_day": max(0, int(per_day)),
                         "rate_by_ip": bool(by_ip)})
            self.save()

    def set_password(self, login, password):
        if not password:
            raise ValueError("an empty password")
        with self.lock:
            self.load()
            self.users[login]["password_hash"] = hash_password(password)
            self.save()

    def delete_user(self, login):
        with self.lock:
            self.load()
            self.users.pop(login, None)
            for token in [t for t, owner in self.tokens.items() if owner == login]:
                self.tokens.pop(token)
                self.labels.pop(token, None)
            self.sessions = {k: s for k, s in self.sessions.items() if s["login"] != login}
            self.save()

    def add_token(self, login, label=""):
        with self.lock:
            self.load()
            if login not in self.users:
                raise ValueError(f"no user {login}")
            token = secrets.token_hex(16)
            self.tokens[token] = login
            if label.strip():
                self.labels[token] = label.strip()[:80]
            self.save()
            return token

    def delete_token(self, token, login=None):
        """Delete a key; with login, only if it belongs to that user."""
        with self.lock:
            self.load()
            if token in self.tokens and (login is None or self.tokens[token] == login):
                self.tokens.pop(token)
                self.labels.pop(token, None)
                self.save()
                return True
            return False

    def tokens_of(self, login):
        with self.lock:
            return [(t, self.labels.get(t, "")) for t, owner in sorted(self.tokens.items()) if owner == login]

    # --- Requests ---------------------------------------------------------------------

    def check(self, token, ip):
        """(status, message, retry_after) for an API request with this key: (200, login, 0)
        when allowed, 401 for a wrong key, 429 over a limit."""
        with self.lock:
            self.load()
            login = self.tokens.get(token or "")
            user = self.users.get(login or "")
            if user is None:
                return 401, "missing or wrong API key", 0
            now = time.time()
            second, day = int(now), int(now // 86400)
            key = f"{login}:{ip}" if user.get("rate_by_ip") else login
            c = self.counts.setdefault(key, [second, 0, day, 0])
            if c[0] != second:
                c[0], c[1] = second, 0
            if c[2] != day:
                c[2], c[3] = day, 0
            per_second, per_day = user.get("rate_per_second", 0), user.get("rate_per_day", 0)
            if per_second and c[1] >= per_second:
                return 429, "rate limit exceeded (per second)", 1
            if per_day and c[3] >= per_day:
                return 429, "rate limit exceeded (per day)", int((day + 1) * 86400 - now) + 1
            c[1] += 1
            c[3] += 1
            t = self.today.setdefault(login, [day, 0])
            if t[0] != day:
                t[0], t[1] = day, 0
            t[1] += 1
            return 200, login, 0

    def used_today(self, login):
        with self.lock:
            t = self.today.get(login)
            return t[1] if t and t[0] == int(time.time() // 86400) else 0

    # --- Signing in ------------------------------------------------------------------

    def sign_in(self, login, password, ip):
        """A new session id, or None. Refused for an IP with too many recent failures."""
        now = time.time()
        with self.lock:
            self.load()
            recent = [t for t in self.failures.get(ip, []) if now - t < LOGIN_WINDOW]
            if len(recent) >= LOGIN_FAILURES:
                self.failures[ip] = recent
                return None
            user = self.users.get(login)
        if user is not None and check_password(password, user.get("password_hash", "")):
            sid = secrets.token_hex(32)
            with self.lock:
                self.sessions[sid] = {"login": login, "expires": now + SESSION_SECONDS,
                                      "csrf": secrets.token_hex(16)}
                self.failures.pop(ip, None)
            return sid
        with self.lock:
            self.failures[ip] = recent + [now]
        time.sleep(1)  # slows guessing
        return None

    def session(self, sid):
        """The session dict for a valid, unexpired session id whose user still exists."""
        with self.lock:
            s = self.sessions.get(sid or "")
            if s is None:
                return None
            if s["expires"] < time.time() or s["login"] not in self.users:
                self.sessions.pop(sid, None)
                return None
            return s

    def sign_out(self, sid):
        with self.lock:
            self.sessions.pop(sid or "", None)

    def is_admin(self, login):
        with self.lock:
            return bool(self.users.get(login, {}).get("admin"))
