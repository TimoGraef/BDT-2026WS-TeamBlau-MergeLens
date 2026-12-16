# MergeLens Preprocessing User Guide

Use the enriched **Phase 2 Parquet export** from [Data Collection](../data-collection/user-guide.md).
The module filters unusable and confidently non-English PRs, cleans text,
prepares author metadata, and groups near duplicates before assigning splits.

## Run Locally

From `sys-src/backend/preprocessing/` with Python 3.12, substitute the name of
your enriched export:

```sh
python -m pip install -r requirements.txt
python run_preprocessing.py --input ../data-collection/output/enriched.parquet --output output/prepared.parquet --statistics output/statistics.json
```

Choose new output paths for each run. Use `--seed` to change the default of 42
and `--no-progress` to hide the progress bars. The input must yield at least
ten eligible PRs per outcome after filtering.

## Use the Outputs

- **`prepared.parquet`** contains one row per retained PR, including the cleaned
  title and description, the `merged` label, author metadata, and `dataset_split`
  (`train`, `validation`, or `test`). Splits use an 80/10/10 ratio, balance both
  outcomes in each partition, and keep retained near-duplicate groups together.
  Author metadata can still contain nulls.
- **`statistics.json`** reports exclusions by stage, class and split counts,
  missing values, runtime, and the input file's SHA-256 hash.

Add model-specific token IDs and attention masks before passing the Parquet
snapshot to the [PR classifier](../pr-classifier/user-guide.md). Supply complete
author metadata for a Phase 2 classifier run.
