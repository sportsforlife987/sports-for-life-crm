# Deploy the CRM on Vercel

Use Vercel's GitHub import for `sportsforlife987/sports-for-life-crm`. Choose the repository root and the FastAPI preset. For a business deployment, select a workspace on a plan that allows commercial use.

## Configure the project

Set these environment variables in Vercel. Apply them to the environment you intend to deploy.

| Variable | Value |
| --- | --- |
| `CRM_HOSTED_ORIGIN` | The canonical HTTPS URL, for example `https://sports-for-life-crm.vercel.app` if Vercel assigns that domain |
| `CRM_HOSTED_USERNAME` | The first admin's username |
| `CRM_HOSTED_PASSWORD` | A randomly generated setup password stored as a Vercel secret |
| `CRM_DATABASE_BACKEND` | `postgres` |
| `DATABASE_URL` | A hosted PostgreSQL application-role connection string with TLS enabled |

The app uses Vercel's `VERCEL=1` system environment variable. Keep Vercel's system environment variables exposed to the project. Use the configured domain when opening the site. The database role needs permission to create the admin and session tables in the `public` schema during setup.

Provision hosted PostgreSQL and restore the existing local `sfl_crm` data into it before connecting the app. Use a provider-approved private transfer for the three application schemas. Store the PostgreSQL connection string in Vercel and keep database exports and local configuration out of Git.

Run scheduled Gmail imports, CRM file imports, and activity enrichment from the local runner or a dedicated worker. The hosted dashboard refreshes saved LeadSquared leads automatically when a signed-in dashboard opens or becomes visible. It processes one page per request, resumes from a cursor stored in PostgreSQL, and checks for new changes about once per minute while a dashboard is visible. Dashboard pages read the committed database changes through the saved-data revision check.

For the live LeadSquared preview, add `LEADSQUARED_ACCESS_KEY` and `LEADSQUARED_SECRET_KEY` as Production secrets in Vercel and redeploy. Live preview is enabled by default after sign-in when both keys are configured. Open **Live LeadSquared preview**, choose a date range, and select **Find leads** to fetch results. The preview does not populate the saved CRM tables.

## Verify the deployment

1. Open the configured URL. It should redirect to `/login`.
2. Choose **Set up the admin account**. Enter the username and setup password from Vercel, then choose a new sign-in password. The setup creates one admin. Sign in with the new password and check that the dashboard loads.
3. Check that `/api/crm/summary` succeeds and compare its totals with the migrated source.
