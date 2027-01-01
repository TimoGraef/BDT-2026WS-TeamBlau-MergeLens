"""Compare a running inference API with the checkpoints on held-out PR records."""

import json
import os
import sys
import unittest
from pathlib import Path
from urllib.request import Request, urlopen


HERE = Path(__file__).resolve().parent
PROBABILITY_TOLERANCE = 1e-5


class TrainedInferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dataset = os.getenv("INFERENCE_TEST_DATASET")
        if not dataset:
            raise unittest.SkipTest("Set INFERENCE_TEST_DATASET to run the trained inference tests.")

        classifier_dir = HERE.parent.parent / "pr-classifier"
        if classifier_dir.is_dir():
            sys.path.insert(0, str(classifier_dir))
        import polars as pl
        from classifier_data import METADATA_FIELDS, file_sha256
        from pr_classifier import read_run

        cls.api_url = os.getenv("INFERENCE_TEST_URL", "http://127.0.0.1:8000").rstrip("/")
        cls.models = Path(os.getenv("MERGELENS_MODEL_DIR", str(HERE.parent / "models")))
        cls.metadata_fields = METADATA_FIELDS
        dataset = Path(dataset)
        dataset_hash = file_sha256(dataset)
        for phase in ("phase1", "phase2"):
            run = read_run(cls.models / phase, phase)
            if run["dataset_sha256"] != dataset_hash:
                raise ValueError(f"Test dataset does not match the {phase} training run")

        test = (pl.read_parquet(dataset)
                .filter(pl.col("dataset_split") == "test")
                .drop_nulls(METADATA_FIELDS)
                .sort(pl.col("input_ids").list.len(), "pr_id"))
        cls.records = []
        for label in (0, 1):
            group = test.filter(pl.col("merged").cast(pl.Int8) == label)
            if group.height < 2:
                raise ValueError(f"Need at least two complete held-out PRs for class {label}")
            cls.records.extend((group.row(0, named=True), group.row(-1, named=True)))

    def predict(self, record, metadata):
        payload = {"title": record["title"], "description": record["description"], **metadata}
        request = Request(f"{self.api_url}/predict", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=120) as response:
            self.assertEqual(response.status, 200)
            return json.load(response)

    def assert_prediction_matches(self, result, expected, phase):
        self.assertTrue(result["model_version"].startswith(f"modernbert-{phase}-"))
        self.assertEqual(result["predicted_class"], "merged" if expected["prediction"] == 1
                         else "closed_without_merge")
        self.assertAlmostEqual(result["merge_probability"], expected["probabilities"][1],
                               delta=PROBABILITY_TOLERANCE)

    def test_health_reports_both_trained_phases(self):
        with urlopen(f"{self.api_url}/health", timeout=10) as response:
            health = json.load(response)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["phases"], ["phase1", "phase2"])
        self.assertTrue(health["model_version"].startswith("modernbert-phase2-"))

    def test_phase1_matches_offline_predictions_and_metadata_fallback(self):
        from pr_classifier import Predictor

        predictor = Predictor(self.models / "phase1", device="cpu")
        for record in self.records:
            with self.subTest(pr_id=record["pr_id"]):
                expected = predictor.predict([record])[0]
                self.assert_prediction_matches(self.predict(record, {}), expected, "phase1")
        record = self.records[0]
        expected = predictor.predict([record])[0]
        partial = {"user_followers": record["user_followers"]}
        self.assert_prediction_matches(self.predict(record, partial), expected, "phase1")

    def test_phase2_matches_offline_predictions(self):
        from pr_classifier import Predictor

        predictor = Predictor(self.models / "phase2", device="cpu")
        for record in self.records:
            with self.subTest(pr_id=record["pr_id"]):
                metadata = {field: record[field] for field in self.metadata_fields}
                expected = predictor.predict([record])[0]
                self.assert_prediction_matches(self.predict(record, metadata), expected, "phase2")


if __name__ == "__main__":
    unittest.main()
