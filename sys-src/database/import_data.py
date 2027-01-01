"""Import one MergeLens Phase 2 export into PostgreSQL."""
import argparse
import csv
from pathlib import Path

import polars as pl
import psycopg
from psycopg import sql

COLUMNS = """pr_id repo_id pr_api user_api title description user_created_at
user_followers user_following user_public_repos user_public_gists user_has_bio
user_has_public_email merged opened_at closed_at terminal_action resolved_by_author""".split()


def inspect_file(path: Path) -> list[str]:
    """Validate field names and preserve the source order for COPY."""
    extension = path.suffix.lower()
    if extension == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            names = next(csv.reader(stream, strict=True), [])
    elif extension == ".parquet":
        names = list(pl.read_parquet_schema(path))
    else:
        raise ValueError("Expected a .csv or .parquet file")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate column names")
    if set(names) != set(COLUMNS):
        missing = sorted(set(COLUMNS) - set(names))
        extra = sorted(set(names) - set(COLUMNS))
        raise ValueError(f"Expected Phase 2 export. Missing {missing}, unexpected {extra}")
    return names


def import_file(db: psycopg.Connection, path: Path) -> int:
    """Insert a whole file atomically. Duplicate IDs fail the entire import."""
    names = inspect_file(path)
    fields = sql.SQL(", ").join(map(sql.Identifier, names))
    statement = sql.SQL("COPY enriched_pull_requests ({}) FROM STDIN").format(fields)
    with db.transaction(), db.cursor() as cursor:
        cursor.execute("SET LOCAL TIME ZONE 'UTC'")
        if path.suffix.lower() == ".csv":
            # Keep raw quoting so PostgreSQL distinguishes NULL from "".
            statement += sql.SQL(" WITH (FORMAT CSV, HEADER TRUE, ENCODING 'UTF8')")
            with path.open("rb") as stream, cursor.copy(statement) as copy:
                if stream.read(3) != b"\xef\xbb\xbf":
                    stream.seek(0)
                while block := stream.read(1024 * 1024):
                    copy.write(block)
        else:
            with cursor.copy(statement) as copy:
                for batch in pl.scan_parquet(path, glob=False).collect_batches(chunk_size=10000):
                    for row in batch.iter_rows():
                        copy.write_row(row)
        return cursor.rowcount


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="Check column names only, offline")
    args = parser.parse_args()
    try:
        if args.check:
            names = inspect_file(args.input)
            print(f"All {len(names)} Phase 2 columns present. No rows imported.")
            return
        from database.connection import get_connection
        with get_connection() as db:
            count = import_file(db, args.input)
        print(f"Imported {count} rows into enriched_pull_requests.")
    except psycopg.errors.UniqueViolation:
        parser.exit(1, "Duplicate pr_id. Import rolled back. Use only one format per export.\n")
    except (OSError, ValueError, csv.Error, psycopg.Error, pl.exceptions.PolarsError) as exc:
        parser.exit(1, f"Import failed: {exc}\n")


if __name__ == "__main__":
    main()
