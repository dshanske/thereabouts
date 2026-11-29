# Thereabouts

A small, self-hosted venue server: "what places are near here?" for check-ins and posts, without sending your location to a commercial places API. It answers from SQLite venue databases built from open data (OpenStreetMap, optionally Overture Maps places) by [Geogrist](https://github.com/dshanske/geogrist), or by anything that writes the [schema](docs/schema.md).

- **Nearby venues**, ranked by closeness, prominence, whether you're inside the venue's outline, and, given a local time, whether it was open then. Name search by word prefixes.
- **Containing venues**: the café, the mall it's in and the park around it, smallest first.
- **Names in the client's language** (`lang=en`) where the database has them, with the local name alongside.
- **Closed venues**, when the database holds them, only when asked for (`closed=1`), for posts about the past.
- **Venues inside venues**: each venue's parent and ancestors (the shop, its terminal, the airport), and the children of a venue.
- **Full details** of a venue: address, website, phone, Wikidata, opening hours, names in other languages, its outline and the venue it's part of.
- **A Pelias-compatible subset**, so clients with a Pelias venue provider (such as Simple Location) can use it unchanged.

It is a single Python program using only the standard library: about 45 MB of memory, under 20 ms per query (measured on a Berlin database of 110,000 venues), and a container with nothing to install. Several databases (regions) can be served at once, and a database replaced on disk is picked up on the next request, without a restart.

Licensed under the Apache License 2.0. The data keeps its own licenses: OpenStreetMap is ODbL, Overture places are CDLA-Permissive-2.0. Show the `attribution` each answer carries.

## Trying it

Thereabouts is in beta. Two ways to try it:

- **Run it yourself** (below), with databases you build with [Geogrist](https://github.com/dshanske/geogrist).
- **Ask for a key to the test instance**, which serves the US Northeast and Florida plus a changing set of regions elsewhere (currently Berlin, Greater London, Ireland, Bulgaria, Israel and Southern California). Open an issue with the "Test key request" template. Don't post personal details there; the key is arranged privately. Test keys have rate limits. Requests to the test instance carry coordinates to its server, which doesn't log them.

Feedback, especially places it missed or ranked badly, is welcome as issues.

## Running it

```sh
docker build -t thereabouts .
docker run -d --name thereabouts -p 127.0.0.1:3040:8080 \
    -v /path/to/venues:/data:ro -e THEREABOUTS_KEYS=change-me thereabouts
curl "http://127.0.0.1:3040/v1/nearby?lat=52.5212&lon=13.3963&key=change-me"
```

Without Docker: `python3 -m thereabouts` (Python 3.10 or later, with SQLite's R*Tree and FTS5, which standard builds include).

| Setting | Default | |
|---|---|---|
| `THEREABOUTS_DATA` | `/data` | colon-separated database files, or folders searched for `*.sqlite` |
| `THEREABOUTS_LISTEN` | `0.0.0.0:8080` | address and port |
| `THEREABOUTS_USERS` | none | a users file: users, their API keys and rate limits, managed on the web page (below) |
| `THEREABOUTS_ADMIN_PASSWORD` | none | with a users file that has no users, create the admin user `admin` with this password |
| `THEREABOUTS_KEYS` | none | comma-separated API keys without limits |
| `THEREABOUTS_KEYS_FILE` | none | a file of such keys, one per line (`#` comments) |
| `THEREABOUTS_TRUST_PROXY` | none | the reverse proxy's addresses or networks, comma-separated (`192.0.2.10`, `10.0.0.0/24`): on connections from them, the client address comes from `X-Forwarded-For` (for per-address limits and sign-in throttling) and `X-Forwarded-Proto: https` marks the cookie `Secure`. `1` trusts every client, only for a server nothing but the proxy can reach |
| `THEREABOUTS_RESCAN` | `60` | seconds between looking for added or removed databases |

Without keys or a users file, anyone who can reach the server can query it: bind it to localhost or a private network. Request logs record the endpoint and status only, never coordinates.

### Users, API keys and rate limits

With `THEREABOUTS_USERS` set, the server keeps users in that file (JSON; the server writes it, so its folder must be writable by the container's user, `nobody`, uid 65534). It follows traccar-geocoder's model and its web page:

- **Users** sign in at `http://HOST:PORT/` and create and delete their own **API keys**, with an optional label (the site using it). They see how many requests they made today.
- **Admins** also add and delete users and set each one's **rate limits**: requests per second and per day (0: none), counted per user, or per user and client address ("By IP"). Over a limit the API answers `429` with `Retry-After`. Counts are kept in memory and start again when the server restarts.
- Create the first admin from the command line, or with `THEREABOUTS_ADMIN_PASSWORD` when the file is empty:

```sh
docker exec -it thereabouts python -m thereabouts user add NAME --admin     # asks for the password
docker exec thereabouts python -m thereabouts key add NAME --label example.com
docker exec thereabouts python -m thereabouts user list     # also: user delete|password|limits, key list|delete
```

Passwords are hashed with scrypt; sessions last 12 hours; a client address is refused after 10 wrong sign-ins in 15 minutes. The page loads nothing from elsewhere, its forms carry a per-session token, and its cookie is `HttpOnly` and `SameSite=Strict` (and `Secure` behind an HTTPS proxy listed in `THEREABOUTS_TRUST_PROXY` that sends `X-Forwarded-Proto`). Forwarded headers are believed only from those proxies, and the client address is the last one in `X-Forwarded-For` that isn't a listed proxy, so a client can't choose its own by sending the header. Serve it over HTTPS (a reverse proxy) if it's reachable beyond your network. Keys from `THEREABOUTS_KEYS` and `THEREABOUTS_KEYS_FILE` keep working alongside, without limits.

See `examples/docker-compose.yml` for serving two Geogrist servers' databases from one container.

## API

`/v1/nearby`, `/v1/containing`, `/v1/venue/{uid}`, `/v1/venue/{uid}/children`, `/v1/status`, `/health`, and the Pelias-compatible `/pelias/v1/reverse` and `/pelias/v1/search`. See [docs/api.md](docs/api.md).

## Building databases

With Geogrist, set `venues = true` on a server in its `pipeline.toml`; each part can be turned off:

| Setting | Default | |
|---|---|---|
| `venue_sources` | `["osm", "overture"]` | |
| `venue_outlines` | `true` | outlines, containing queries and the venue hierarchy |
| `venue_hours` | `true` | opening hours |
| `venue_extra_kinds` | `true` | airports, stations, peaks, beaches, squares, national parks, named buildings |
| `venue_ranking` | `true` | prominence and Overture confidence |
| `venue_details` | `true` | Wikidata, brand, cuisine, socials, email, names in other languages |
| `venue_closed` | `false` | also closed venues (OSM `disused:`/`was:` objects, Overture places marked closed), which the API shows only with `closed=1` |

## Running it unattended

- **Rebuilds need no restart.** A database replaced on disk (a new file renamed over the old one) is used from the next request, and new or removed files are noticed within `THEREABOUTS_RESCAN` seconds. Restart or recreate the container only for a new Thereabouts image (`docker compose up -d thereabouts` does nothing when the image hasn't changed, so a nightly job can always run it).
- **Mount the databases read-only** (`:ro`); the server never writes them.
- **Limits.** It needs little: about 25–50 MB of memory serving two databases with 3.6 million venues. A cap such as `mem_limit: 256m` is safe if you want one. Give it no CPU limit, since queries are short. The memory that matters is the operating system's file cache for the databases (see below), which a container limit doesn't count.
- **Health.** The image has a healthcheck on `/health`, which needs no key, so `docker ps` shows whether it is up and how many databases it serves.
- **Exposure.** Bind it to localhost or a private network, or put it behind a reverse proxy with HTTPS. Keys travel in the query string or a header, and requests carry coordinates.
- **Backups.** Only the users file (`THEREABOUTS_USERS`) and the keys file (`THEREABOUTS_KEYS_FILE`) are worth backing up. The databases are rebuilt by their builder.

## Storage and memory

The server itself uses about 50 MB of memory, whatever the size of its databases. Queries read the database files, so RAM the operating system can use as file cache, ideally the size of the databases, and an SSD keep them fast. Database sizes are about 0.5 KB per venue. Built by Geogrist with its default settings, as estimated from a November 2026 deployment (±30%; Geogrist's README has the details):

| Region | Venues | Database |
|---|---|---|
| US Northeast and Florida (measured) | 2.2 million | 1.05 GB |
| United States | ~9.5 million | ~5 GB |
| Europe | ~18 million | ~9 GB |
| Planet | ~50 million | ~25 GB |

With closed venues, add about 3%.

## Testing

```sh
python3 -m unittest -v
```
