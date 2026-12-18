"""Filter enriched pull requests for model training."""

import polars as pl


REQUIRED_SCHEMA = {
    "pr_id": pl.Int64,
    "merged": pl.Boolean,
    "resolved_by_author": pl.Boolean,
}


def validate_schema(data: pl.DataFrame) -> None:
    """Validate the columns required for filtering."""

    for column, expected_type in REQUIRED_SCHEMA.items():

        if column not in data.columns:
            raise ValueError(f"Missing required column: {column}")

        actual_type = data.schema[column]

        if actual_type != expected_type:
            raise ValueError(
                f"Invalid type for {column}: "
                f"expected {expected_type}, got {actual_type}"
            )


def filter_records(
    data: pl.DataFrame,
) -> tuple[pl.DataFrame, dict[str, int]]:
    """Remove invalid and unsuitable pull requests."""

    validate_schema(data)

    statistics = {
        "input_records": data.height,
    }

    rules = [
        (
            "excluded_invalid_pr_id",
            pl.col("pr_id").is_not_null()
            & (pl.col("pr_id") > 0),
        ),
        (
            "excluded_unknown_outcome",
            pl.col("merged").is_not_null(),
        ),
        (
            "excluded_self_resolved",
            pl.col("resolved_by_author").ne(True).fill_null(True),
        ),
        (
            "excluded_unknown_resolver",
            pl.col("resolved_by_author").is_not_null(),
        ),
    ]

    filtered = data

    for reason, keep_condition in rules:

        previous_count = filtered.height

        filtered = filtered.filter(keep_condition)

        statistics[reason] = previous_count - filtered.height

    statistics["remaining_records"] = filtered.height

    return filtered, statistics