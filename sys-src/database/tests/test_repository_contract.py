"""Offline checks for the preprocessing/database boundary."""
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import polars as pl
import psycopg
from polars.testing import assert_frame_equal

from database import database_access as repo


def snapshot():
    return pl.DataFrame(
        [
            (2**40, "Fix Ω", None, True, 0, 3, 5, 7, False, True, 0, "test"),
            (22, None, "a,b", False, 8, 6, 4, 2, True, False, 15, "train"),
            (31, "", "line\nbreak", True, None, None, 1, 0, None, None, None, "validation"),
        ],
        schema=repo.PREPARED,
        orient="row",
    )


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.data = snapshot()
        self.connect = self.enterContext(patch.object(repo, "get_connection"))

    def reject(self, data, message):
        for replace in (False, True):
            with self.subTest(replace=replace):
                with self.assertRaisesRegex(ValueError, message):
                    repo.save_preprocessed_pull_requests(data, replace=replace)
                self.connect.assert_not_called()

    def test_partial_missing_identifiers_labels_and_splits(self):
        for name in ("pr_id", "merged", "dataset_split"):
            with self.subTest(column=name):
                changed = self.data.with_columns(
                    pl.when(pl.col("pr_id") == 22)
                    .then(None)
                    .otherwise(pl.col(name))
                    .alias(name)
                )
                self.assertEqual(changed[name].null_count(), 1)
                self.reject(changed, "Missing")

    def test_rejects_implicitly_convertible_column_types(self):
        for column, dtype in (
            ("pr_id", pl.String),
            ("merged", pl.Int8),
            ("account_age_days", pl.Int64),
            ("user_followers", pl.Float64),
            ("user_has_bio", pl.String),
            ("dataset_split", pl.Categorical),
        ):
            with self.subTest(column=column):
                changed = self.data.with_columns(pl.col(column).cast(dtype))
                self.reject(changed, "Column types")

    def test_untyped_all_null_optional_column(self):
        changed = self.data.with_columns(pl.lit(None).alias("description"))
        self.reject(changed, "Column types")

    def test_enrichment_fields_cannot_enter_prepared_snapshot(self):
        changed = self.data.with_columns(pl.lit("closed").alias("terminal_action"))
        self.reject(changed, "columns")

    def test_same_width_with_renamed_field(self):
        changed = self.data.rename({"description": "body"})
        self.reject(changed, "columns")

    def test_same_pr_with_different_label_and_split(self):
        duplicate = self.data.head(1).with_columns(
            pl.lit("train").alias("dataset_split"),
            pl.lit(False).alias("merged"),
        )
        self.reject(pl.concat([self.data, duplicate]), "Duplicate PR IDs")

    def test_one_invalid_partition_among_valid_rows(self):
        for value in ("Train", "train ", "", "dev"):
            with self.subTest(value=value):
                changed = self.data.with_columns(
                    pl.when(pl.col("pr_id") == 22)
                    .then(pl.lit(value))
                    .otherwise(pl.col("dataset_split"))
                    .alias("dataset_split")
                )
                self.reject(changed, "Expected one of")

    def test_invalid_read_cannot_fall_back_to_full_table(self):
        for value in (None, "", "VALIDATION", "test ", "training"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    repo.load_dataset_split(value)
                self.connect.assert_not_called()


class RepositoryBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock(spec=psycopg.Connection)
        self.cursor = self.db.cursor.return_value.__enter__.return_value
        self.copy = self.cursor.copy.return_value.__enter__.return_value
        self.data = snapshot()
        self.cursor.rowcount = self.data.height
        self.connect = self.enterContext(patch.object(repo, "get_connection"))

    def test_reordered_fields_are_written_in_copy_order(self):
        reordered = self.data.select(list(reversed(self.data.columns)))
        count = repo.save_preprocessed_pull_requests(reordered, db=self.db)
        self.assertEqual(count, 3)
        query = self.cursor.copy.call_args.args[0].as_string()
        expected = ", ".join(f'"{name}"' for name in self.data.columns)
        self.assertIn(f"({expected})", query)
        self.assertEqual(
            self.copy.write_row.call_args_list,
            [call(row) for row in self.data.rows()],
        )
        self.cursor.execute.assert_not_called()

    def test_borrowed_connection_stays_under_caller_control(self):
        self.cursor.fetchall.return_value = self.data.rows()
        repo.save_preprocessed_pull_requests(self.data, db=self.db)
        result = repo.load_preprocessed_pull_requests(db=self.db)
        assert_frame_equal(result, self.data)
        self.connect.assert_not_called()
        self.db.close.assert_not_called()
        self.db.commit.assert_not_called()
        self.db.rollback.assert_not_called()
        self.db.__exit__.assert_not_called()

    def test_owned_connection_is_released_after_read(self):
        owner = self.connect.return_value
        owner.__enter__.return_value = self.db
        self.cursor.fetchall.return_value = []
        result = repo.load_enriched_pull_requests()
        self.connect.assert_called_once_with()
        owner.__exit__.assert_called_once_with(None, None, None)
        assert_frame_equal(result, pl.DataFrame(schema=repo.ENRICHED))

    def test_read_failure_reaches_connection_manager(self):
        owner = self.connect.return_value
        owner.__enter__.return_value = self.db
        failure = psycopg.OperationalError("read interrupted")
        self.cursor.fetchall.side_effect = failure
        with self.assertRaises(psycopg.OperationalError) as caught:
            repo.load_dataset_split("train")
        self.assertIs(caught.exception, failure)
        self.assertIs(owner.__exit__.call_args.args[1], failure)

    def test_each_split_is_bound_separately_and_ordered(self):
        for split in ("train", "validation", "test"):
            with self.subTest(split=split):
                expected = self.data.filter(pl.col("dataset_split") == split)
                self.cursor.fetchall.return_value = expected.rows()
                result = repo.load_dataset_split(split, db=self.db)
                query, params = self.cursor.execute.call_args.args
                self.assertEqual(params, (split,))
                self.assertIn("WHERE dataset_split = %s", query.as_string())
                self.assertTrue(query.as_string().endswith("ORDER BY pr_id"))
                assert_frame_equal(result, expected)

    def test_empty_partition_retains_training_schema(self):
        self.cursor.fetchall.return_value = []
        result = repo.load_dataset_split("validation", db=self.db)
        assert_frame_equal(result, self.data.clear())

    def test_full_snapshot_has_no_partition_filter(self):
        self.cursor.fetchall.return_value = []
        result = repo.load_preprocessed_pull_requests(db=self.db)
        query, params = self.cursor.execute.call_args.args
        self.assertNotIn("WHERE", query.as_string())
        self.assertIn("ORDER BY pr_id", query.as_string())
        self.assertEqual(params, ())
        assert_frame_equal(result, self.data.clear())

    def test_replacement_acquires_lock_before_deleting(self):
        events = []
        self.cursor.execute.side_effect = lambda sql: events.append(sql.split()[0])
        self.copy.write_row.side_effect = lambda row: events.append(row[0])
        repo.save_preprocessed_pull_requests(self.data, db=self.db, replace=True)
        self.assertEqual(events, ["LOCK", "DELETE", *self.data["pr_id"].to_list()])

    def test_failed_lock_prevents_delete_and_copy(self):
        self.cursor.execute.side_effect = psycopg.errors.LockNotAvailable()
        with self.assertRaises(psycopg.errors.LockNotAvailable):
            repo.save_preprocessed_pull_requests(self.data, db=self.db, replace=True)
        self.cursor.execute.assert_called_once()
        self.cursor.copy.assert_not_called()

    def test_second_row_failure_exits_transaction_with_original_error(self):
        failure = psycopg.errors.ForeignKeyViolation("missing parent")
        self.copy.write_row.side_effect = [None, failure]
        with self.assertRaises(psycopg.errors.ForeignKeyViolation) as caught:
            repo.save_preprocessed_pull_requests(self.data, db=self.db, replace=True)
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.copy.write_row.call_count, 2)
        transaction = self.db.transaction.return_value
        self.assertIs(transaction.__exit__.call_args.args[1], failure)
        self.db.close.assert_not_called()

    def test_copy_finalization_error_prevents_success_count(self):
        failure = psycopg.errors.CheckViolation("invalid age")
        self.cursor.copy.return_value.__exit__.side_effect = failure
        with self.assertRaises(psycopg.errors.CheckViolation):
            repo.save_preprocessed_pull_requests(self.data, db=self.db)
        self.assertEqual(self.copy.write_row.call_count, 3)
        transaction = self.db.transaction.return_value
        self.assertIs(transaction.__exit__.call_args.args[1], failure)


@unittest.skipUnless(os.getenv("MERGELENS_TEST_DSN"), "Set MERGELENS_TEST_DSN")
class TransactionTests(unittest.TestCase):
    """Use session-local tables only, including for destructive replacement tests."""

    def setUp(self):

        self.db = psycopg.connect(os.environ["MERGELENS_TEST_DSN"], autocommit=True)
        self.addCleanup(self.db.close)
        self.db.execute("SET search_path TO pg_temp")
        ddl = (Path(__file__).resolve().parents[1] / "init.sql").read_text(encoding="utf-8")
        for statement in ddl.split(";")[:2]:
            self.db.execute(statement.replace("CREATE TABLE", "CREATE TEMP TABLE"))
        self.data = snapshot()
        for key, label in self.data.select("pr_id", "merged").iter_rows():
            self.db.execute(
                """INSERT INTO pg_temp.enriched_pull_requests
                   (pr_id, pr_api, opened_at, closed_at, terminal_action, merged)
                   VALUES (%s, %s, now(), now(), %s, %s)""",
                (key, f"https://example.invalid/{key}", "merged" if label else "closed", label),
            )

    def assertStored(self, expected):
        actual = repo.load_preprocessed_pull_requests(db=self.db)
        assert_frame_equal(actual, expected.sort("pr_id"))

    def test_outer_rollback_undoes_successful_replacement(self):
        original = self.data.head(1)
        repo.save_preprocessed_pull_requests(original, db=self.db)
        with self.db.transaction(force_rollback=True):
            repo.save_preprocessed_pull_requests(self.data, db=self.db, replace=True)
            self.assertStored(self.data)
        self.assertStored(original)

    def test_failed_nested_append_preserves_pending_changes(self):
        with self.db.transaction():
            repo.save_preprocessed_pull_requests(self.data.tail(1), db=self.db)
            with self.assertRaises(psycopg.errors.UniqueViolation):
                repo.save_preprocessed_pull_requests(self.data, db=self.db)
            self.assertStored(self.data.tail(1))
            repo.save_preprocessed_pull_requests(self.data.head(2), db=self.db)
        self.assertStored(self.data)

    def test_invalid_last_age_restores_entire_snapshot(self):
        repo.save_preprocessed_pull_requests(self.data, db=self.db)
        invalid = self.data.with_columns(
            pl.Series("account_age_days", [1, 0, -1], dtype=pl.Int32)
        )
        with self.assertRaises(psycopg.errors.CheckViolation):
            repo.save_preprocessed_pull_requests(invalid, db=self.db, replace=True)
        self.assertStored(self.data)

    def test_replacement_moves_pr_between_disjoint_partitions(self):
        repo.save_preprocessed_pull_requests(self.data, db=self.db)
        moved = self.data.with_columns(pl.lit("train").alias("dataset_split"))
        repo.save_preprocessed_pull_requests(moved, db=self.db, replace=True)
        for split in ("test", "validation"):
            with self.subTest(split=split):
                actual = repo.load_dataset_split(split, db=self.db)
                assert_frame_equal(actual, self.data.clear())
        train = repo.load_dataset_split("train", db=self.db)
        assert_frame_equal(train, moved.sort("pr_id"))
