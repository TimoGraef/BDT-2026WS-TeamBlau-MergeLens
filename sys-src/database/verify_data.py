"""Read-only checks for enriched_pull_requests and optional Phase 2 comparison."""
import argparse
import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from database.import_data import COLUMNS, inspect_file

REQUIRED = ("pr_id", "pr_api", "opened_at", "closed_at", "terminal_action")
NUMBERS = {"pr_id", "repo_id", "user_followers", "user_following",
           "user_public_repos", "user_public_gists"}
FLAGS = {"merged", "resolved_by_author", "user_has_bio", "user_has_public_email"}


def normalize(name, value):
    """Match the typed values fetched from PostgreSQL, preserving missing fields."""
    if value is None:
        return None
    if name in NUMBERS:
        if type(value) not in (str, int):
            raise ValueError(f"Invalid integer in {name}")
        return int(value)
    if name in FLAGS:
        if isinstance(value, bool):
            return value
        if str(value).lower() not in ("true", "false"):
            raise ValueError(f"Expected true or false in {name}")
        return str(value).lower() == "true"
    if name.endswith("_at"):
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if not isinstance(value, datetime):
            raise ValueError(f"Invalid timestamp in {name}")
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return value


def read_source(path: Path):
    """Index a Phase 2 export in memory. PostgreSQL rows are streamed separately."""
    inspect_file(path)
    if path.suffix.lower() == ".csv":
        frame = pl.read_csv(path, infer_schema=False, glob=False)
    else:
        frame = pl.read_parquet(path, glob=False)
    source = {}
    for raw in frame.iter_rows(named=True):
        row = {name: normalize(name, raw[name]) for name in COLUMNS}
        key = row["pr_id"]
        if key is None:
            raise ValueError("Missing source pr_id")
        if key in source:
            raise ValueError(f"Duplicate source pr_id {key}")
        source[key] = row
    return source


def summarize(rows, source=None, *, exact=False):
    """Check the whole table and compare all source fields by PR ID."""
    if exact and source is None:
        raise ValueError("--exact requires --input")
    seen = set()
    changed = Counter()
    mismatches = 0
    report = dict(total=0, merged=0, not_merged=0, unknown=0, duplicate_ids=0,
                  missing_required=0, invalid_actions=0)
    for row in rows:
        key = row["pr_id"]
        report["total"] += 1
        report["duplicate_ids"] += int(key in seen)
        seen.add(key)
        report["missing_required"] += int(any(row[c] is None for c in REQUIRED))
        report["invalid_actions"] += int(row["terminal_action"] not in ("closed", "merged"))
        label = row["merged"]
        report["unknown" if label is None else "merged" if label else "not_merged"] += 1
        if source is not None and key in source:
            fields = [c for c in COLUMNS if row[c] != source[key][c]]
            mismatches += int(bool(fields))
            changed.update(fields)
    report["unique_ids"] = len(seen)
    passed = bool(seen) and not any(report[k] for k in
                                    ("duplicate_ids", "missing_required", "invalid_actions"))
    if source is not None:
        missing = len(source.keys() - seen)
        extra = len(seen - source.keys())
        report.update(source_rows=len(source), missing=missing, extra=extra,
                      changed_rows=mismatches, changed_fields=dict(changed), exact=exact)
        passed = passed and bool(source) and not (missing or mismatches or (exact and extra))
    report["passed"] = passed
    return report


def verify_database(db, path=None, *, exact=False):
    source = read_source(path) if path is not None else None
    fields = sql.SQL(", ").join(map(sql.Identifier, COLUMNS))
    query = sql.SQL("SELECT {} FROM enriched_pull_requests").format(fields)
    with db.transaction(), db.cursor(name="verify_enriched", row_factory=dict_row) as cursor:
        cursor.execute(query)
        return summarize(cursor, source, exact=exact)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Enriched CSV or Parquet file")
    parser.add_argument("--exact", action="store_true", help="Fail on additional database IDs")
    args = parser.parse_args()
    if args.exact and not args.input:
        parser.error("--exact requires --input")
    from database.connection import get_connection
    try:
        with get_connection() as db:
            db.read_only = True
            report = verify_database(db, args.input, exact=args.exact)
    except (OSError, ValueError, csv.Error, psycopg.Error, pl.exceptions.PolarsError) as exc:
        parser.exit(2, f"Verification error: {exc}\n")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
