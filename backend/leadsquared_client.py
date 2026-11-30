"""Shared request pacing, safe diagnostics and bounded rate-limit recovery."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import re
import threading
import time
import urllib.error
import urllib.request

from fastapi import HTTPException


class RequestCancelled(Exception):
    pass


class RequestGate:
    def __init__(self, interval=.75, clock=time.monotonic, sleep=time.sleep):
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self.lock = threading.Lock()
        self.next_at = 0.0

    def cooldown(self, seconds):
        with self.lock:
            self.next_at = max(self.next_at, self.clock() + seconds)

    def acquire(self, stop=None, deadline=None):
        while True:
            if stop is not None and stop.is_set(): raise RequestCancelled()
            with self.lock:
                remaining = self.next_at - self.clock()
                if remaining <= 0:
                    self.next_at = self.clock() + self.interval
                    return
                if deadline is not None and self.clock() + remaining > deadline:
                    raise HTTPException(429, 'LeadSquared is cooling down. Saved CRM data remains available.',
                                        headers={'Retry-After': str(max(1, int(remaining) + 1))})
            # Recheck shared cooldowns, and let pause interrupt backoff promptly.
            if stop is None: self.sleep(min(remaining, .25))
            elif stop.wait(min(remaining, .25)): raise RequestCancelled()


GATE = RequestGate()
DIAGNOSTICS = {'requests': 0, 'rate_limits': 0, 'retries': 0,
               'last_endpoint': None, 'last_http_status': None, 'last_retry_seconds': None}
DIAGNOSTIC_LOCK = threading.Lock()


def diagnostics():
    with DIAGNOSTIC_LOCK: return dict(DIAGNOSTICS)


def record(**values):
    with DIAGNOSTIC_LOCK: DIAGNOSTICS.update(values)


def retry_after(headers):
    value = headers.get('Retry-After') if headers is not None else None
    if not value: return 0
    try: return max(0, float(value))
    except (TypeError, ValueError):
        try:
            stamp = parsedate_to_datetime(value)
            if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
            return max(0, (stamp - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError): return 0


def rate_error(value):
    """Inspect only provider error envelopes; never return their raw contents."""
    if not isinstance(value, dict) or str(value.get('Status', '')).lower() not in ('error', 'failure', 'failed'):
        return ''
    message = value.get('Message', '')
    if not isinstance(message, str): return ''
    if re.search(r'rate.?limit|api calls.*(?:exceed|limit)|too many requests', message, re.I):
        return message
    return ''


def request(host, keys, endpoint, payload=None, stop=None, on_retry=None, *, timeout=45, attempts=4, gate_wait=None):
    # Endpoints are internal constants, but exclude query strings from diagnostics.
    endpoint_label = endpoint.split('?', 1)[0]
    for attempt in range(attempts):
        if gate_wait is None:
            GATE.acquire(stop)
        else:
            GATE.acquire(stop, deadline=GATE.clock() + gate_wait)
        with DIAGNOSTIC_LOCK:
            DIAGNOSTICS['requests'] += 1
            DIAGNOSTICS.update(last_endpoint=endpoint_label, last_http_status=None)
        req = urllib.request.Request(host + endpoint,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={'x-LSQ-AccessKey': keys[0], 'x-LSQ-SecretKey': keys[1],
                     'Content-Type': 'application/json', 'Accept': 'application/json'})
        headers = None; message = ''
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                headers = response.headers
                value = json.load(response)
                record(last_http_status=response.status)
            message = rate_error(value)
            if not message:
                if not isinstance(value, (list, dict)):
                    raise HTTPException(502, 'Unexpected LeadSquared response. No records were displayed.')
                return value
        except urllib.error.HTTPError as error:
            record(last_http_status=error.code)
            if error.code != 429:
                messages = {401: 'Authentication failed. Check both keys and API permissions.',
                            403: 'API access denied. Check your LeadSquared permissions or IP restrictions.'}
                error.close()
                raise HTTPException(502, messages.get(error.code, f'LeadSquared returned HTTP {error.code}. Try a shorter date range or retry.')) from None
            headers = error.headers
            try:
                # Bound error reads. Never log an error body, URL, key or payload.
                envelope = json.loads(error.read(16384))
                message = rate_error(envelope)
            except (ValueError, OSError):
                pass
            finally: error.close()
        except (OSError, ValueError):
            raise HTTPException(502, 'Could not read LeadSquared. Check your connection and retry.') from None
        daily = bool(re.search(r'\b(?:daily|per day|a day|24 hours)\b|\bin\s+\d+\s+day', message, re.I))
        window = re.search(r'\bin\s+(\d+(?:\.\d+)?)\s*(?:second|sec)', message, re.I)
        delay = max(retry_after(headers), float(window[1]) + 1 if window else 0, 10 * (2 ** attempt))
        # A long Retry-After is respected for future requests, without keeping an
        # HTTP worker waiting for hours. Daily quotas are never retried in a loop.
        GATE.cooldown(max(delay, 300 if daily else 0))
        with DIAGNOSTIC_LOCK:
            DIAGNOSTICS['rate_limits'] += 1
            DIAGNOSTICS['last_retry_seconds'] = round(delay)
        if daily or delay > 120 or attempt == attempts - 1:
            detail = ('LeadSquared reports a daily API quota limit. Saved data is available; retry after the quota resets.' if daily else
                      'LeadSquared is still rate limiting requests after automatic retries. Saved data is available; retry later.')
            error = HTTPException(429, detail, headers={'Retry-After': str(max(1, int(delay)))})
            error.retry_exhausted = True
            raise error
        with DIAGNOSTIC_LOCK: DIAGNOSTICS['retries'] += 1
        if on_retry is not None: on_retry(delay)
