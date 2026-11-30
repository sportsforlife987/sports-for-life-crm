# Deploy the CRM on Vercel

Use Vercel's GitHub import for `sportsforlife987/sports-for-life-crm`. Choose the repository root and the FastAPI preset. For a business deployment, select a workspace on a plan that allows commercial use.

## Configure the project

Set these environment variables in Vercel. Apply them to the environment you intend to deploy.

| Variable | Value |
| --- | --- |
| `CRM_HOSTED_ORIGIN` | The canonical HTTPS URL, for example `https://sports-for-life-crm.vercel.app` if Vercel assigns that domain |
| `CRM_HOSTED_USERNAME` | A dashboard login name |
| `CRM_HOSTED_PASSWORD` | A unique randomly generated password stored as a Vercel secret |
| `CRM_DATABASE_BACKEND` | `postgres` |
| `DATABASE_URL` | A hosted PostgreSQL application-role connection string with TLS enabled |

The app uses Vercel's `VERCEL=1` system environment variable. Keep Vercel's system environment variables exposed to the project. The hosted app requires the listed settings and prompts for the dashboard credentials before serving pages or API responses. Use the configured domain when opening the site.

Provision hosted PostgreSQL and restore the existing local `sfl_crm` data into it before connecting the app. Use a provider-approved private transfer for the three application schemas. Store the PostgreSQL connection string in Vercel and keep database exports and local configuration out of Git.

Run scheduled Gmail imports, CRM file imports, and background LeadSquared synchronization from the local runner or a dedicated worker. The hosted dashboard supports authenticated reads and request-scoped updates against the hosted database.

## Verify the deployment

1. Open the configured URL in a private browser window and check for the login prompt.
2. Sign in and check that the dashboard and its assets load.
3. Check that `/api/crm/summary` succeeds and compare its totals with the migrated source.
