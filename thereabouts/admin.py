"""The web page for API keys and users, after traccar-geocoder's: sign in, see today's use,
create and delete your keys, and, as an admin, add users with limits.

Self-contained HTML (nothing loaded from elsewhere). Changes are POST forms carrying the
session's CSRF token, and the session cookie is HttpOnly and SameSite=Strict.
"""

from html import escape

STYLE = """
:root { color-scheme: light dark; --bg: #fff; --fg: #1f2933; --muted: #6b7280; --line: #e5e7eb;
        --card: #f9fafb; --accent: #1d6fdc; --danger: #c0392b; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111827; --fg: #e5e7eb; --muted: #9ca3af; --line: #374151; --card: #1f2937;
          --accent: #60a5fa; --danger: #f87171; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
       font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 60rem; margin: 0 auto; padding: 1.5rem 1rem 3rem; }
nav { display: flex; justify-content: space-between; align-items: center; margin-bottom: 1.5rem; }
nav strong { font-size: 1.15rem; }
nav span { color: var(--muted); margin-right: 1rem; }
section { background: var(--card); border: 1px solid var(--line); border-radius: .5rem;
          padding: 1rem 1.25rem; margin-bottom: 1.25rem; }
h2 { font-size: 1.05rem; margin: 0 0 .75rem; }
table { width: 100%; border-collapse: collapse; margin-top: .75rem; }
th, td { text-align: left; padding: .45rem .5rem; border-top: 1px solid var(--line); vertical-align: middle; }
th { color: var(--muted); font-weight: 600; font-size: .9rem; }
td code { word-break: break-all; }
td.act { width: 1%; white-space: nowrap; }
form.row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin: 0; }
form.inline { display: inline; margin: 0; }
input, select, button { font: inherit; padding: .4rem .6rem; border: 1px solid var(--line);
                        border-radius: .35rem; background: var(--bg); color: var(--fg); }
input[type=number] { width: 7rem; }
button { background: var(--accent); border-color: var(--accent); color: #fff; cursor: pointer; }
button.link { background: none; border: none; color: var(--danger); padding: 0; }
button.quiet { background: none; color: var(--accent); }
.note { color: var(--muted); font-size: .9rem; margin: .5rem 0 0; }
.error { color: var(--danger); }
.new { background: color-mix(in srgb, var(--accent) 12%, transparent); padding: .6rem .8rem;
       border-radius: .35rem; margin: .5rem 0 0; }
.login { max-width: 22rem; margin: 4rem auto; }
.login label { display: block; margin-bottom: .75rem; }
.login input { width: 100%; margin-top: .25rem; }
details summary { cursor: pointer; color: var(--accent); }
"""


def page(title, body):
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<meta name=\"robots\" content=\"noindex\"><title>{escape(title)}</title>"
            f"<style>{STYLE}</style></head><body><main>{body}</main></body></html>")


def login_page(message=""):
    error = f"<p class=\"error\">{escape(message)}</p>" if message else ""
    return page("Sign in - Thereabouts", f"""
<section class="login">
  <h2>Thereabouts</h2>
  <form method="post" action="/login">
    <label>Login <input name="login" autocomplete="username" required autofocus></label>
    <label>Password <input type="password" name="password" autocomplete="current-password" required></label>
    <button type="submit">Sign in</button>
  </form>
  {error}
</section>""")


def _csrf(session):
    return f"<input type=\"hidden\" name=\"csrf\" value=\"{escape(session['csrf'])}\">"


def dashboard(accounts, session, library_status, new_token=None, message=""):
    login = session["login"]
    admin = accounts.is_admin(login)
    csrf = _csrf(session)
    user = accounts.users.get(login, {})

    rows = "".join(
        f"<tr><td><code>{escape(t)}</code></td><td>{escape(label)}</td><td class=\"act\">"
        f"<form class=\"inline\" method=\"post\" action=\"/tokens/delete\">{csrf}"
        f"<input type=\"hidden\" name=\"token\" value=\"{escape(t)}\">"
        f"<button class=\"link\" type=\"submit\">Delete</button></form></td></tr>"
        for t, label in accounts.tokens_of(login)) or "<tr><td colspan=\"3\" class=\"note\">No keys yet.</td></tr>"
    fresh = f"<p class=\"new\">New key: <code>{escape(new_token)}</code></p>" if new_token else ""
    error = f"<p class=\"error\">{escape(message)}</p>" if message else ""

    def limit(n):
        return f"{n:,}" if n else "none"

    users = ""
    if admin:
        user_rows = ""
        for name, u in sorted(accounts.users.items()):
            delete = "" if name == login else (
                f"<form class=\"inline\" method=\"post\" action=\"/users/delete\">{csrf}"
                f"<input type=\"hidden\" name=\"login\" value=\"{escape(name)}\">"
                f"<button class=\"link\" type=\"submit\">Delete</button></form>")
            keys = sum(1 for owner in accounts.tokens.values() if owner == name)
            user_rows += (
                f"<tr><td>{escape(name)}</td><td>{'Admin' if u.get('admin') else 'User'}</td><td>{keys}</td>"
                f"<td>{accounts.used_today(name):,}</td>"
                f"<td><form class=\"row\" method=\"post\" action=\"/users/limits\">{csrf}"
                f"<input type=\"hidden\" name=\"login\" value=\"{escape(name)}\">"
                f"<input type=\"number\" name=\"rate_per_second\" min=\"0\" value=\"{u.get('rate_per_second', 0)}\" "
                f"title=\"Requests per second (0: none)\">"
                f"<input type=\"number\" name=\"rate_per_day\" min=\"0\" value=\"{u.get('rate_per_day', 0)}\" "
                f"title=\"Requests per day (0: none)\">"
                f"<select name=\"rate_by_ip\"><option value=\"\">By user</option>"
                f"<option value=\"on\"{' selected' if u.get('rate_by_ip') else ''}>By IP</option></select>"
                f"<button class=\"quiet\" type=\"submit\">Save</button></form></td>"
                f"<td class=\"act\">{delete}</td></tr>")
        users = f"""
<section>
  <h2>Users</h2>
  <form class="row" method="post" action="/users">{csrf}
    <input name="login" placeholder="Login" required>
    <input type="password" name="password" placeholder="Password" autocomplete="new-password" required>
    <input type="number" name="rate_per_second" min="0" value="0" title="Requests per second (0: none)">
    <input type="number" name="rate_per_day" min="0" value="0" title="Requests per day (0: none)">
    <select name="rate_by_ip"><option value="">By user</option><option value="on">By IP</option></select>
    <label><input type="checkbox" name="admin"> Admin</label>
    <button type="submit">Add user</button>
  </form>
  <p class="note">Limits: requests per second and per day, 0 for none, counted per user or per user and
  client address ("By IP"). Counts start again when the server restarts.</p>
  <table><thead><tr><th>Login</th><th>Role</th><th>Keys</th><th>Today</th><th>Limits (second, day)</th><th></th></tr></thead>
  <tbody>{user_rows}</tbody></table>
</section>"""

    dbs = library_status.get("databases", [])
    db_rows = "".join(
        f"<tr><td>{escape(str(d.get('path')))}</td><td>{int(d.get('count') or 0):,}</td>"
        f"<td>{escape(str(d.get('built_at') or ''))}</td></tr>" for d in dbs)
    databases = f"""
<section>
  <h2>Databases</h2>
  <table><thead><tr><th>File</th><th>Venues</th><th>Built</th></tr></thead><tbody>{db_rows}</tbody></table>
</section>""" if admin else ""

    return page("Thereabouts", f"""
<nav><strong>Thereabouts</strong>
  <div><span>{escape(login)} · today {accounts.used_today(login):,} requests ·
  limits {limit(user.get('rate_per_second', 0))}/s, {limit(user.get('rate_per_day', 0))}/day</span>
  <form class="inline" method="post" action="/logout">{csrf}<button class="quiet" type="submit">Sign out</button></form></div>
</nav>
{error}
<section>
  <h2>API keys</h2>
  <form class="row" method="post" action="/tokens">{csrf}
    <input name="label" placeholder="Label (optional, e.g. the site)" maxlength="80">
    <button type="submit">Create key</button>
  </form>
  {fresh}
  <table><thead><tr><th>Key</th><th>Label</th><th></th></tr></thead><tbody>{rows}</tbody></table>
  <p class="note">Send a key as <code>key=</code> in the query or as <code>Authorization: Bearer KEY</code>.</p>
</section>
{users}
{databases}
<section>
  <details><summary>Change password</summary>
  <form class="row" method="post" action="/password" style="margin-top:.75rem">{csrf}
    <input type="password" name="current_password" placeholder="Current password" autocomplete="current-password" required>
    <input type="password" name="new_password" placeholder="New password" autocomplete="new-password" required>
    <button type="submit">Change password</button>
  </form></details>
</section>""")
