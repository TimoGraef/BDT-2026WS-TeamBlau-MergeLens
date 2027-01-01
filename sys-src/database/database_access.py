"""Polars access to MergeLens PostgreSQL tables. Pass db to reuse a connection."""
from contextlib import nullcontext

import polars as pl
from psycopg import sql

from database.connection import get_connection

UTC = pl.Datetime("us", "UTC")
AUTHOR = {
    "user_followers": pl.Int64, "user_following": pl.Int64,
    "user_public_repos": pl.Int64, "user_public_gists": pl.Int64,
    "user_has_bio": pl.Boolean, "user_has_public_email": pl.Boolean,
}
ENRICHED = {
    "pr_id": pl.Int64, "repo_id": pl.Int64, "pr_api": pl.String,
    "user_api": pl.String, "title": pl.String, "description": pl.String,
    "user_created_at": UTC, **AUTHOR, "merged": pl.Boolean,
    "opened_at": UTC, "closed_at": UTC, "terminal_action": pl.String,
    "resolved_by_author": pl.Boolean,
}
PREPARED = {
    "pr_id": pl.Int64, "title": pl.String, "description": pl.String,
    "merged": pl.Boolean, **AUTHOR, "account_age_days": pl.Int32,
    "dataset_split": pl.String,
}
SPLITS = ("train", "validation", "test")


def _connection(db):
    return get_connection() if db is None else nullcontext(db)


def _columns(schema):
    return sql.SQL(", ").join(map(sql.Identifier, schema))


def _read(table, schema, db, split=None):
    query = sql.SQL("SELECT {} FROM {}").format(_columns(schema), sql.Identifier(table))
    if split is not None:
        query += sql.SQL(" WHERE dataset_split = %s")
    query += sql.SQL(" ORDER BY pr_id")
    with _connection(db) as conn, conn.cursor() as cursor:
        cursor.execute(query, (split,) if split is not None else ())
        return pl.DataFrame(cursor.fetchall(), schema=schema, orient="row")


def load_enriched_pull_requests(*, db=None) -> pl.DataFrame:
    """Load all Phase 2 rows, including unknown outcomes."""
    return _read("enriched_pull_requests", ENRICHED, db)


def load_preprocessed_pull_requests(*, db=None) -> pl.DataFrame:
    """Load all prepared rows in the pipeline's output column order."""
    return _read("preprocessed_pull_requests", PREPARED, db)


def load_dataset_split(split: str, *, db=None) -> pl.DataFrame:
    """Read one training, validation or test partition."""
    if split not in SPLITS:
        raise ValueError(f"Expected one of {SPLITS}")
    return _read("preprocessed_pull_requests", PREPARED, db, split)


def save_preprocessed_pull_requests(data: pl.DataFrame, *, db=None, replace=False) -> int:
    """Append by default. replace=True atomically replaces the entire prepared table."""
    if data.is_empty() or set(data.columns) != set(PREPARED):
        raise ValueError(f"Expected a non-empty dataset with columns {list(PREPARED)}")
    if any(data.schema[name] != dtype for name, dtype in PREPARED.items()):
        raise ValueError("Column types must match the preprocessing output schema")
    if any(data[name].null_count() for name in ("pr_id", "merged", "dataset_split")):
        raise ValueError("Missing PR ID, target label or partition")
    if data["pr_id"].n_unique() != data.height:
        raise ValueError("Duplicate PR IDs")
    if not data["dataset_split"].is_in(SPLITS).all():
        raise ValueError(f"Expected one of {SPLITS}")
    statement = sql.SQL("COPY preprocessed_pull_requests ({}) FROM STDIN").format(
        _columns(PREPARED))
    with _connection(db) as conn, conn.transaction(), conn.cursor() as cursor:
        if replace:
            cursor.execute("LOCK TABLE preprocessed_pull_requests IN SHARE ROW EXCLUSIVE MODE")
            cursor.execute("DELETE FROM preprocessed_pull_requests")
        with cursor.copy(statement) as copy:
            for row in data.select(list(PREPARED)).iter_rows():
                copy.write_row(row)
        return cursor.rowcount
