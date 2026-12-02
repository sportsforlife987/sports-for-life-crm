"""LeadSquared CRM dashboard and API."""
import json
import os
from hmac import compare_digest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import urllib.request
import urllib.error
from urllib.parse import urlsplit
import tempfile
from backend import crm_store
from backend import live_crm
from backend import sports_flow
from backend import saved_reports
from backend import report_export
from backend import leadsquared_client
from backend import data_changes
from backend import enrollments
from backend import hosted_auth
from backend import fetch_metabase_enrollments
from backend import referral_spend

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
HOST = "https://api-in21.leadsquared.com/v2/"
IST = timezone(timedelta(hours=5, minutes=30))
app = FastAPI(title="Lead explorer", docs_url=None, redoc_url=None)
HOSTED = os.environ.get("VERCEL") == "1"
HOSTED_ORIGIN = os.environ.get("CRM_HOSTED_ORIGIN", "").rstrip("/")
HOSTED_HOST = urlsplit(HOSTED_ORIGIN).hostname
ALLOWED_HOSTS = [HOSTED_HOST] if HOSTED and HOSTED_HOST else ["127.0.0.1", "localhost", "testserver"]
ENROLLMENT_CRON_PATH = "/api/cron/enrollments"
REFERRAL_CRON_PATH = "/api/cron/referral-spend"
REPORT_CRON_PATHS = {ENROLLMENT_CRON_PATH, REFERRAL_CRON_PATH}
PUBLIC_AUTH_ROUTES = {
    ("GET", ENROLLMENT_CRON_PATH),
    ("GET", REFERRAL_CRON_PATH),
    ("GET", "/login"), ("GET", "/register"),
    ("GET", "/auth-assets/access.css"), ("GET", "/auth-assets/access.js"),
    ("POST", "/api/auth/login"), ("POST", "/api/auth/register"),
}


def configured_keys():
    # Host environment takes precedence. Never copy hosted secrets to a file.
    values = dotenv_values(ROOT / ".env", interpolate=False)
    access = os.environ.get("LEADSQUARED_ACCESS_KEY", values.get("LEADSQUARED_ACCESS_KEY") or "").strip()
    secret = os.environ.get("LEADSQUARED_SECRET_KEY", values.get("LEADSQUARED_SECRET_KEY") or "").strip()
    return (access, secret) if access and secret else None


@app.middleware("http")
async def protect_dashboard(request: Request, call_next):
    if HOSTED:
        username = os.environ.get("CRM_HOSTED_USERNAME")
        password = os.environ.get("CRM_HOSTED_PASSWORD")
        if (not HOSTED_HOST or HOSTED_ORIGIN != f"https://{HOSTED_HOST}" or
                not username or ":" in username or not password or
                os.environ.get("CRM_DATABASE_BACKEND") != "postgres" or
                not os.environ.get("DATABASE_URL", "").strip()):
            return JSONResponse({"detail": "Hosted CRM configuration is incomplete."}, status_code=503,
                                headers={"Cache-Control": "no-store"})

    origin = request.headers.get("origin")
    allowed_origin = HOSTED_ORIGIN if HOSTED else str(request.base_url).rstrip("/")
    if origin and origin != allowed_origin:
        return JSONResponse({"detail": "Only same-origin requests are allowed."}, status_code=403)
    if request.method != "GET" and not origin:
        return JSONResponse({"detail": "Open the dashboard to make this request."}, status_code=403)
    if HOSTED and (request.method, request.url.path) not in PUBLIC_AUTH_ROUTES:
        from psycopg import Error
        try:
            authorized = await run_in_threadpool(hosted_auth.authenticated, request.cookies.get(hosted_auth.COOKIE))
        except Error:
            return JSONResponse({"detail": "CRM sign-in is temporarily unavailable."}, status_code=503,
                                headers={"Cache-Control": "no-store"})
        if not authorized:
            headers = {"Cache-Control": "no-store"}
            if request.method == "GET" and request.url.path == "/":
                return RedirectResponse("/login", headers=headers)
            return JSONResponse({"detail": "Sign in to the CRM."}, status_code=401, headers=headers)
    if HOSTED and request.method == "POST" and request.url.path in {
        "/api/crm/sync/stop", "/api/crm/import",
        "/api/crm/import-reference", "/api/enrollments/import",
    }:
        return JSONResponse({"detail": "Run this import or sync from the local CRM."}, status_code=501,
                            headers={"Cache-Control": "no-store"})
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return response


class DeploymentHostMiddleware:
    def __init__(self, app):
        self.dashboard = TrustedHostMiddleware(app, allowed_hosts=ALLOWED_HOSTS, www_redirect=False)
        deployment_host = os.environ.get("VERCEL_URL", "") if HOSTED else ""
        cron_hosts = [*ALLOWED_HOSTS, deployment_host] if deployment_host else ALLOWED_HOSTS
        self.cron = TrustedHostMiddleware(app, allowed_hosts=cron_hosts, www_redirect=False)

    async def __call__(self, scope, receive, send):
        if scope.get("method") == "GET" and scope.get("path") in REPORT_CRON_PATHS:
            await self.cron(scope, receive, send)
        else:
            await self.dashboard(scope, receive, send)


app.add_middleware(DeploymentHostMiddleware)


def authorize_report_cron(request: Request):
    if not HOSTED:
        raise HTTPException(404)
    secret = os.environ.get('CRON_SECRET')
    authorization = request.headers.get('authorization', '')
    if not secret or not compare_digest(authorization.encode(), f'Bearer {secret}'.encode()):
        raise HTTPException(401, 'Invalid cron authorization.')


@app.get(ENROLLMENT_CRON_PATH)
def fetch_hosted_enrollments(request: Request):
    authorize_report_cron(request)
    if not fetch_metabase_enrollments.configured():
        raise HTTPException(503, 'Gmail enrollment settings are incomplete.')
    try:
        imported = fetch_metabase_enrollments.run(hosted=True)
    except Exception as error:
        print(f'Hosted enrollment fetch failed ({type(error).__name__}).', flush=True)
        raise HTTPException(502, 'Enrollment email check failed.') from None
    return {'imported_exports': imported}


@app.get(REFERRAL_CRON_PATH)
def fetch_hosted_referral_spend(request: Request):
    authorize_report_cron(request)
    if not fetch_metabase_enrollments.configured():
        raise HTTPException(503, 'Gmail referral spend settings are incomplete.')
    try:
        updated = referral_spend.run()
    except Exception as error:
        print(f'Hosted referral spend fetch failed ({type(error).__name__}).', flush=True)
        raise HTTPException(502, 'Referral spend email check failed.') from None
    return {'updated_months': updated}


@app.get("/login")
def login_page():
    return FileResponse(ROOT / "web" / "login.html")


@app.get("/register")
def register_page():
    return FileResponse(ROOT / "web" / "register.html")


@app.get("/auth-assets/{name}")
def auth_asset(name: str):
    if name not in {"access.css", "access.js"}:
        raise HTTPException(404)
    return FileResponse(ROOT / "web" / name)


@app.post("/api/auth/{action}")
async def account_action(action: str, request: Request):
    if not HOSTED or action not in {"login", "register", "logout"}:
        raise HTTPException(404)
    from psycopg import Error
    try:
        if action == "logout":
            await run_in_threadpool(hosted_auth.logout, request.cookies[hosted_auth.COOKIE])
            response = RedirectResponse("/login", status_code=303)
            response.delete_cookie(hosted_auth.COOKIE, secure=True, httponly=True, samesite="strict")
            return response
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 4096:
                raise HTTPException(413, "Sign-in request is too large.")
            body.extend(chunk)
        try:
            fields = json.loads(body)
        except (ValueError, RecursionError):
            raise HTTPException(400, "Enter your account details and try again.") from None
        names = ("username", "password", "setup_password") if action == "register" else ("username", "password")
        if not isinstance(fields, dict) or any(
            not isinstance(fields.get(name), str) or not 1 <= len(fields[name]) <= 256 for name in names
        ):
            raise HTTPException(400, "Enter your account details and try again.")
        username, password = fields["username"], fields["password"]
        if any(not fields[name].isascii() and any(0xD800 <= ord(char) <= 0xDFFF for char in fields[name])
               for name in names):
            raise HTTPException(400, "Enter valid account details and try again.")
        if action == "register":
            setup_password = fields["setup_password"]
            if not await run_in_threadpool(hosted_auth.register, username, setup_password, password):
                raise HTTPException(409, "An admin account already exists. Sign in with the password chosen during setup.")
            return {"next": "/login"}
        token = await run_in_threadpool(hosted_auth.login, username, password)
        if not token:
            raise HTTPException(401, "Use the username and sign-in password you chose during admin setup.")
        response = JSONResponse({"next": "/"})
        response.set_cookie(hosted_auth.COOKIE, token, max_age=hosted_auth.SESSION_SECONDS,
                            secure=True, httponly=True, samesite="strict")
        return response
    except hosted_auth.SetupCredentialsRejected:
        raise HTTPException(403, "Use the Production username and setup password from Vercel.") from None
    except hosted_auth.AdminNotRegistered:
        raise HTTPException(409, "No admin account has been created yet. Select Set up the admin account below.") from None
    except Error:
        raise HTTPException(503, "CRM sign-in is temporarily unavailable. Try again shortly.") from None


def api_call(keys, endpoint, payload=None, *, stop=None):
    def retry_notice(seconds):
        live_crm.STATE.update(message=f'LeadSquared is limiting requests. Retrying automatically after a {seconds:.0f}-second cooldown. Saved data remains available.')
    return leadsquared_client.request(HOST, keys, endpoint, payload, stop,
                                      retry_notice if stop is not None else None)


def normalize_leads(value):
    """Date-range API wraps leads and represents fields as Attribute/Value pairs."""
    total = None
    if isinstance(value, dict):
        total = value.get("RecordCount")
        value = value.get("Leads")
    if not isinstance(value, list):
        raise HTTPException(502, "Unexpected LeadSquared lead response. No records were displayed.")
    rows = []
    for lead in value:
        if not isinstance(lead, dict):
            raise HTTPException(502, "Unexpected LeadSquared lead record.")
        if "LeadPropertyList" not in lead:
            rows.append(lead)
            continue
        properties = lead["LeadPropertyList"]
        if not isinstance(properties, list) or any(
            not isinstance(prop, dict) or not isinstance(prop.get("Attribute"), str)
            for prop in properties
        ):
            raise HTTPException(502, "Unexpected LeadSquared field structure.")
        row = {prop["Attribute"]: prop.get("Value") for prop in properties}
        for prop in properties:
            if prop.get("Fields"):
                row[prop["Attribute"] + "__Fields"] = prop["Fields"]
        rows.append(row)
    total = total if type(total) is int and total >= 0 else None
    return rows, total


def date_bounds(start, end):
    try:
        first = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=IST)
        last = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=IST) + timedelta(days=1)
    except ValueError:
        raise HTTPException(400, "Choose valid start and end dates.") from None
    if first >= last:
        raise HTTPException(400, "Start date must be on or before end date.")
    return first.astimezone(timezone.utc), last.astimezone(timezone.utc)


def modified(row):
    value = row.get("ModifiedOn")
    if not value:
        return None
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except ValueError:
        return None


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/assets/{name}")
def asset(name: str):
    if name not in {"app.js", "unique.js", "theme.js", "crm.js", "sports.js", "updates.js", "enrollments.js",
                    "referral-spend.js", "referral-spend.json", "style.css"}:
        raise HTTPException(404)
    if name == "referral-spend.json":
        return JSONResponse({'reports': referral_spend.reports(hosted=HOSTED)})
    return FileResponse(ROOT / "web" / name)


@app.post('/api/referral-spend/import')
async def import_referral_spend(request: Request, month: str = Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')):
    from xml.etree.ElementTree import ParseError
    from zipfile import BadZipFile

    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > 4 * 1024 * 1024:
            raise HTTPException(413, 'Choose an XLSX export smaller than 4 MB.')
        content.extend(chunk)
    try:
        return await run_in_threadpool(referral_spend.import_month, bytes(content), month)
    except (BadZipFile, ParseError, ValueError, KeyError, OverflowError, IndexError, UnicodeError):
        raise HTTPException(400, 'Use the Metabase Referral & Coin Spends XLSX with the selected month and its TOTAL row.') from None


@app.get("/api/status")
def status():
    from backend import database
    return {"connected": bool(configured_keys()), "credential_source": "environment", "hosted": HOSTED,
            "database_backend": database.setting('CRM_DATABASE_BACKEND', 'sqlite'),
            "api_requests": leadsquared_client.diagnostics()}


@app.get("/api/crm/summary")
def crm_summary(start: str = '', end: str = ''):
    if start or end:
        date_bounds(start, end)
    return live_crm.summary(start, end)


@app.get('/api/crm/revision')
def saved_data_revision():
    return data_changes.revision()


@app.get('/api/enrollments')
def enrollment_rows(start: str = '2026-10-01', end: str = '2026-10-31', q: str = '', sport: str = '', centre: str = '', page: int = 1, filters: str = '{}', sort: str = 'Enrollment Date', direction: str = 'desc'):
    try:
        return enrollments.query(start, end, q[:200], sport, centre, page, json.loads(filters), sort=sort, direction=direction)
    except (ValueError, OverflowError):
        raise HTTPException(400, 'Choose valid enrollment dates and filters.') from None


@app.get('/api/enrollments/export')
def export_enrollments(format: str = 'csv', start: str = '', end: str = '', q: str = '', sport: str = '', centre: str = '', filters: str = '{}', sort: str = 'Enrollment Date', direction: str = 'desc'):
    if format not in ('csv', 'xlsx'): raise HTTPException(400, 'Choose CSV or Excel.')
    try:
        data = enrollments.query(start,end,q[:200],sport,centre,filters=json.loads(filters),sort=sort,direction=direction,all_rows=True)
    except (ValueError,OverflowError):
        raise HTTPException(400,'Choose valid enrollment dates and filters.') from None
    values = [data['columns']] + [[row.get(field,'') for field in data['columns']] for row in data['rows']]
    metadata = {'filters': {'from':start,'through':end,'sport':sport,'centre':centre,'search':q,'column_filters':filters,'sort':sort,'direction':direction,'date_basis':'Paid At / Asia/Kolkata'}}
    content = report_export.csv_bytes(metadata,values) if format == 'csv' else report_export.xlsx_bytes(metadata,values)
    media = 'text/csv' if format == 'csv' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return Response(content,media_type=media,headers={'Content-Disposition':f'attachment; filename="enrollments.{format}"'})


@app.get('/api/enrollments/filter-options')
def enrollment_filter_options(column: str, start: str = '2026-10-01', end: str = '2026-10-31', q: str = '', sport: str = '', centre: str = '', filters: str = '{}', search: str = ''):
    try:
        return enrollments.query(start,end,q[:200],sport,centre,1,json.loads(filters),column,search[:200])
    except (ValueError,OverflowError):
        raise HTTPException(400,'Choose valid enrollment column filters.') from None


@app.post('/api/enrollments/manual')
@app.patch('/api/enrollments/manual/{key}')
async def save_manual_enrollment(request: Request, key: str = None):
    try:
        return enrollments.save_manual(await request.json(),key)
    except (ValueError,OverflowError):
        raise HTTPException(400,'Player, sport, centre and a valid date are required. Check amount and other fields.') from None


@app.post('/api/enrollments/import')
async def import_enrollments(request: Request, filename: str):
    import zipfile
    import xml.etree.ElementTree as ET
    suffix=Path(filename).suffix.lower()
    if suffix not in ('.csv','.xlsx'): raise HTTPException(400,'Choose a CSV or XLSX Metabase export.')
    folder=ROOT/'local_data'/'enrollment_uploads';folder.mkdir(parents=True,exist_ok=True)
    descriptor,path=tempfile.mkstemp(dir=folder,suffix=suffix)
    try:
        size=0
        with os.fdopen(descriptor,'wb') as stream:
            async for chunk in request.stream():
                size+=len(chunk)
                if size>20*1024*1024: raise HTTPException(413,'Choose an export smaller than 20 MB.')
                stream.write(chunk)
        # Retain the user's filename as provenance, not as a filesystem path.
        import anyio
        result=await anyio.to_thread.run_sync(enrollments.import_file,Path(path),None,filename)
        return result
    except (ValueError,OverflowError,KeyError,StopIteration,zipfile.BadZipFile,ET.ParseError,UnicodeError):
        raise HTTPException(400,'Could not import this export. Check the Metabase headers, unique Enrollment IDs, dates and amounts. No partial rows were saved.') from None
    finally:
        Path(path).unlink(missing_ok=True)


@app.get('/api/crm/sports-reports')
def sports_reports():
    return {'reports': saved_reports.list_reports()}


@app.post('/api/crm/sports-reports')
@app.put('/api/crm/sports-reports/{report_id}')
async def save_sports_report(request: Request, report_id: str = None):
    try:
        return saved_reports.save(await request.json(), report_id)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    except LookupError as error:
        raise HTTPException(404, str(error)) from None


@app.delete('/api/crm/sports-reports/{report_id}')
def delete_sports_report(report_id: str):
    if not saved_reports.delete(report_id):
        raise HTTPException(404, 'Saved report no longer exists.')
    return {'deleted': True}


@app.patch('/api/crm/sports-reports/{report_id}')
async def rename_sports_report(report_id: str, request: Request):
    try:
        return saved_reports.rename(report_id, await request.json())
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    except LookupError as error:
        raise HTTPException(404, str(error)) from None


@app.get('/api/crm/sports-flow')
def sports_pivot(report: str = 'overview', layout: str = 'status', basis: str = 'created',
                 source: str = 'all', start: str = '', end: str = '', sport: str = '',
                 centre: str = '', trial_done_only: bool = False, centre_basis: str = 'raw'):
    try:
        return sports_flow.pivot(report, layout, basis, source, start, end, sport, centre, trial_done_only, centre_basis)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@app.get('/api/crm/sports-flow/export')
def export_sports_report(format: str = 'csv', report: str = 'overview', layout: str = 'status',
                         basis: str = 'created', source: str = 'all', start: str = '', end: str = '',
                         sport: str = '', centre: str = '', trial_done_only: bool = False,
                         centre_basis: str = 'raw'):
    if format not in ('csv', 'xlsx'):
        raise HTTPException(400, 'Choose CSV or Excel.')
    data = sports_pivot(report, layout, basis, source, start, end, sport, centre, trial_done_only, centre_basis)
    content = report_export.csv_bytes(data) if format == 'csv' else report_export.xlsx_bytes(data)
    media = 'text/csv; charset=utf-8' if format == 'csv' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    filename = f'sports-flow-{report}-{datetime.now(IST):%Y%m%d-%H%M%S}.{format}'
    return Response(content, media_type=media, headers={'Content-Disposition': f'attachment; filename="{filename}"'})


@app.get("/api/crm/rows")
def crm_rows(view: str = "unique", page: int = 1, q: str = "", start: str = "", end: str = "",
             sport: list[str] = Query(default=[]), outcome: str = '', basis: str = 'modified', filters: str = '{}'):
    try:
        if start: datetime.strptime(start, '%Y-%m-%d')
        if end: datetime.strptime(end, '%Y-%m-%d')
        if start and end and start > end: raise ValueError('Invalid date range.')
        return live_crm.query(view, page, q[:200], start, end, sport, outcome, basis, json.loads(filters))
    except ValueError:
        raise HTTPException(400, "Choose a valid sheet, page and date range.") from None


@app.get('/api/crm/filter-options')
def crm_filter_options(view: str = 'unique', column: str = None, filters: str = '{}', search: str = '', q: str = ''):
    try:
        result = crm_store.filter_options(view, database=live_crm.DB, preserve_manual=True,
                                         column=column, filters=json.loads(filters), search=search[:300], q=q[:200])
        mapped = set(live_crm.FIELD_MAP) | set(live_crm.PHONE_MAP) | set(live_crm.TRIAL_MAP) | set(live_crm.REGISTRATION_MAP) | set(live_crm.PAYMENT_MAP) | set(live_crm.ACTIVITY_DATE_MAP.values()) | live_crm.crm_enrichment.COLUMNS
        if column in live_crm.crm_enrichment.COLUMNS and not live_crm.metadata_value('enrichment_completed_at'):
            result['api_unavailable_reason']='Task and opportunity backfill is pending. Values appear only after all pages are verified.'
        if column in live_crm.ACTIVITY_DATE_MAP.values() and not live_crm.metadata_value('activity_dates_coverage_verified_at'):
            result['api_unavailable_reason']='Activity-date backfill is still pending. Dates will appear after the sync completes.'
        if column in crm_store.HEADERS and column not in mapped:
            result['api_unavailable_reason'] = 'This column has no verified API mapping yet. API values are blank; preserved manual records may contain values.'
        return result
    except ValueError:
        raise HTTPException(400, 'Choose a valid sheet.') from None


@app.post("/api/crm/sync/start")
def start_crm_sync():
    keys = configured_keys()
    if not keys:
        raise HTTPException(401, "Configure your LeadSquared keys in .env or the server environment.")
    if HOSTED:
        from psycopg import Error
        try:
            return live_crm.hosted_step(keys, lambda k, endpoint, payload: leadsquared_client.request(
                HOST, k, endpoint, payload, timeout=8, attempts=1, gate_wait=2), normalize_leads)
        except (Error, ValueError):
            raise HTTPException(503, "Could not refresh saved LeadSquared data. The dashboard will retry.") from None
    return live_crm.start(keys, lambda k, e, p=None: api_call(k, e, p, stop=live_crm.STOP), normalize_leads)


@app.post("/api/crm/sync/stop")
def stop_crm_sync():
    return live_crm.stop()


@app.post("/api/crm/import-reference")
def import_reference():
    try:
        return crm_store.start_import(crm_store.REFERENCE, master=True)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


@app.post("/api/crm/import")
async def import_export(request: Request, filename: str):
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise HTTPException(400, "Choose a CSV or XLSX daily export.")
    directory = ROOT / "local_data" / "imports"
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=directory, prefix="daily_", suffix=suffix)
    path = Path(temporary)
    try:
        size = 0
        with os.fdopen(descriptor, "wb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > 200 * 1024 * 1024:
                    raise HTTPException(413, "Choose a file smaller than 200 MB.")
                handle.write(chunk)
        return crm_store.start_import(path, remove_after=True)
    except Exception:
        path.unlink(missing_ok=True)
        raise


@app.get("/api/leads")
def leads(request: Request, start: str, end: str, source: str = "sample", page: int = 1):
    first, last = date_bounds(start, end)
    if source not in {"sample", "live"} or not 1 <= page <= 50:
        raise HTTPException(400, "Invalid data source or page (maximum 50 pages).")
    if source == "sample":
        paths = sorted((ROOT / "local_data").glob("*/sample_leads.json"))
        if not paths:
            return {"leads": [], "source": "sample", "sample_total": 0, "has_more": False, "page": 1}
        try:
            rows = json.loads(paths[-1].read_text(encoding="utf-8"))
        except (ValueError, OSError):
            raise HTTPException(500, "Saved sample cannot be read. Run python -m scripts.inspect_leadsquared again.") from None
        if not isinstance(rows, list):
            raise HTTPException(500, "Saved sample must contain an array of leads.")
        total = len(rows)
        rows = [row for row in rows if isinstance(row, dict) and (date := modified(row)) and first <= date < last]
        rows.sort(key=modified, reverse=True)
        return {"leads": rows, "source": "sample", "sample_total": total, "has_more": False, "page": 1}
    keys = configured_keys()
    if not keys:
        raise HTTPException(401, "Configure both LeadSquared keys in .env or the server environment, then retry.")
    value = api_call(keys, "LeadManagement.svc/Leads.RecentlyModified", {
        "Parameter": {"FromDate": first.strftime("%Y-%m-%d %H:%M:%S"),
                      "ToDate": (last - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")},
        "Paging": {"PageIndex": page, "PageSize": 100},
        "Sorting": {"ColumnName": "ModifiedOn", "Direction": "1"},
    })
    rows, total = normalize_leads(value)
    more = page * 100 < total if total is not None else len(rows) == 100
    return {"leads": rows, "source": "live", "total": total,
            "has_more": bool(rows) and more and page < 50,
            "limit_reached": more and page == 50, "page": page}


def main():
    from threading import Event, Thread

    import uvicorn

    data_changes.install()
    stop_mail = Event()
    if fetch_metabase_enrollments.configured():
        Thread(target=fetch_metabase_enrollments.run_hourly, args=(stop_mail,),
               name="metabase-enrollment-mail", daemon=True).start()
        Thread(target=fetch_metabase_enrollments.run_hourly, args=(stop_mail, referral_spend.run_once),
               name="metabase-referral-spend-mail", daemon=True).start()
    print("Open http://127.0.0.1:8000 in your browser. Press Ctrl+C to stop.")
    try:
        uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False)
    finally:
        stop_mail.set()


if __name__ == "__main__":
    main()
