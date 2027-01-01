# MergeLens Preprocessing User Guide

Use the enriched **Phase 2 Parquet export** from [Data Collection](../data-collection/user-guide.md).

The module filters unusable and confidently non-English PRs, cleans text, prepares author metadata, and identifies exact and near duplicates before assigning splits.

## Run Locally

From `sys-src/backend/preprocessing/` with Python 3.12, substitute the path to your enriched export:

```sh
python -m pip install -r requirements.txt
python run_preprocessing.py --input ../data-collection/output/enriched.parquet --output-dir output
```

Each run generates CSV, Parquet and JSON files with a shared timestamp in their filenames.

Use `--seed` to change the default of 42 and `--no-progress` to hide the progress bars. The input must yield at least ten eligible PRs per outcome after filtering.

## Use the Outputs

- **`preprocessed_<timestamp>.parquet`** contains one row per retained PR, including the cleaned title and description, the `merged` label, author metadata, and `dataset_split` (`train`, `validation`, or `test`).
- **`preprocessed_<timestamp>.csv`** contains the same prepared dataset in CSV format for inspection and analysis.
- **`preprocessing_statistics_<timestamp>.json`** reports preprocessing configuration, exclusions by stage, class and split counts, missing values, runtime, and the input file's SHA-256 hash.

The current preprocessing policy uses an 80/10/10 split ratio, balances both outcomes in each partition, and keeps retained duplicate groups together. Author metadata can still contain nulls.

Prepared datasets and statistics are available in the [MergeLens-Artifacts repository](https://github.com/TimoGraef/MergeLens-Artifacts/tree/main/Preprocessing).

## Inspect the Preprocessing

The `jupyter/` directory within the preprocessing module contains two inspection notebooks:

- **`inspect_preprocessing_process.ipynb`**: Inspects individual preprocessing stages, including text normalization, language filtering, metadata preparation, duplicate detection and dataset splitting.
- **`inspect_preprocessing_result.ipynb`**: Inspects the prepared dataset, including class distribution, split distribution, text characteristics, metadata and dataset integrity.

Both notebooks are also available as HTML reports that can be downloaded and opened directly in a browser.

## Run Tests

From `sys-src/backend/preprocessing/`, run:

```sh
python -m unittest discover -s tests -v
```

## Classifier Integration

From the preprocessing directory, add model-specific token IDs and attention
masks to a prepared Parquet snapshot for the [PR classifier](../pr-classifier/user-guide.md):

```sh
python run_tokenization.py --input "output/preprocessed_<timestamp>.parquet" --output-dir output
```

The command saves the tokenized dataset and statistics. The default sequence
length is 1024 tokens. Inference uses the same pair-tokenization function.

Phase 1 uses only title and description as predictive inputs. Phase 2 uses PRs
with complete author metadata and reports how many rows it skipped.

Note that text and metadata retrieved through the GitHub API may reflect changes made after the pull request was opened. This limitation must be considered when interpreting experimental results.
