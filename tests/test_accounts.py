"""Users, keys, rate limits and the web page (accounts.py, admin.py)."""

import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from thereabouts import accounts as acc_mod
from thereabouts.accounts import Accounts, check_password, hash_password
from thereabouts.server import Handler
from thereabouts.venues import Library
from tests import fixture


class AccountsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.acc = Accounts(os.path.join(self.tmp, "users.json"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_passwords(self):
        h = hash_password("hunter2")
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(check_password("hunter2", h))
        self.assertFalse(check_password("hunter3", h))
        self.assertFalse(check_password("x", "$2b$12$bcrypt-hash"))

    def test_file_is_private_and_reloaded(self):
        self.acc.add_user("a", "pw", admin=True)
        path = os.path.join(self.tmp, "users.json")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        other = Accounts(path)
        token = other.add_token("a", "site")
        self.assertEqual(self.acc.check(token, "1.2.3.4")[0], 200)  # picks up the other writer

    def test_limits(self):
        self.acc.add_user("u", "pw", per_second=2, per_day=3)
        t = self.acc.add_token("u")
        self.assertEqual(self.acc.check("wrong", "ip")[0], 401)
        self.assertEqual([self.acc.check(t, "ip")[0] for _ in range(3)], [200, 200, 429])
        self.assertEqual(self.acc.check(t, "ip")[2], 1)
        with mock.patch("time.time", return_value=time.time() + 1.5):
            self.assertEqual(self.acc.check(t, "ip")[0], 200)  # third of the day
            status, message, retry = self.acc.check(t, "ip")
        self.assertEqual((status, message), (429, "rate limit exceeded (per day)"))
        self.assertGreater(retry, 1)
        self.assertEqual(self.acc.used_today("u"), 3)

    def test_limits_by_ip(self):
        self.acc.add_user("u", "pw", per_second=1, by_ip=True)
        t = self.acc.add_token("u")
        self.assertEqual([self.acc.check(t, ip)[0] for ip in ("a", "b", "a")], [200, 200, 429])

    def test_delete_user_removes_keys_and_sessions(self):
        self.acc.add_user("u", "pw")
        t = self.acc.add_token("u", "x")
        sid = self.acc.sign_in("u", "pw", "ip")
        self.assertIsNotNone(self.acc.session(sid))
        self.acc.delete_user("u")
        self.assertEqual(self.acc.check(t, "ip")[0], 401)
        self.assertIsNone(self.acc.session(sid))
        self.assertEqual(self.acc.labels, {})

    def test_sign_in_throttled(self):
        self.acc.add_user("u", "pw")
        with mock.patch.object(acc_mod.time, "sleep"):
            for _ in range(acc_mod.LOGIN_FAILURES):
                self.assertIsNone(self.acc.sign_in("u", "nope", "9.9.9.9"))
            self.assertIsNone(self.acc.sign_in("u", "pw", "9.9.9.9"))   # refused even when right
            self.assertIsNotNone(self.acc.sign_in("u", "pw", "8.8.8.8"))

    def test_token_owner(self):
        self.acc.add_user("a", "pw")
        self.acc.add_user("b", "pw")
        t = self.acc.add_token("a")
        self.assertFalse(self.acc.delete_token(t, "b"))
        self.assertTrue(self.acc.delete_token(t, "a"))


class WebPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        fixture.build(os.path.join(cls.tmp, "venues.sqlite"))
        cls.acc = Accounts(os.path.join(cls.tmp, "users.json"))
        cls.acc.add_user("root", "adminpw", admin=True)
        cls.acc.add_user("user", "userpw")

        class H(Handler):
            pass
        H.library, H.keys, H.accounts = Library([os.path.join(cls.tmp, "venues.sqlite")]), set(), cls.acc
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        shutil.rmtree(cls.tmp)

    def request(self, path, form=None, cookie=None):
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        req = urllib.request.Request(self.base + path, data=data)
        if cookie:
            req.add_header("Cookie", cookie)

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        opener = urllib.request.build_opener(NoRedirect)
        try:
            r = opener.open(req)
            return r.status, r.headers, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode()

    def sign_in(self, login, password):
        status, headers, _ = self.request("/login", {"login": login, "password": password})
        self.assertEqual(status, 303)
        cookie = headers["Set-Cookie"].split(";")[0]
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        page = self.request("/", cookie=cookie)[2]
        csrf = page.split('name="csrf" value="')[1].split('"')[0]
        return cookie, csrf, page

    def test_api_needs_a_key_once_a_users_file_is_set(self):
        self.assertEqual(self.request("/v1/nearby?lat=40&lon=-75")[0], 401)
        self.assertEqual(self.request("/health")[0], 200)

    def test_sign_in_and_keys(self):
        self.assertIn("Sign in", self.request("/")[2])
        with mock.patch.object(acc_mod.time, "sleep"):
            self.assertEqual(self.request("/login", {"login": "user", "password": "bad"})[0], 401)
        cookie, csrf, page = self.sign_in("user", "userpw")
        self.assertNotIn("<h2>Users</h2>", page)
        self.assertEqual(self.request("/tokens", {"label": "x"}, cookie)[0], 403)  # no CSRF token
        self.assertEqual(self.request("/tokens", {"label": "blog", "csrf": csrf}, cookie)[0], 303)
        page = self.request("/", cookie=cookie)[2]
        token = page.split("New key: <code>")[1].split("<")[0]
        self.assertEqual(self.request(f"/v1/nearby?lat=40&lon=-75&key={token}")[0], 200)
        self.assertNotIn("New key", self.request("/", cookie=cookie)[2])
        self.assertEqual(self.request("/users", {"login": "x", "password": "y", "csrf": csrf}, cookie)[0], 403)
        self.request("/tokens/delete", {"token": token, "csrf": csrf}, cookie)
        self.assertEqual(self.request(f"/v1/nearby?lat=40&lon=-75&key={token}")[0], 401)

    def test_admin_adds_user_with_limits(self):
        cookie, csrf, page = self.sign_in("root", "adminpw")
        self.assertIn("<h2>Users</h2>", page)
        self.assertIn("<h2>Databases</h2>", page)
        self.request("/users", {"login": "limited", "password": "pw", "rate_per_second": "1",
                                "rate_per_day": "0", "csrf": csrf}, cookie)
        self.assertEqual(self.acc.users["limited"]["rate_per_second"], 1)
        self.request("/users/limits", {"login": "limited", "rate_per_second": "0", "rate_per_day": "10",
                                       "rate_by_ip": "on", "csrf": csrf}, cookie)
        self.assertEqual((self.acc.users["limited"]["rate_per_day"], self.acc.users["limited"]["rate_by_ip"]), (10, True))
        self.request("/users/delete", {"login": "limited", "csrf": csrf}, cookie)
        self.assertNotIn("limited", self.acc.users)
        status, headers, _ = self.request("/logout", {"csrf": csrf}, cookie)
        self.assertEqual(status, 303)
        self.assertIn("Sign in", self.request("/", cookie=cookie)[2])


if __name__ == "__main__":
    unittest.main()


class Proxy(unittest.TestCase):
    def handler(self, setting, peer, forwarded=None, proto=None):
        from thereabouts.server import Handler as H
        h = H.__new__(H)
        h.trust_proxy = setting
        h.client_address = (peer, 1234)
        headers = {}
        if forwarded is not None:
            headers["X-Forwarded-For"] = forwarded
        if proto is not None:
            headers["X-Forwarded-Proto"] = proto
        h.headers = headers
        return h

    def test_parse(self):
        from thereabouts.server import parse_trusted
        self.assertIsNone(parse_trusted(""))
        self.assertEqual(parse_trusted("1"), "any")
        self.assertEqual(len(parse_trusted("10.1.1.5, 192.168.0.0/24")), 2)
        with self.assertRaises(SystemExit):
            parse_trusted("not-an-address")

    def test_only_the_proxy_is_believed(self):
        from thereabouts.server import parse_trusted
        proxy = parse_trusted("10.1.1.5")
        # Through the proxy: the address it appended, not what the client claimed before it.
        self.assertEqual(self.handler(proxy, "10.1.1.5", "6.6.6.6, 203.0.113.9").client_ip(), "203.0.113.9")
        # Straight to the port, with a made-up header: the connection's own address.
        self.assertEqual(self.handler(proxy, "10.1.1.77", "203.0.113.9").client_ip(), "10.1.1.77")
        self.assertEqual(self.handler(None, "10.1.1.5", "203.0.113.9").client_ip(), "10.1.1.5")
        self.assertEqual(self.handler(proxy, "::ffff:10.1.1.5", "203.0.113.9").client_ip(), "203.0.113.9")

    def test_secure_cookie_only_via_proxy(self):
        from thereabouts.server import parse_trusted
        proxy = parse_trusted("10.1.1.5")
        self.assertIn("Secure", self.handler(proxy, "10.1.1.5", proto="https").cookie("x", 60))
        self.assertNotIn("Secure", self.handler(proxy, "10.1.1.77", proto="https").cookie("x", 60))
