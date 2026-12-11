"""Unit tests for pull request filtering."""

import unittest

import polars as pl

from data_filtering import filter_records


class TestDataFiltering(unittest.TestCase):

    def setUp(self):

        self.data = pl.DataFrame(
            {
                "pr_id": [1, 2, 3, 4, 5, 6, 0, -1, None],
                "merged": [
                    True, False, None, True, False,
                    True, True, False, True,
                ],
                "resolved_by_author": [
                    False, False, False, True, True,
                    None, False, False, False,
                ],
            },
            schema={
                "pr_id": pl.Int64,
                "merged": pl.Boolean,
                "resolved_by_author": pl.Boolean,
            },
        )

    def test_keep_valid_records(self):

        filtered, _ = filter_records(self.data)

        self.assertEqual(
            filtered["pr_id"].to_list(), [1, 2]
        )

    def test_filtering_statistics(self):

        _, statistics = filter_records(self.data)

        expected = {
            "input_records": 9,
            "excluded_invalid_pr_id": 3,
            "excluded_unknown_outcome": 1,
            "excluded_self_resolved": 2,
            "excluded_unknown_resolver": 1,
            "remaining_records": 2,
        }

        self.assertEqual(statistics, expected)

    def test_missing_required_column(self):

        data = self.data.drop("merged")

        with self.assertRaises(ValueError):
            filter_records(data)

    def test_invalid_column_type(self):

        data = self.data.with_columns(
            pl.col("merged").cast(pl.String)
        )

        with self.assertRaises(ValueError):
            filter_records(data)

    def test_empty_dataframe(self):

        data = self.data.head(0)

        filtered, statistics = filter_records(data)

        self.assertEqual(filtered.height, 0)
        self.assertEqual(statistics["input_records"], 0)
        self.assertEqual(statistics["remaining_records"], 0)

    def test_original_data_unchanged(self):

        original = self.data.clone()

        filter_records(self.data)

        self.assertTrue(self.data.equals(original))

    def test_preserve_additional_columns(self):

        data = self.data.with_columns(
            pl.lit("Fix bug").alias("title"),
            pl.lit("Example description").alias("description"),
        )

        filtered, _ = filter_records(data)

        self.assertEqual(filtered.columns, data.columns)

    def test_keep_missing_text_and_metadata(self):

        data = self.data.head(2).with_columns(
            pl.lit(None, dtype=pl.String).alias("title"),
            pl.lit(None, dtype=pl.String).alias("description"),
            pl.lit(None, dtype=pl.Int64).alias("user_followers"),
        )

        filtered, _ = filter_records(data)

        self.assertEqual(filtered.height, 2)

    def test_keep_empty_text(self):

        data = self.data.head(2).with_columns(
            pl.lit("").alias("title"),
            pl.lit("").alias("description"),
        )

        filtered, _ = filter_records(data)

        self.assertEqual(filtered.height, 2)

    def test_keep_both_merge_outcomes(self):

        filtered, _ = filter_records(self.data)

        self.assertEqual(
            filtered["merged"].to_list(), [True, False]
        )

    def test_no_double_counting(self):

        data = pl.DataFrame(
            {
                "pr_id": [None],
                "merged": [None],
                "resolved_by_author": [True],
            },
            schema={
                "pr_id": pl.Int64,
                "merged": pl.Boolean,
                "resolved_by_author": pl.Boolean,
            },
        )

        _, statistics = filter_records(data)

        self.assertEqual(
            statistics["excluded_invalid_pr_id"], 1
        )
        self.assertEqual(
            statistics["excluded_unknown_outcome"], 0
        )
        self.assertEqual(
            statistics["excluded_self_resolved"], 0
        )
        self.assertEqual(
            statistics["remaining_records"], 0
        )


if __name__ == "__main__":
    unittest.main()