# Backup and recovery (M8.2)

The backup command uses SQLite's online backup API (not a raw copy of the active database). Each timestamped bundle has database.sqlite3 and manifest.json with SHA-256, byte count and table counts. SQLite integrity and foreign-key checks run before publication and again during verification. Bundles contain confidential business data, not API configuration. Hashes detect accidental corruption, not malicious tampering. No encryption or automatic deletion is implemented.

## Docker (from deployment directory)

Initialize the app using the M8.2 image first.

    docker compose --env-file /dev/null exec -T stockdesk python backup.py create

Copy the printed /backups/stockdesk-... path. Verify:

    docker compose --env-file /dev/null exec -T stockdesk python backup.py verify /backups/stockdesk-...

Backups live in a distinct named volume. This is not off-host disaster recovery; copy verified bundles to encrypted off-host storage, restrict access, and separately protect .env.production. Never use down -v. Keep multiple historical snapshots.

## Daily automation on echo1

Example host cron entry, for the account already authorized to operate Docker. Replace /actual/StockDesk with the actual absolute deployment path. Install only after deployment and a successful manual recovery drill. Schedule 02:15 host local time.

    15 2 * * * cd /actual/StockDesk && docker compose --env-file /dev/null exec -T stockdesk python backup.py create

Configure cron mail or external failure monitoring and check disk space. No automated pruning; choose a retention policy after off-host copies are verified. No timer is installed by this repository.

## Offline restore

Stop all StockDesk instances and any external SQLite writers. Restore refuses if the cooperative process lock is held, or SQLite journal/WAL sidecars exist. Do not delete sidecars to bypass the check. Resolve SQLite recovery separately if needed. The lock cannot detect non-cooperating external database programs. Existing database replacement is explicit and preserves the original bytes next to the database before atomic replacement; the original may be corrupt, so the preserved copy is not represented as a verified backup. Restore a verified bundle into a separate test database first when possible.

    docker compose --env-file /dev/null stop stockdesk
    docker compose --env-file /dev/null run --rm --no-deps stockdesk python backup.py restore /backups/stockdesk-... --replace --confirm-offline
    docker compose --env-file /dev/null up -d --wait

Review stock, invoices and label queue before resuming business. Restoring rolls back all activity after the snapshot; printed labels and fiscal actions outside StockDesk cannot be undone. Sessions are not restored. Do not overwrite or delete the preserved pre-restore file until reconciled.

## Windows/local

    python backup.py create --directory backups
    python backup.py verify backups/stockdesk-...
    python backup.py --db recovery-test.sqlite3 restore backups/stockdesk-... --confirm-offline

The last command targets a new file, not your live database. For replacing the live file, stop the server, specify the correct --db path (or rely on .env), and add --replace. CLI supports initialized M8 schema snapshots; older databases should be migrated using the appropriate application before backing up with this tool. No credentials in Git, no external calls.
