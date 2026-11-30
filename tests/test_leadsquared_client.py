import io
import json
import threading
import unittest
import urllib.error
from unittest.mock import patch

from fastapi import HTTPException
from backend import leadsquared_client as client


class Clock:
    def __init__(self): self.now = 0.0
    def clock(self): return self.now
    def sleep(self, seconds): self.now += seconds


class Response(io.BytesIO):
    status = 200
    headers = {}
    def __init__(self, value): super().__init__(json.dumps(value).encode())


def limited(message='', retry='0'):
    return urllib.error.HTTPError('https://example.test/private', 429, 'limit',
        {'Retry-After': retry}, io.BytesIO(json.dumps({'Status': 'Error', 'Message': message}).encode()))


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.gate = client.RequestGate(clock=self.clock.clock, sleep=self.clock.sleep)
        replacement = patch.object(client, 'GATE', self.gate)
        replacement.start(); self.addCleanup(replacement.stop)

    def request(self, **kwargs):
        return client.request('https://example.test/', ('private-access', 'private-secret'), 'read', **kwargs)

    def test_all_calls_share_pacing(self):
        times = []
        def remote(*args, **kwargs):
            times.append(self.clock.now); return Response([])
        with patch.object(client.urllib.request, 'urlopen', remote):
            self.request(); self.request(); self.request()
        self.assertEqual(times, [0, .75, 1.5])

    def test_retry_after_is_shared_and_same_request_retried(self):
        times = []
        def remote(*args, **kwargs):
            times.append(self.clock.now)
            if len(times) == 1: raise limited('API calls exceeded the limit of 10 in 5 seconds', '23')
            return Response({'List': []})
        with patch.object(client.urllib.request, 'urlopen', remote):
            self.assertEqual(self.request(), {'List': []})
        self.assertGreaterEqual(times[1] - times[0], 23)

    def test_http_200_rate_error_is_retried(self):
        with patch.object(client.urllib.request, 'urlopen', side_effect=[
            Response({'Status': 'Error', 'Message': 'API calls exceeded the limit of 10 in 5 seconds'}), Response([])]) as remote:
            self.assertEqual(self.request(), [])
            self.assertEqual(remote.call_count, 2)

    def test_daily_quota_does_not_retry(self):
        with patch.object(client.urllib.request, 'urlopen', side_effect=limited('API calls exceeded the limit of 10000 in 1 day')) as remote:
            with self.assertRaises(HTTPException) as caught: self.request()
            self.assertEqual(remote.call_count, 1)
        self.assertEqual(caught.exception.status_code, 429)
        self.assertTrue(caught.exception.retry_exhausted)
        self.assertIn('daily', caught.exception.detail)

    def test_retries_are_bounded_and_error_is_sanitized(self):
        with patch.object(client.urllib.request, 'urlopen', side_effect=[limited('private-secret rate limit') for _ in range(4)]) as remote:
            with self.assertRaises(HTTPException) as caught: self.request()
            self.assertEqual(remote.call_count, 4)
        self.assertNotIn('private-secret', caught.exception.detail)
        self.assertNotIn('private-secret', json.dumps(client.diagnostics()))

    def test_authentication_failure_is_not_retried(self):
        error = urllib.error.HTTPError('https://example.test/', 401, 'unauthorized', {}, io.BytesIO(b''))
        with patch.object(client.urllib.request, 'urlopen', side_effect=error) as remote:
            with self.assertRaises(HTTPException) as caught: self.request()
            self.assertEqual(remote.call_count, 1)
        self.assertIn('Authentication failed', caught.exception.detail)

    def test_stop_interrupts_shared_cooldown(self):
        self.gate.cooldown(120)
        stop = threading.Event(); stop.set()
        with patch.object(client.urllib.request, 'urlopen') as remote:
            with self.assertRaises(client.RequestCancelled): self.request(stop=stop)
            remote.assert_not_called()

    def test_long_server_cooldown_does_not_hold_worker(self):
        with patch.object(client.urllib.request, 'urlopen', side_effect=limited(retry='3600')) as remote:
            with self.assertRaises(HTTPException): self.request()
            self.assertEqual(remote.call_count, 1)
        self.assertEqual(self.clock.now, 0)
        self.assertEqual(self.gate.next_at, 3600)


if __name__ == '__main__': unittest.main()
