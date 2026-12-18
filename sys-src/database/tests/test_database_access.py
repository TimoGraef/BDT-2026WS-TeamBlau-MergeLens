"""Run from sys-src with python -m unittest discover -s database/tests -v."""
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl
import psycopg
from polars.testing import assert_frame_equal

from database.import_data import import_file
from database import database_access as repo


def prepared():
    return pl.DataFrame([
        (1, "", None, False, None, 0, 1, 0, None, False, 7, "train"),
        (2, "Fix Ω", "a,b", True, 4, None, 0, 1, True, None, None, "test"),
    ], schema=repo.PREPARED, orient="row")


class RepositoryTests(unittest.TestCase):
    def test_invalid_split(self):
        with self.assertRaises(ValueError):
            repo.load_dataset_split("val")

    def test_missing_column(self):
        with self.assertRaises(ValueError):
            repo.save_preprocessed_pull_requests(prepared().drop("merged"))

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            repo.save_preprocessed_pull_requests(pl.concat([prepared(), prepared()]))

    def test_invalid_partition(self):
        with self.assertRaises(ValueError):
            repo.save_preprocessed_pull_requests(prepared().with_columns(
                pl.lit("other").alias("dataset_split")))

    def test_empty_snapshot(self):
        with self.assertRaises(ValueError):
            repo.save_preprocessed_pull_requests(prepared().clear(), replace=True)

    @unittest.skipUnless(os.getenv("MERGELENS_TEST_DSN"), "Set MERGELENS_TEST_DSN")
    def test_csv_and_parquet_round_trip(self):
        ddl = (Path(__file__).resolve().parents[1] / "init.sql").read_text()
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        rows = [dict(pr_id=i, pr_api=f"https://example.invalid/{i}", title=title,
                     opened_at=now, closed_at=now, merged=i == 2,
                     terminal_action="closed") for i, title in [(1, ""), (2, "Fix Ω")]]
        source = pl.DataFrame(rows, schema=repo.ENRICHED)
        with TemporaryDirectory() as folder, psycopg.connect(
                os.environ["MERGELENS_TEST_DSN"], autocommit=True) as db:
            db.execute("SET search_path TO pg_temp")
            for statement in ddl.split(";")[:2]:
                db.execute(statement.replace("CREATE TABLE", "CREATE TEMP TABLE"))
            for suffix in ("csv", "parquet"):
                with self.subTest(format=suffix):
                    db.execute("TRUNCATE pg_temp.preprocessed_pull_requests, pg_temp.enriched_pull_requests")
                    path = Path(folder) / f"sample.{suffix}"
                    if suffix == "csv":
                        source.write_csv(path)
                    else:
                        source.write_parquet(path)
                    self.assertEqual(import_file(db, path), 2)
                    assert_frame_equal(repo.load_enriched_pull_requests(db=db), source)
                    data = prepared()
                    self.assertEqual(repo.save_preprocessed_pull_requests(data, db=db), 2)
                    assert_frame_equal(repo.load_dataset_split("train", db=db), data.head(1))
                    assert_frame_equal(repo.load_dataset_split("test", db=db), data.tail(1))
                    assert_frame_equal(repo.load_dataset_split("validation", db=db), data.clear())
                    with self.assertRaises(psycopg.errors.UniqueViolation):
                        repo.save_preprocessed_pull_requests(data, db=db)
                    with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                        repo.save_preprocessed_pull_requests(
                            data.with_columns((pl.col("pr_id") + 10)), db=db, replace=True)
                    assert_frame_equal(repo.load_preprocessed_pull_requests(db=db), data)
                    repo.save_preprocessed_pull_requests(data.head(1), db=db, replace=True)
                    assert_frame_equal(repo.load_preprocessed_pull_requests(db=db), data.head(1))
                    assert_frame_equal(repo.load_enriched_pull_requests(db=db), source)
