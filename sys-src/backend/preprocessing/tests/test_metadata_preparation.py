import unittest
from datetime import datetime, timedelta, timezone

import polars as pl
from polars.testing import assert_frame_equal

from metadata_preparation import (
    BOOLEAN_COLUMNS, NUMERIC_COLUMNS, REQUIRED_SCHEMA, prepare_metadata,
)


class TestMetadataPreparation(unittest.TestCase):
    def setUp(self):
        self.created = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.base = {
            **dict.fromkeys(NUMERIC_COLUMNS, 10),
            **dict.fromkeys(BOOLEAN_COLUMNS, True),
            "user_created_at": self.created,
            "opened_at": self.created + timedelta(days=10),
            "pr_id": 1,
            "title": "Fix parser",
        }

    def frame(self, *overrides):
        return pl.from_dicts(
            [{**self.base, **row} for row in overrides],
            schema={**REQUIRED_SCHEMA, "pr_id": pl.Int64, "title": pl.String},
        )

    def test_account_age(self):
        result, _ = prepare_metadata(self.frame({}))
        self.assertEqual(result["account_age_days"].to_list(), [10])
        self.assertEqual(result.schema["account_age_days"], pl.Int32)

    def test_completed_days(self):
        data = self.frame(*[{"opened_at": self.created + delta} for delta in (
            timedelta(0), timedelta(hours=23), timedelta(days=1, hours=23),
        )])
        result, _ = prepare_metadata(data)
        self.assertEqual(result["account_age_days"].to_list(), [0, 0, 1])

    def test_missing_timestamps(self):
        result, stats = prepare_metadata(self.frame(
            {"opened_at": None}, {"user_created_at": None},
            {"opened_at": None, "user_created_at": None},
        ))
        self.assertEqual(result["account_age_days"].to_list(), [None] * 3)
        self.assertEqual(stats["missing_account_age_days"], 3)
        self.assertEqual(stats["invalid_account_age_days"], 0)

    def test_negative_ages(self):
        result, stats = prepare_metadata(self.frame(
            {"opened_at": self.created - timedelta(days=2)},
            {"opened_at": self.created - timedelta(microseconds=1)},
        ))
        self.assertEqual(result["account_age_days"].to_list(), [None, None])
        self.assertEqual(stats["invalid_account_age_days"], 2)
        self.assertEqual(stats["missing_account_age_days"], 0)

    def test_numeric_validation(self):
        result, stats = prepare_metadata(self.frame(
            dict.fromkeys(NUMERIC_COLUMNS, -1), dict.fromkeys(NUMERIC_COLUMNS, None),
            dict.fromkeys(NUMERIC_COLUMNS, 0), {},
        ))
        for name in NUMERIC_COLUMNS:
            self.assertEqual(result[name].to_list(), [None, None, 0, 10])
            self.assertEqual(result.schema[name], pl.Int64)
            self.assertEqual(stats[f"invalid_{name}"], 1)
            self.assertEqual(stats[f"missing_{name}"], 1)

    def test_boolean_values(self):
        result, stats = prepare_metadata(self.frame(
            dict.fromkeys(BOOLEAN_COLUMNS, False), dict.fromkeys(BOOLEAN_COLUMNS, None), {},
        ))
        for name in BOOLEAN_COLUMNS:
            self.assertEqual(result[name].to_list(), [False, None, True])
            self.assertEqual(stats[f"missing_{name}"], 1)

    def test_missing_columns(self):
        for name in REQUIRED_SCHEMA:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                prepare_metadata(self.frame({}).drop(name))

    def test_wrong_types(self):
        for name in REQUIRED_SCHEMA:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                prepare_metadata(self.frame({}).with_columns(pl.lit("invalid").alias(name)))

    def test_empty_data(self):
        result, stats = prepare_metadata(self.frame({}).head(0))
        self.assertEqual(result.height, 0)
        self.assertEqual(result.schema["account_age_days"], pl.Int32)
        self.assertTrue(all(value == 0 for value in stats.values()))

    def test_preserve_input_and_unrelated_columns(self):
        data = self.frame({"user_followers": -1}, {"pr_id": 2, "title": "Other"})
        original = data.clone()
        result, stats = prepare_metadata(data)
        assert_frame_equal(data, original)
        assert_frame_equal(result.select("pr_id", "title", *["opened_at", "user_created_at"]),
                           data.select("pr_id", "title", "opened_at", "user_created_at"))
        self.assertEqual(stats["input_records"], 2)
        self.assertEqual(stats["remaining_records"], 2)


if __name__ == "__main__":
    unittest.main()
