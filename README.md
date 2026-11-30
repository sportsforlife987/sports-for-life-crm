## PostgreSQL local database

The local website now uses PostgreSQL. Start it with `python run_website.py`; this also starts the local database when needed. See the [PostgreSQL guide](docs/POSTGRES_MIGRATION.md) for validation, startup, recovery, and remaining cloud-hosting work. Original SQLite files are retained for recovery. Connection secrets remain server-side in `.env`.

## Live CRM integration

The dashboard cards and Master CRM / Unique Leads tables read the configured live database (`crm_live` in the current PostgreSQL setup), populated from LeadSquared API calls. The reference workbook schema is preserved separately and is not used for live totals. SQLite paths in the older workflow notes below describe retained source/compatibility storage, not the active PostgreSQL database.

On connection, an initial paginated sync reads all API-accessible leads (1,000 per page). Subsequent syncs use ModifiedOn with a one-day overlap and run every 60 seconds while the dashboard remains open and connected. Today and yesterday count distinct Lead Numbers by CreatedOn in IST. Initial totals are explicitly partial until the initial sync finishes. Counts describe accumulated API-accessible leads; deleted or newly inaccessible records are retained in history.

Master CRM stores the first observed lead record and later changed records. Unique Leads keeps the latest observed record per Lead Number. Re-reading unchanged records does not inflate history. The existing workbook is a schema/rules reference, not a source of API records. Lead fields are mapped and cleaned with V4 numeric/placeholder rules; API timestamps are converted from UTC to IST. Phone Call outcomes and the lead follow-up date are mapped from Activity 200 after the activity backfill completes. Task counters and opportunity status use a separately verified full API snapshot; payment and activity fields have their own mapped sources. No outcomes are inferred from notes or invented.

The header connection toggle stops the backend pagination as well as the preview request, preserves fetched records, and resumes on demand. An upstream HTTP request may finish, but a paused sync discards its returned page and requests no subsequent pages. Keys remain only in `.env` or server environment variables.

# Local LeadSquared inspection

## FastAPI dashboard

```powershell
cd "C:\Users\biswajit.das\Desktop\Main Automation"
python -m pip install -r requirements-postgres.txt
python run_website.py
```

The default dashboard now reads the persistent **Master CRM** and **Unique Leads** sheets from `local_data/master_crm.sqlite3`.

- **Master CRM** retains all 50 original columns and duplicate history rows.
- **Unique Leads** has the 50 fields plus six derived columns. One nonblank Lead Number is shown, using the last appended row and the workbook's historical status rules, sports fallback and location mapping.
- Summary cards show today's created unique leads, yesterday's, total distinct Lead Numbers and raw history rows. Dates from the Excel export retain their local wall-clock meaning; the API preview explicitly converts UTC to IST.
- Use **Import daily export** for an original or V4-cleaned CSV/XLSX with the same 50 headers in order. It applies the supplied V4 date, placeholder and numeric conversion rules, then appends records in one database transaction. An invalid file rolls back entirely. Reimporting exactly the same file is skipped by SHA-256, without removing duplicates within the file.
- The attached reference workbook has already been imported. **Import reference workbook** is safe to repeat: the unchanged file is skipped. Original workbook and cleaner files are never modified.
- Search and Modified On date filters apply to the full selected stored sheet, not just the visible page. The views display 100 rows at a time, with a sticky Lead Number column and horizontal scrolling through all fields.

**Live LeadSquared preview** is a separate expandable read-only section. It is not automatically appended to Master CRM, because the lead-only endpoint does not contain all of the workbook's activity/task/payment fields. Daily export imports currently provide complete 50-column source records.

For the live preview, run `python -m scripts.setup_env` once to save `LEADSQUARED_ACCESS_KEY` and `LEADSQUARED_SECRET_KEY` exclusively in `.env`, or set those variables in the server environment. Host environment values take precedence. Refresh after saving keys. No credentials are returned to the browser.

Stop the server with Ctrl+C. The database persists across restarts. Keep `local_data` private and back it up; it is ignored by Git. For future hosting, provision persistent database storage and authentication before exposing the app. Do not upload `.env` or reference workbooks as public static files.

## Repository layout

- The repository root contains the website entry points `run_website.py` and `app.py`.
- `backend/` contains the FastAPI application, CRM logic, integrations, and database access.
- `web/` contains the frontend.
- `scripts/` contains setup, migration, and validation commands. Run them from the repository root with `python -m scripts.<module>`.
- `tests/` contains the Python and JavaScript tests.
- `docs/` contains the product, design, and PostgreSQL documentation.
- `local_data/` contains the private local database and runtime data. Git ignores this directory.

Run tests from the repository root. FastAPI's TestClient requires `httpx`.

```text
python -m unittest discover
node --test tests/test_live_controls.cjs tests/test_saved_updates.cjs tests/test_unique.js
```

## Command-line sample inspection

Requires Python 3. No packages to install.

From PowerShell in this folder, run:

```powershell
python -m scripts.inspect_leadsquared
```

Enter your Access Key and Secret Key at the hidden prompts. Nothing appears while typing or pasting; press Enter after each key. Keys stay in memory and are not saved.

The script reads lead metadata and up to five recent leads using authentication headers. The POST lead search only retrieves records; it does not modify leads.

Results go into a timestamped `local_data` folder:

- `lead_metadata.json`: full system and custom lead field definitions, including properties and dropdown options returned by the API.
- `lead_fields.csv`: field schema names, display names and data types, when metadata is an array.
- `sample_leads.json`: actual sample records returned by LeadSquared.
- `summary.json`: sample count and returned field names, without lead values.

Only fields available to your API user are returned. Activities, opportunities and notes need separate API requests and are not fetched here. This is a sample inspection, not a full export.

`local_data` is ignored by Git because it may contain personal data. Do not paste keys into chat. Share `summary.json` first when discussing the results.

Documentation: https://apidocs.leadsquared.com/meta-data/ and https://apidocs.leadsquared.com/search-by-lead-criteria/

## Unique lead view

The browser deduplicates loaded records by Lead Number (`ProspectAutoId`), falling back to `ProspectID` when the number is absent. It retains the record with the newest valid `ModifiedOn`; ties use the later received row. Rows with neither identifier are excluded and counted in the scope message. It never merges by name or phone number.

Use **Load all pages** to fetch the remaining pages for the selected modified-date range. Until complete, summary counts are labeled partial. The new-unique count uses `CreatedOn` within that modified-result set; it is not an independent created-date search or an all-time workbook count. Live pages are not a frozen snapshot: updates during pagination can shift records between pages.

This deduplication does not yet run the workbook's historical status overrides or the user's separate cleaning tool.

Live sync and preview start off on every page load, even when API keys are configured. Saved PostgreSQL records, summary cards and Sports Flow remain available. Only clicking the connection button or Start live fetching enables upstream requests; refreshing the page does not auto-connect. Click the LeadSquared connected status to pause, or LeadSquared disconnected to resume, then load further pages as needed. Stop live fetching aborts the browser request, cancels pagination, and keeps already loaded rows. Closing the live preview also stops fetching. An upstream request already received by the server may finish, but its response is discarded after stopping. There is no automatic polling or background refresh.

Selected date ranges now update all four summary cards as well as the tables: new unique leads by Created On; new unique leads in the preceding equal-length period; latest unique leads modified in range; and Master CRM history rows modified in range. Date bounds use IST and include both selected dates. All history removes the bounds and shows no previous-period comparison.

## Sports Flow

Open **Sports Flow** beside Master CRM and Unique Leads for read-only workbook-style pivots over the complete saved API Unique Leads population. It starts with all available dates, independently of the CRM sheet date range. Expand a sport to see its centres, or use **Expand all centres**.

Choose sports overview, call outcomes, connected outcomes, trial status or registration status. Columns can show status breakdowns, month totals, or month and status for the outcome reports. Filter by sport, centre and inclusive dates using **Created On** or **Modified On** in IST. **All available data** resets the filters. **Records** optionally includes manual records or shows them alone; API leads are the default.

Counts describe unique leads and their current saved statuses, rather than activity-event counts or historical status changes. Overview measures can overlap. The report shows sync coverage and pending activity backfills, refreshes every 60 seconds while open, and offers **Refresh report**. The source workbook is a reporting reference, not an additional data source.

## Phone Call outcome mapping

Activity 200 (Phone Call) metadata is validated against the live account. Lead Outcome maps to mx_Custom_18; Lead Connected Outcome to mx_Custom_21; Lead Not Connected Outcome to mx_Custom_22; Lead Follow Up Date Time to mx_Custom_20 (UTC converted to IST). Use the latest recorded call by CreatedOn, then ModifiedOn and activity ID to break ties. All four fields come from the same call, including blanks. This selection is explicit and has not been proven identical to the workbook export selection. ActivityDate now comes from the explicit ActivityDate returned by RetrieveActivityChange, joined by the selected Phone Call activity ID and converted from UTC to IST. Serviceable comes from mx_Custom_15 on that same call.

The first activity sync loads all available Phone Call records; subsequent syncs replay a day before the last completed activity watermark. Results are cached and joined by ProspectID, never phone number. New enriched snapshots are appended only when the projection changes. Older history and manual records remain untouched. Historical activity edits before observation are not reconstructed, and deleted activities are not reconciled by this incremental endpoint. Failed or paused pagination does not publish staged activity values.

## Trial activity mapping

Activity 202 is labelled Trail Status in the live account. The latest recorded activity (CreatedOn, then ModifiedOn and activity ID) supplies Trail Status from Status, Feedback from mx_Custom_1, Feedback Remarks from mx_Custom_2, Trail Reschedule Date Time from mx_Custom_3, Trail Followup Date Time from mx_Custom_4, and Notes3 from ActivityEvent_Note. Dates convert UTC to IST. All six fields come from the same trial, including blanks. Master CRM stores this current projection as a new observed snapshot. Unique Leads retains Trail Done if observed in any fetched trial or earlier captured snapshot, with existing Won/Lost workbook overrides. This does not reconstruct historical activity versions or prove parity with the original export selection. ActivityDate2 now comes from RetrieveActivityChange.ActivityDate, joined by the selected Trial activity ID and converted to IST. Book Trail Date Time is not changed by this mapping. Incremental replay does not reconcile deleted activities. Manual records and existing raw history remain untouched.

## Registration and payment mapping

Registration activity 201 supplies Registration Status (Status), Registration Follow Up Date (mx_Custom_4), Registration Not Done Reason (mx_Custom_5), Notes5 (ActivityEvent_Note), Payment Status (mx_Custom_1), Payment Follow Up Date Time (mx_Custom_2), and primary Total Amount Paid (mx_Custom_3). Payment Status activity 207 supplies Status (Status), Payment Follow Up (mx_Custom_2), Notes7 (ActivityEvent_Note), and fallback Total Amount Paid (mx_Custom_1). Latest-record selection uses CreatedOn, ModifiedOn, then activity ID for each activity type, joined by ProspectID. All fields for an activity type come from the same record, including blanks. Dates convert UTC to IST.

Amount policy: prefer the latest registration amount if present, including zero; use the latest payment activity amount only when registration amount is blank. Do not sum cumulative amounts or substitute Revenue. Both candidate amounts remain in their source caches, including conflicts. The workbook comparison supports registration as primary but does not establish the export selection rule or resolve all conflicting amounts. This is a documented current projection, not verified accounting reconciliation. ActivityDate4 and ActivityDate6 now come from the explicit ActivityDate returned by RetrieveActivityChange for the selected registration and payment activity IDs, converted to IST. No non-manual workbook records are imported, and existing manual values and raw history are unchanged.

## Saved Sports Flow reports

Use **Export Excel** or **Export CSV** beside the report table to download all matching sport and centre rows, including collapsed centres, sport subtotals and the grand total. Downloads query the latest synced records using the displayed report's applied filters. Excel includes a separate Filters sheet. Save report also stores the displayed report's applied filters; apply edited dates before saving. Exported files are snapshots for sharing, while saved reports reopen with current data.

In Sports Flow, use **Save report** to name and store the current report, column layout, date basis, record source, sport, centre, dates, completed-trial filter and expanded sport groups. **Saved reports** provides direct access, with update, save-as-new and delete actions. Definitions persist in `local_data/sports_reports.sqlite3` across browser and server restarts; include this file in private local backups.

Saved reports query current synced CRM values when opened and refresh every 60 seconds while the Sports Flow view is open. The existing LeadSquared sync continues while the dashboard is open and connected. Closing the app or pausing the connection stops live updates; reopening catches up. Saved explicit dates remain fixed; blank date bounds include future matching data. These are reusable live report definitions rather than frozen spreadsheet exports.
All-centre reference audit: see CENTRE_MAPPING_AUDIT.md. sports_centres.py installs authoritative per-Lead-Number centre assignments and exact reference aliases. Blank/zero reference values remain distinct, and unmapped newer leads stay visible. All saved reports use workbook-mapped centres.


## CRM column filters

Master CRM and Unique Leads have a compact funnel button beside every column heading. Value dropdowns use distinct data from the full sheet, limited by the other active column filters and global search. Select multiple values, including Blanks; long lists support server-side search and display up to 200 matches at a time. All values removes the column restriction. Dates offer inclusive From/Through bounds in IST. Multiple date columns can be filtered at once. Active headings are highlighted, and Clear filters resets all column restrictions. Filtering runs before pagination. Overview cards keep their own date range. Follow-up dates represent schedules, and ActivityDate columns use the explicit API field after the activity-date backfill completes. Master CRM filters stored history; Unique Leads filters the projected current record, including workbook-backed mapped centres.


## Full field audit and explicit activity dates

The 12 November audit checked the 50 reference columns against nonblank workbook values, saved API records, live lead metadata and activity metadata. All configured lead field schema names exist in the live account. The activity-change endpoint exposes ActivityDate separately from CreatedOn. Dates for Phone Call (200), Trial (202), Registration (201) and Payment (207) are staged before publication and joined to the exact selected activity ID, lead ID and event. The endpoint must honor the requested event filter; unexpected events or absent ActivityDate fields fail the batch. Initial sync reads full history; subsequent syncs replay one day before the last completed date watermark. Serviceable was added with a mapping-version-triggered full Phone Call replay. Earlier raw history and manual rows are preserved.

The five remaining columns are now mapped. `Location9` uses the lead's `mx_Location` (43,400 exact matches among 43,430 shared workbook leads). `Phone Call Count` and `Lead Phone Follow UpTask Count` count distinct tasks of the exact task types Phone Call and Lead Phone Call Follow Up, identified from live task metadata, across every returned task state (including cancelled), rather than counting custom call activities. `Counter` is their sum. `Status8` is the Status of the latest-created opportunity, then ModifiedOn and activity ID, from event 12000. These are current API definitions, not a guarantee of exact historical Excel export aggregation.

Task/opportunity snapshots refresh every 15 minutes during connected syncs. All pages must have unique IDs and reconcile to the endpoint's final RecordCount; changed or incomplete pagination preserves the prior published snapshot. A full scan reconciles removed tasks and opportunities. Standalone tasks without a lead link are excluded from lead counts. Cached zeros are published only for leads covered by the snapshot; leads created after its start remain pending until covered. Opportunity status is displayed separately and does not overwrite live Phone Call, trial or registration outcomes. The historical workbook projection retains its original Won/Lost rules. Publishing sources, new current snapshots and the completed watermark is atomic; old raw history and manual rows are preserved.

The 12 November backfill validated all five fields for 47,324 saved API leads with zero projection mismatches. It read 47,221 Phone Call tasks, 85,762 follow-up tasks (one standalone task excluded), and 47,308 opportunities. Status8 is populated for 47,247 saved leads; 77 have no accessible linked opportunity. Location9 is populated for 15,339; other source locations are blank. All 50 columns have mappings; this does not mean every source field has a value. Evidence: `outputs/remaining_fields_backfill_validation.json`.

Saved reports now include Edit beside Delete. Edit opens an inline name field with Save name and Cancel (Escape also cancels). The rename-only PATCH endpoint preserves the stored filter definition and expanded sports, including settings changed by another client.


The activity-change endpoint's large-range pagination was observed to omit selected IDs. A coverage pass therefore checks every selected call/trial/registration/payment ID and recovers gaps through count-checked daily windows, recursively splitting windows larger than 1,000 results. Recent windows are always re-read for edits to existing IDs. Requests are paced with bounded rate-limit retries, and interrupted recovery staging can resume. The coverage watermark is published only after all selected IDs are present and current lead records are enriched. These checks establish selected-activity date coverage, not that Excel chose the same historical activity.


## LeadSquared request pacing

Sync and live preview now share one process-wide request gate: at least 0.75 seconds between request starts. HTTP 429 and recognized rate-limit error envelopes use up to four attempts, shared cooldowns, Retry-After when supplied, and increasing waits. Explicit daily quotas or long cooldowns stop automatic attempts rather than looping. The UI shows a cooldown message during sync retries; saved PostgreSQL records remain readable. Pause interrupts sync waits. Final exhausted errors are not retried again by the outer enrichment/date-repair loops.

`/api/status` exposes safe in-memory counters and the latest endpoint/status for local diagnostics, with no keys, query strings, response bodies, or lead values. These counters reset when the server restarts. Other applications using the same LeadSquared account can still consume its quota; this limiter controls only this app process. A live metadata check accepted the configured keys with HTTP 200 during diagnosis.


Live sync startup preference: saved data first, live sync off by default. No upstream requests are made during page initialization; the connection control explicitly starts/resumes syncing.


## Automatic saved-data updates

The visible page checks a lightweight saved-data revision every five seconds. PostgreSQL statement triggers mark committed changes across CRM, reference mapping and saved-report tables, once per transaction. Rolled-back and unpublished staging changes do not refresh reports. Changed revisions refresh cards, the current table, active Sports Flow results and saved report lists. Filters, current page (clamped after deletion), expanded centres, draft report dates, and scroll positions are retained. Open column filters and report-name edits defer disruptive updates until editing ends. Hidden tabs stop checks and catch up when visible.

This only reads PostgreSQL; it never enables live LeadSquared sync. New LeadSquared or workbook rows must first be synced/imported into the database. Browser pages opened before this change need one reload. Trigger installation runs at local server startup; new durable database tables added by future features need a server restart or `python -m backend.data_changes`.

## Enrollments

Open the Enrollments tab for date-based enrollment records. Enrollment Date uses Paid At in India Standard Time. The initial October 2026 view contains 382 workbook rows, including 21 manual rows without Enrollment IDs. The supplied Metabase export adds 107 November records; choose All saved dates to see both months.

Upload CSV or Excel exports using the Metabase column headings. Enrollment ID matches existing records: new IDs are added, matching IDs are updated, and records absent from an export are retained. Repeated identical uploads do not create duplicates. Invalid files are rejected before any rows are written. Campaign Name is optional and retained when omitted from an update. Export rows require unique Enrollment IDs; use Add enrollment for manual records without IDs.

When `METABASE_GMAIL_USER`, `METABASE_GMAIL_APP_PASSWORD`, and `METABASE_ENROLLMENT_SENDER` are set, `python run_website.py` checks Gmail as the site starts and at the top of each hour in India Standard Time. A failed check retries within five minutes. The worker uses Gmail's received timestamp to select the newest matching report, imports dates since the last successful report, and refreshes open Enrollments views through saved database updates.

Manual entry supports any sport and centre, with suggestions populated from saved data. Existing manual records can be edited; later uploads preserve those edits. Every column has a header filter; date columns support inclusive ranges and other columns offer searchable multiple selections. Filters apply before pagination. Saved PostgreSQL changes refresh the tab without enabling LeadSquared sync. Preserve/migrate the PostgreSQL database when hosting; deploying application files alone does not transfer local enrollment records.


Lead sync now fetches lead records only and retains centre mapping. Activity enrichment API stages (calls, trials, registration, payment, activity dates, tasks and opportunities) are disabled. Existing activity snapshots are preserved and may be older. A separate lead_sync_completed_at watermark forces a full lead fetch on the first run after this change, then incremental updates. A completed lead sync does not certify activity data freshness.


Startup preference updated: when configured keys are present, every page load enables the shared lead-record sync automatically. Existing worker locks prevent parallel duplicate syncs. The connection button can still pause it for the current session; reloading enables it again. Activity enrichment remains disabled.
