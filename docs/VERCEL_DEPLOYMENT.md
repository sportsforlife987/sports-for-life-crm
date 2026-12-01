# Deploy the CRM on Vercel

Use Vercel's GitHub import for `sportsforlife987/sports-for-life-crm`. Choose the repository root and the FastAPI preset. For a business deployment, select a workspace on a plan that allows commercial use.

## Configure the project

Set these environment variables in Vercel. Apply them to the environment you intend to deploy.

| Variable | Value |
| --- | --- |
| `CRM_HOSTED_ORIGIN` | The canonical HTTPS URL, for example `https://sports-for-life-crm.vercel.app` if Vercel assigns that domain |
| `CRM_DATABASE_BACKEND` | `postgres` |
| `DATABASE_URL` | A hosted PostgreSQL application-role connection string with TLS enabled |

The app uses Vercel's `VERCEL=1` system environment variable. Keep Vercel's system environment variables exposed to the project. Use the configured domain when opening the site.

Provision hosted PostgreSQL and restore the existing local `sfl_crm` data into it before connecting the app. Use a provider-approved private transfer for the three application schemas. Store the PostgreSQL connection string in Vercel and keep database exports and local configuration out of Git.

Run CRM file imports and activity enrichment from the local runner or a dedicated worker. The public dashboard reads an aggregate lead total from PostgreSQL. Use the local CRM for individual records and manual changes.

## Hourly Gmail enrollments

Vercel Schedules checks Gmail every hour in India Standard Time. On Hobby, allow up to 15 minutes after the scheduled time. Add `METABASE_GMAIL_USER`, `METABASE_GMAIL_APP_PASSWORD`, `METABASE_ENROLLMENT_SENDER`, and a randomly generated `CRON_SECRET` to the project's Production environment before deploying. Use the same Gmail account and exact sender as the local importer. Vercel sends `CRON_SECRET` as a bearer token to `/api/cron/enrollments`.

The importer uses the existing hosted `DATABASE_URL`, and its database role needs permission to create the import ledger in `crm_live`. The first successful run applies up to seven days of enrollment dates from the newest matching cumulative report. Later runs resume from the latest processed email. Use the schedule's **Run** control for the first check, then verify the expected date and row count in the CRM database. The endpoint reports the number of exports processed, and failures appear in Vercel Runtime Logs.

The `gmail-referral-spend` schedule checks the same mailbox and sender at 15 minutes past each hour IST for `referrals and coins spent dashboard`. It validates the XLSX attachment and stores its monthly snapshots in `crm_live.referral_spend_months`. Newer emails replace the months they contain. The snapshots are stored in PostgreSQL. This schedule uses the same Gmail variables and `CRON_SECRET` as the enrollment schedule.

## Verify the deployment

1. Open the configured URL in a private browser window and confirm the dashboard opens directly.
2. Check that `/api/public/summary` succeeds and compare its lead total with the migrated source.
3. Verify that individual-record endpoints are unavailable from the public deployment.
