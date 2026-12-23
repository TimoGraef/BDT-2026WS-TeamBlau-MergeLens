import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl
import psycopg

from database.import_data import import_file, inspect_file

class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.csv = Path(tmp.name) / "sample.csv"
        self.parquet = self.csv.with_suffix(".parquet")
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.data = pl.DataFrame({
            "title": ["", "Über, тест\nfix"], "pr_id": [10, 11],
            "repo_id": [1, 2], "pr_api": ["a", "b"], "user_api": [None, "c"],
            "description": [None, 'fix "quotes"'], "user_created_at": [None, now],
            "user_followers": [1, None], "user_following": [0, 1],
            "user_public_repos": [1, 2], "user_public_gists": [0, 2],
            "user_has_bio": [False, True], "user_has_public_email": [None, False],
            "merged": [None, False], "opened_at": [now, now], "closed_at": [now, now],
            "terminal_action": ["closed", "closed"], "resolved_by_author": [None, False],
        })
        self.data.write_csv(self.csv)
        self.data.write_parquet(self.parquet)

    def test_reordered_columns(self):
        for path in (self.csv, self.parquet):
            self.assertEqual(inspect_file(path), self.data.columns)

    def test_missing_column(self):
        self.data.drop("merged").write_parquet(self.parquet)
        with self.assertRaisesRegex(ValueError, "merged"):
            inspect_file(self.parquet)

    def test_duplicate_header(self):
        self.csv.write_text("pr_id,pr_id\n")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            inspect_file(self.csv)

    def test_bad_extension(self):
        with self.assertRaises(ValueError):
            inspect_file(self.csv.with_suffix(".txt"))

    @unittest.skipUnless(os.getenv("MERGELENS_TEST_DSN"), "Set MERGELENS_TEST_DSN")
    def test_database_round_trip_and_rollback(self):
        ddl = (Path(__file__).resolve().parents[1] / "init.sql").read_text()
        with psycopg.connect(os.environ["MERGELENS_TEST_DSN"], autocommit=True) as db:
            db.execute(ddl.split(";", 1)[0].replace("CREATE TABLE", "CREATE TEMP TABLE"))
            query = "SELECT * FROM pg_temp.enriched_pull_requests ORDER BY pr_id"
            for path in (self.csv, self.parquet):
                db.execute("TRUNCATE pg_temp.enriched_pull_requests")
                self.assertEqual(import_file(db, path), 2)
                rows = db.execute(query).fetchall()
                self.assertEqual(rows[0][4:6], ("", None))
                self.assertIsNone(rows[0][13])
                self.assertIs(rows[1][13], False)
                self.assertEqual(rows[1][4], "Über, тест\nfix")
                if path == self.csv:
                    expected = rows
                self.assertEqual(rows, expected)
                self.data.with_columns(pl.Series("pr_id", [12, 11])).write_csv(self.csv)
                with self.assertRaises(psycopg.errors.UniqueViolation):
                    import_file(db, self.csv)
                self.assertEqual(db.execute(query).fetchall(), rows)
