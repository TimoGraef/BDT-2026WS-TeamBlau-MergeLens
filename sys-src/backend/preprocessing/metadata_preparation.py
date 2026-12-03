"""Validate nullable author metadata and derive account age at PR opening."""

import polars as pl

NUMERIC_COLUMNS = (
    "user_followers", "user_following", "user_public_repos", "user_public_gists",
)
BOOLEAN_COLUMNS = ("user_has_bio", "user_has_public_email")
TIMESTAMP_COLUMNS = ("opened_at", "user_created_at")
REQUIRED_SCHEMA = {
    **dict.fromkeys(NUMERIC_COLUMNS, pl.Int64),
    **dict.fromkeys(BOOLEAN_COLUMNS, pl.Boolean),
    **dict.fromkeys(TIMESTAMP_COLUMNS, pl.Datetime("us", "UTC")),
}


def validate_schema(data: pl.DataFrame) -> None:
    """Reject missing columns or incompatible types rather than silently coercing."""
    for name, dtype in REQUIRED_SCHEMA.items():
        if name not in data.schema:
            raise ValueError(f"Missing required column: {name}")
        if data.schema[name] != dtype:
            raise ValueError(f"Invalid type for {name}: expected {dtype}, got {data.schema[name]}")


def prepare_metadata(data: pl.DataFrame) -> tuple[pl.DataFrame, dict[str, int]]:
    """Preserve rows and nulls; report missing and invalid values separately.

    Account age is measured in completed 24-hour periods. No imputation or
    scaling is performed. Missing counts refer to input values, except for
    account_age_days, whose missing count means either timestamp is absent.
    """
    validate_schema(data)
    stats = {"input_records": data.height}
    for name in REQUIRED_SCHEMA:
        stats[f"missing_{name}"] = data.get_column(name).null_count()

    missing_age = pl.col("opened_at").is_null() | pl.col("user_created_at").is_null()
    invalid_age = (pl.col("opened_at") < pl.col("user_created_at")).fill_null(False)
    # Check timestamp order before truncating to days, including sub-day negatives.
    counts = data.select(
        *[(pl.col(name) < 0).fill_null(False).sum().alias(f"invalid_{name}")
          for name in NUMERIC_COLUMNS],
        missing_age.sum().alias("missing_account_age_days"),
        invalid_age.sum().alias("invalid_account_age_days"),
    ).row(0, named=True)
    stats.update(counts)

    result = data.with_columns(
        *[pl.when(pl.col(name) < 0).then(None).otherwise(pl.col(name)).alias(name)
          for name in NUMERIC_COLUMNS],
        pl.when(missing_age | invalid_age)
        .then(None)
        .otherwise((pl.col("opened_at") - pl.col("user_created_at")).dt.total_days())
        .cast(pl.Int32)
        .alias("account_age_days"),
    )
    stats["remaining_records"] = result.height
    return result, stats
