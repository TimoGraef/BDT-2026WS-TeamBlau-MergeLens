import json
import os
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API_URL = os.getenv("INFERENCE_TEST_URL", "").rstrip("/")


class InferenceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not API_URL:
            raise unittest.SkipTest("Set INFERENCE_TEST_URL to run the HTTP integration tests.")

    def test_health_identifies_dummy(self):
        with urlopen(f"{API_URL}/health", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response),
                             {"status": "ok", "model_version": "dummy-random-v1"})

    def test_predict_returns_consistent_merge_probability(self):
        for description in ("", "Checks malformed input."):
            with self.subTest(description=description):
                request = self.prediction({"title": "Handle empty input", "description": description})
                with urlopen(request, timeout=5) as response:
                    result = json.load(response)
                probability = result["merge_probability"]
                self.assertIsInstance(probability, float)
                self.assertTrue(0 <= probability <= 1)
                expected = "merged" if probability >= 0.5 else "closed_without_merge"
                self.assertEqual(result["predicted_class"], expected)
                self.assertEqual(result["model_version"], "dummy-random-v1")
                self.assertIsNone(result["warning"])
                self.assertGreaterEqual(result["latency_ms"], 0)

    def test_predict_rejects_invalid_input(self):
        for payload in (
            {"title": "  ", "description": ""},
            {"title": "Fix parser"},
            {"title": "Fix parser", "description": None},
            {"title": "Fix parser", "description": "", "repo_id": 1},
            {"title": "Fix parser", "description": "", "merged": True},
            {"title": "Fix parser", "description": "", "user_followers": -1},
            {"title": "Fix parser", "description": "", "user_public_gists": 2**63},
            {"title": "Fix parser", "description": "", "user_has_bio": "false"},
            {"title": "Fix parser", "description": "", "account_age_days": 2**31},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPError) as error:
                    urlopen(self.prediction(payload), timeout=5)
                self.assertEqual(error.exception.code, 422)

    def test_predict_accepts_contributor_metadata(self):
        payload = {
            "title": "Fix parser",
            "description": "Handle empty input.",
            "user_followers": 0,
            "user_following": 1,
            "user_public_repos": 12,
            "user_public_gists": 2,
            "user_has_bio": False,
            "user_has_public_email": True,
            "account_age_days": 347,
        }
        unknown = dict.fromkeys(payload.keys() - {"title", "description"})
        for request in (payload, {**payload, **unknown}):
            with urlopen(self.prediction(request), timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)["model_version"], "dummy-random-v1")

    def test_frontend_cors_preflight(self):
        origin = "http://localhost:3000"
        request = Request(f"{API_URL}/predict", method="OPTIONS", headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        })
        with urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], origin)
            self.assertIn("POST", response.headers["Access-Control-Allow-Methods"])

    @staticmethod
    def prediction(payload):
        return Request(f"{API_URL}/predict", data=json.dumps(payload).encode(),
                       headers={"Content-Type": "application/json"})


if __name__ == "__main__":
    API_URL = API_URL or "http://127.0.0.1:8000"
    unittest.main()
