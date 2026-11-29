# Changelog

Thereabouts is in beta: the API may change before 1.0.0. The database schema (version 1)
is stable from 1.0.0-beta.1.

## Unreleased

- `THEREABOUTS_TRUST_PROXY` takes the proxy's addresses or networks: forwarded headers are believed only on connections from them, and the client address is the last `X-Forwarded-For` entry that isn't a listed proxy. Before, `1` believed every client's header and took its first entry, so a client could pick its address to get around per-address limits and sign-in throttling. `1` still trusts everyone, for a server only a proxy can reach.

## 1.0.0-beta.1 (2026-11-29)

First public beta. The database schema, version 1, is now stable (docs/schema.md).

## 0.6.0

- Users, API keys and rate limits (`THEREABOUTS_USERS`), with a web page at `/` to sign in, create and delete keys, and (for admins) manage users and their limits. Over a limit the API answers 429 with `Retry-After`. Command line: `python -m thereabouts user ...` and `key ...`. Keys from `THEREABOUTS_KEYS` keep working, without limits.
- `THEREABOUTS_TRUST_PROXY` for the client address behind a reverse proxy.
- A GitHub Actions workflow: tests on Python 3.10 to 3.13, and the Docker image.

## 0.5.1

- Of two large venues you're inside, the smaller ranks first (a theme park above the resort around it).
- `/v1/status` picks up a replaced database before any query does.

## 0.5.0

- `/v1/venue/{uid}/children`, and `ancestors` on `/v1/venue/{uid}`.

## 0.4.0

- `lang=` on every endpoint: names in the requested language, with the local name in `local-name`.

## 0.3.0

- Duplicate venues are folded into the better-ranked one, with their IDs in `aliases`.
- `/v1/venue/{uid}` finds a venue by an alias.

## 0.2.0

- Closed venues (`status`), hidden unless `closed=1`. `/v1/venue/{uid}` always shows them.

## 0.1.1

- A large venue you're inside stays in the nearby list (its distance is capped at half the radius).

## 0.1.0

- `/v1/nearby`, `/v1/containing`, `/v1/venue/{uid}`, `/v1/status`, `/health` and a Pelias-compatible subset, from SQLite databases built by Geogrist.
