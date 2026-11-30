import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend import app


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.config_patch = patch.object(app, "configured_keys", return_value=None)
        self.config_mock = self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.client = TestClient(app.app)
        self.origin = {"Origin": "http://testserver"}

    def test_date_boundary_and_invalid_range(self):
        first, last = app.date_bounds("2026-11-05", "2026-11-05")
        self.assertEqual(first.isoformat(), "2026-11-04T18:30:00+00:00")
        self.assertEqual(last.isoformat(), "2026-11-05T18:30:00+00:00")
        self.assertEqual(self.client.get("/api/leads?start=2026-11-06&end=2026-11-05").status_code, 400)

    def test_sample_date_filter(self):
        result = self.client.get("/api/leads?start=2026-11-05&end=2026-11-05").json()
        self.assertEqual(len(result["leads"]), 5)
        dates = [row["ModifiedOn"] for row in result["leads"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertEqual(self.client.get("/api/leads?start=2020-01-01&end=2020-01-01").json()["leads"], [])

    def test_authentication_and_utc_payload(self):
        url = "/api/leads?start=2026-11-05&end=2026-11-05&source=live"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.config_mock.return_value = ("fake-access", "fake-secret")
        with patch.object(app, "api_call", return_value=[]) as remote:
            self.assertTrue(self.client.get("/api/status").json()["connected"])
            self.assertNotIn("fake-secret", self.client.get("/api/status").text)
            self.assertEqual(self.client.get(url).status_code, 200)
            payload = remote.call_args.args[2]
            self.assertEqual(payload["Parameter"]["FromDate"], "2026-11-04 18:30:00")
            self.assertEqual(payload["Parameter"]["ToDate"], "2026-11-05 18:29:59")
        self.config_mock.return_value = None
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_origin_and_private_files(self):
        self.assertEqual(self.client.post("/api/connect", headers={"Origin": "https://example.com"}).status_code, 403)
        self.assertEqual(self.client.get("/assets/app.py").status_code, 404)
        self.assertEqual(self.client.get("/local_data/").status_code, 404)
        self.assertEqual(self.client.get("/.env").status_code, 404)
        self.assertEqual(self.client.get("/").headers["cache-control"], "no-store")

    def test_wrapped_date_range_response(self):
        self.config_mock.return_value = ("fake-access", "fake-secret")
        wrapped = {"RecordCount": 229, "Leads": [{"LeadPropertyList": [
            {"Attribute": "ProspectID", "Value": "example-id", "Fields": []},
            {"Attribute": "FirstName", "Value": "Example", "Fields": []},
            {"Attribute": "ModifiedOn", "Value": "2026-11-05 05:24:41.000", "Fields": []},
        ]}]}
        with patch.object(app, "api_call", return_value=wrapped):
            first = self.client.get("/api/leads?start=2026-11-05&end=2026-11-05&source=live").json()
            self.assertEqual(first["leads"][0]["FirstName"], "Example")
            self.assertEqual(first["total"], 229)
            self.assertTrue(first["has_more"])
            last = self.client.get("/api/leads?start=2026-11-05&end=2026-11-05&source=live&page=3").json()
            self.assertFalse(last["has_more"])

    def test_empty_and_unexpected_wrappers(self):
        self.assertEqual(app.normalize_leads({"RecordCount": 0, "Leads": []}), ([], 0))
        with self.assertRaises(app.HTTPException):
            app.normalize_leads({"Status": "Error"})


if __name__ == "__main__":
    unittest.main()
