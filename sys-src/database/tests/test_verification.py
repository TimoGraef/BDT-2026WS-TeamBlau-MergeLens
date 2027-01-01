"""Verification tests using synthetic Phase 2 exports."""
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl
import psycopg

from database.import_data import COLUMNS, import_file
from database.verify_data import read_source, summarize, verify_database


def record(key=1, **values):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return {**dict.fromkeys(COLUMNS), "pr_id": key, "pr_api": "https://example.invalid",
            "title": "", "description": None, "opened_at": now, "closed_at": now,
            "terminal_action": "closed", **values}


class VerificationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.csv = Path(folder.name) / "export.csv"
        self.parquet = self.csv.with_suffix(".parquet")
        self.rows = [record(), record(2, merged=False, title='Fix "ß",\nтест'),
                     record(3, merged=True, resolved_by_author=False, user_followers=0)]
        frame = pl.DataFrame(self.rows)
        frame.write_csv(self.csv)
        frame.write_parquet(self.parquet)

    def test_formats_and_unknowns(self):
        for path in (self.csv, self.parquet):
            source = read_source(path)
            self.assertEqual(source, {r["pr_id"]: r for r in self.rows})
            report = summarize(reversed(self.rows), source)
            self.assertTrue(report["passed"])
            for field in ("merged", "not_merged", "unknown"):
                self.assertEqual(report[field], 1)

    def test_empty(self):
        self.assertFalse(summarize([])["passed"])
        self.assertFalse(summarize(self.rows, {})["passed"])

    def test_corrupt_rows(self):
        report = summarize([record(), record(terminal_action="bad", opened_at=None)])
        self.assertFalse(report["passed"])
        for field in ("duplicate_ids", "missing_required", "invalid_actions"):
            self.assertEqual(report[field], 1)

    def test_null_is_distinct_from_empty_or_false(self):
        report = summarize([record(description="", merged=False)], {1: record()})
        self.assertFalse(report["passed"])
        self.assertEqual(report["changed_fields"], {"description": 1, "merged": 1})

    def test_missing_and_extra(self):
        report = summarize([record(2)], {1: record()})
        self.assertFalse(report["passed"])
        self.assertEqual((report["missing"], report["extra"]), (1, 1))

    def test_multiple_imports(self):
        source = {1: record()}
        self.assertTrue(summarize(self.rows, source)["passed"])
        self.assertFalse(summarize(self.rows, source, exact=True)["passed"])

    def test_duplicate_source(self):
        pl.DataFrame([record(), record()]).write_csv(self.csv)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            read_source(self.csv)

    @unittest.skipUnless(os.getenv("MERGELENS_TEST_DSN"), "Set MERGELENS_TEST_DSN")
    def test_postgres(self):
        ddl = (Path(__file__).resolve().parents[1] / "init.sql").read_text()
        with psycopg.connect(os.environ["MERGELENS_TEST_DSN"], autocommit=True) as db:
            db.execute(ddl.split(";", 1)[0].replace("CREATE TABLE", "CREATE TEMP TABLE"))
            import_file(db, self.csv)
            self.assertTrue(verify_database(db)["passed"])
            for path in (self.csv, self.parquet):
                self.assertTrue(verify_database(db, path, exact=True)["passed"])
            db.execute("UPDATE pg_temp.enriched_pull_requests SET title = NULL WHERE pr_id = 1")
            self.assertFalse(verify_database(db, self.csv)["passed"])
