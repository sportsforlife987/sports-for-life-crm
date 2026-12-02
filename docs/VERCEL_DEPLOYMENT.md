# Deploy the CRM on Vercel

Use Vercel's GitHub import for `sportsforlife987/sports-for-life-crm`. Choose the repository root and the FastAPI preset. For a business deployment, select a workspace on a plan that allows commercial use.

## Configure the project

Set these environment variables in Vercel. Apply them to the environment you intend to deploy.

| Variable | Value |
| --- | --- |
| `CRM_HOSTED_ORIGIN` | The canonical HTTPS URL, for example `https://sports-for-life-crm.vercel.app` if Vercel assigns that domain |
| `CRM_DATABASE_BACKEND` | `postgres` |
| `DATABASE_URL` | A hosted PostgreSQL application-role connection string with TLS enabled |
| `CRM_HOSTED_DATABASE_URL` | Optional Production secret that takes precedence over `DATABASE_URL` on Vercel. Use it if an integration manages `DATABASE_URL`. |

The app uses Vercel's `VERCEL=1` system environment variable. Keep Vercel's system environment variables exposed to the project. Use the configured domain when opening the site.

Provision hosted PostgreSQL and restore the existing local `sfl_crm` data into it before connecting the app. Use a provider-approved private transfer for the three application schemas. Store the PostgreSQL connection string in Vercel and keep database exports and local configuration out of Git.

The hosted dashboard is public and supports viewing and exporting data. Run imports, shared report edits, and LeadSquared synchronization from the local CRM or a dedicated worker. The hosted dashboard reads committed changes through the saved-data revision check.

## Hourly Gmail enrollments

Vercel Schedules checks Gmail every hour in India Standard Time. On Hobby, allow up to 15 minutes after the scheduled time. Add `METABASE_GMAIL_USER`, `METABASE_GMAIL_APP_PASSWORD`, `METABASE_ENROLLMENT_SENDER`, and a randomly generated `CRON_SECRET` to the project's Production environment before deploying. Use the same Gmail account and exact sender as the local importer. Vercel sends `CRON_SECRET` as a bearer token to `/api/cron/enrollments`.

The importer uses the existing hosted `DATABASE_URL`, and its database role needs permission to create the import ledger in `crm_live`. The first successful run applies up to seven days of enrollment dates from the newest matching cumulative report. Later runs resume from the latest processed email. Use the schedule's **Run** control for the first check, then verify the expected date and row count in the Enrollments page. The endpoint reports the number of exports processed, and failures appear in Vercel Runtime Logs.

The `gmail-referral-spend` schedule checks the same mailbox and sender at 15 minutes past each hour IST for `referrals and coins spent dashboard`. It validates the XLSX attachment and stores its monthly snapshots in `crm_live.referral_spend_months`. Newer emails replace the months they contain. The Referral & Coins page reads the snapshots from PostgreSQL. This schedule uses the same Gmail variables and `CRON_SECRET` as the enrollment schedule.

For the live LeadSquared preview, add `LEADSQUARED_ACCESS_KEY` and `LEADSQUARED_SECRET_KEY` as Production secrets in Vercel and redeploy. Live preview is enabled by default when both keys are configured. Open **Live LeadSquared preview**, choose a date range, and select **Find leads** to fetch results. The preview does not populate the saved CRM tables.

## Verify the deployment

1. Open the configured URL in a private window and check that the full dashboard loads.
2. Check that `/api/crm/summary` succeeds and compare its totals with the migrated source.
