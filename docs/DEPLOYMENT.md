# StockDesk deployment (M8.1)

This is a private-network deployment recipe, not a public Internet service. The
Python backend is still a small single-process HTTP server. The Compose recipe
binds its host port only to 127.0.0.1 and requires StockDesk authentication.
Keep your reverse proxy on the same host, or explicitly attach a trusted
containerized proxy to the Compose network and remove the host port mapping.
Do not connect untrusted containers to that network.

## Prepare on echo1 (not yet executed)

Clone/update the repository and create a private production configuration.
Use `python3 security.py` to generate the password hash (or generate it on your
workstation); copy the resulting line verbatim. Keep the existing Windows
.env and test database separate.

```sh
umask 077
cp .env.example .env.production
# Edit .env.production: EANDB_API_TOKEN, BILLINGO_API_KEY,
# STOCKDESK_PASSWORD_HASH, STOCKDESK_PUBLIC_ORIGIN=https://YOUR_ACTUAL_HOST
# Never commit credentials.
# The container runs as UID/GID 10001 and needs read access to the config.
sudo chown 10001:10001 .env.production
sudo chmod 600 .env.production
docker compose --env-file /dev/null config
docker compose --env-file /dev/null up -d --build
docker compose --env-file /dev/null ps
```

The --env-file /dev/null option prevents Compose from interpreting the
workstation .env or dollar signs in passwords/hashes. The actual production
file is mounted read-only and parsed by StockDesk itself. Container environment
forces the listening host, port, proxy mode and database path. A missing or
invalid password hash/origin causes startup refusal. The named volume stores the
database at /data/stockdesk.sqlite3; never use compose down -v on production.
The stock data remains local unless you explicitly migrate it.

## Reverse proxy

Use your existing trusted HTTPS reverse proxy. Preserve the exact public Host
and browser Origin; do not rewrite Host to localhost. Example location for
Nginx running on the host (inside an existing TLS vhost):

```nginx
location / {
    proxy_pass http://127.0.0.1:18787;
    proxy_set_header Host $http_host;
    proxy_set_header Origin $http_origin;
    proxy_http_version 1.1;
    client_max_body_size 3m;
    proxy_read_timeout 60s;
}
```

Configure the real DNS name, trusted certificate and access restrictions in
your existing infrastructure. Do not expose the HTTP listener to the Internet.
Verify through the actual HTTPS URL; login cookie and browser crypto APIs need
a secure context. The CI smoke test simulates proxy headers over local HTTP,
not TLS. A containerized reverse proxy needs a different network attachment;
localhost inside that proxy is not the Docker host. Do not widen the published
port to solve that issue.

## Updating

```sh
git pull --ff-only
docker compose --env-file /dev/null up -d --build
docker compose --env-file /dev/null ps
```

Back up the live database before updates. Online SQLite backup/restore tooling
is M8.2, not included yet. No multi-replica deployment; the app uses an
in-memory session store and process-level serialization. A restart signs users
out. Base image and dependency versions are not fully digest-pinned yet.
