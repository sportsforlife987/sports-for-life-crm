# PostgreSQL migration and local operation

Status: local cutover completed on 16 November 2026. The website uses PostgreSQL database `sfl_crm` on `127.0.0.1:55432`. It has not been deployed to Vercel or a hosted database.

The frozen final import verified 29 tables and 1,378,442 total rows across reference/live/report schemas. These include activity caches and history, not 1.3 million distinct leads. Application smoke checks returned 49,044 current leads, 214,376 live history rows, all three saved reports, and a matching Sports Flow population. Counts may change as syncing resumes.

Start after a computer restart with `python run_website.py`. This starts the private PostgreSQL runtime if needed and serves the website on port 8000. No Windows service or external network listener was installed. PostgreSQL binaries, cluster files, generated passwords and logs are under Git-ignored `local_data/postgres-runtime`. Do not share this folder.

The app selects storage with `CRM_DATABASE_BACKEND=postgres` and server-only `DATABASE_URL` in `.env`. Missing or failed PostgreSQL configuration does not fall back silently. The original SQLite files remain intact. The previous configuration is preserved privately as `local_data/postgres-runtime/env-before-cutover.backup`.

## Data layout

One PostgreSQL database will contain three separate schemas. Keeping the reference workbook separate from live API data preserves current CRM counting rules.

| SQLite source | PostgreSQL schema | Contents |
|---|---|---|
| `local_data/master_crm.sqlite3` | `crm_reference` | Reference workbook history, current projection, location rules |
| `local_data/live_crm.sqlite3` | `crm_live` | API history, latest leads, activities, tasks, centre mappings, sync checkpoints and staging |
| `local_data/sports_reports.sqlite3` | `crm_reports` | Saved report names, filters and expanded groups |

The first transfer preserves payloads as TEXT, including original JSON strings, IST date strings, explicit IDs, blanks and NULLs. This avoids changing business semantics during a storage migration. JSONB/date column optimizations are later changes requiring their own parity tests.

## Prepare a local snapshot

```powershell
python -m scripts.postgres_migration prepare --output local_data/postgres-migration-20261116
python -m scripts.postgres_migration load local_data/postgres-migration-20261116 --dry-run
```

Use a new output folder for every run. Preparation opens source databases read-only and uses SQLite's online backup API so committed WAL data is included. Each database snapshot is internally consistent; the three snapshots are not a single cross-database transaction. Preparation can run while the site is open. For the final cutover, pause sync and stop every app/worker writer before taking a fresh snapshot; a snapshot taken today does not include tomorrow's updates.

The bundle contains private SQLite copies, `manifest.json`, and reviewable `schema.sql`. It lives under Git-ignored `local_data`. Do not publish or commit the bundle. An interrupted preparation leaves no completed manifest; use a fresh folder to retry.

The manifest records columns, defaults, primary keys, unique and ordinary indexes, row counts, and order-independent SHA-256 multiset fingerprints for every table. It checks SQLite integrity and missing history links. Unsupported constraints/types, null primary keys, expression indexes, triggers and views fail preparation rather than being silently discarded.

## Load a new PostgreSQL database

1. Provision a private PostgreSQL database and obtain its provider-issued connection URL with the provider's required TLS settings.
2. Install the optional driver: `python -m pip install -r requirements-postgres.txt`.
3. Set `POSTGRES_MIGRATION_URL` in the local `.env` file or process environment. Do not paste it into chat, put it in browser code, or pass it as a CLI argument.
4. Run `python -m scripts.postgres_migration load local_data/postgres-migration-20261116`.
5. Run `python -m scripts.postgres_migration verify local_data/postgres-migration-20261116`.

`load` validates the snapshots before connecting, refuses to overwrite any existing target CRM schema, and imports all three schemas in one PostgreSQL transaction. It uses COPY and resets identity sequences above imported IDs. Every table's row count and content fingerprint must match before commit. Failure rolls back imported tables and data. Re-running against existing schemas deliberately refuses; use a separate fresh rehearsal database instead of deleting production data.

`verify` opens a read-only repeatable-read transaction and compares all table contents against the bundle. Run it before enabling writers: expected new runtime data will naturally differ from the old snapshot. Driver exceptions are redacted by the CLI to avoid exposing credentials or record payloads.

## Implemented runtime and remaining hosting work

`database.py` handles PostgreSQL targets, parameter conversion, IDs, bounded supported upserts, JSON access, table introspection, and row compatibility. `postgres_views.py` reuses the existing Python business projections for complex filters, streams candidates in bounded batches, and keeps ordinary pagination, date ranges and text search in SQL. This avoids duplicating workbook/manual rules. Advanced projected filters can require scanning many candidates; indexing or a materialized projection is a separate optimization before wider concurrent use.

Sports Flow uses a repeatable-read transaction on PostgreSQL. A session advisory lock protects the complete multi-transaction sync from competing workers, and releases on disconnect. Live pause controls still belong to the current local app process; distributed worker control is not implemented.

Before hosted deployment:

- Provision hosted PostgreSQL, migrate a fresh stopped-writer snapshot, and repeat parity checks using the hosted target. The parity helper currently targets the local rehearsal/final database names.
- Run API synchronization as a deliberate worker/job and implement shared pause/status controls. A local thread and PostgreSQL lock alone do not make the app suitable for Vercel function lifetimes.
- Configure deployment host/origin rules and authentication before exposing CRM records. Existing local-only host checks are not hosted authentication.
- Resolve the previously observed upstream Payment API response error separately; copying databases does not repair an upstream integration error.

## Verification

Offline migration tests: `python -m unittest tests.test_postgres_migration`.

Optional live integration test: set `POSTGRES_MIGRATION_TEST_URL` to a dedicated disposable test database, then run `python -m unittest tests.test_postgres_migration.PostgreSQLIntegrationTests`. The integration test requires no existing CRM schemas, imports fixtures, checks content and generated IDs, and removes only the three schemas it creates. Never point this test variable at a production database.

Completed checks:

- 40 existing CRM, sync, filter, saved-report, centre and Sports Flow business tests passed against isolated real PostgreSQL schemas.
- The atomic importer integration test passed, including content fingerprints, identity sequences and refusal to overwrite.
- 59 offline/SQLite/adapter/API tests passed; one optional integration case was skipped in that offline run and was run separately against PostgreSQL.
- All 34 full-data rehearsal comparisons matched, including CSV exports for the three saved reports: `local_data/postgres-parity.json`.
- All eight fresh cutover comparisons matched: `local_data/postgres-cutover-parity.json`.
- Website, status, summary, Unique Leads, saved reports and Sports Flow HTTP checks passed after restart. `/api/status` reports `database_backend: postgres`.

To rerun local PostgreSQL business tests, set `RUN_POSTGRES_TESTS=1` for the test process and run `python -m unittest tests.test_postgres_runtime`. It uses generated schemas only in `sfl_crm_test`, never the application schemas.

The original SQLite regression tests remain available for compatibility. Keeping the original files provides a rollback source; after cutover, returning to an old SQLite snapshot would lose any new PostgreSQL writes unless those changes are reconciled first.
