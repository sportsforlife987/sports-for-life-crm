# SFL Master CRM

## Platform and stack
Local web application. User requested FastAPI; browser UI uses plain HTML, CSS and JavaScript. No deployment.

## Purpose
Inspect LeadSquared leads by modified date before building further automation. Start with an existing five-lead sample and support authenticated live searches.

## Constraints
Read-only CRM access. India-time date selection, newest modifications first, lead details. Credentials stored only in a Git-ignored local .env or supplied through the host environment. No public hosting or bulk synchronization requested.


## Stored Master CRM workflow
The first two workbook sheets are implemented as persistent local SQLite views. Master CRM preserves 50-column cleaned daily export history and duplicates. Unique Leads implements last-appended matching Lead Number, historical trial status, Won/Lost overrides, counter sum, sport fallback, location mapping and six derived month/location fields. The reference workbook baseline contains 210,464 rows and 44,212 distinct nonblank IDs, reconciled against the cached Unique_Leads ID set. Today/yesterday counts use Created On in the stored unique records; totals reflect imported coverage. Live lead-only browsing remains a separate preview, without incomplete automatic append.


## Live sync startup preference
Open with live sync off and preserve/read saved data. Configured credentials never authorize automatic fetching on page load. Only an explicit connection/start-button click enables live sync and preview.
