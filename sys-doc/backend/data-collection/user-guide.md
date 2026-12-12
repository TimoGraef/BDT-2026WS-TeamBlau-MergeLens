# MergeLens Data Collection User Guide

The two phases run independently. Phase 1 collects pull requests (PRs) from GH Archive. Phase 2 reads a Phase 1 Parquet file and enriches a sample through the GitHub API. If the required Parquet file already exists, start with Phase 2.

## Phase 1 Archive Collection

Start Docker Desktop and run the following command in PowerShell from the repository root.

```powershell
.\sys-src\backend\data-collection\run.bat
```

By default, collection starts on January 1, 2026 and ends at the start of the current UTC day. To select a different interval, pass `--start 2026-11-01T00:00:00Z --end 2026-11-08T00:00:00Z`. The end is exclusive. Public archive access is unauthenticated. Phase 1 exports PRs whose opening and terminal events both fall within the interval.

## Phase 2 GitHub API Enrichment

Set `GITHUB_TOKEN` in the local `sys-src/backend/data-collection/.env` file. Use `--source` to specify the name of a Phase 1 Parquet file in the output directory. The following example requests 20,000 PRs from each archived action group, `closed` and `merged`.

```powershell
.\sys-src\backend\data-collection\run_enrichment.bat `
  --source pull_requests_20260101T000000Z_20261128T000000Z.parquet `
  --closed 20000 --merged 20000 --seed 42
```

The default target is 1,000 PRs per group. For a smoke test, use `--closed 1 --merged 1`. The seed makes sampling reproducible. Phase 2 replaces inaccessible PRs, PRs with mismatched IDs, and PRs from confirmed bots with unused candidates from the same group. It respects GitHub's API rate limits automatically.

Set `--include-resolved-by-author false` to retain only PRs confirmed to have been resolved by someone other than the author. PRs with an unknown resolver are also excluded. The collector selects replacements to meet the requested counts and records both exclusion reasons in the summary. The default is `true`, which retains author-resolved PRs and PRs with an unknown resolver.

With `false`, the collector requests the Issue first and skips the PR request when the Issue matches the archived PR and author URL and shows that the author closed it. Remaining candidates go through the PR identity, merge-status, and actor checks. A prefetched Issue response is reused when it matches the Issue URL from the verified PR. The prefilter can exclude eligible merges. In the audit, one of 1,000 merges performed by another user had the author listed in `closed_by`. The summary reports the number of early exclusions.

The sample sizes refer to the archived `terminal_action`. The GitHub API supplies the `merged` value used for labeling. `true` maps to `1`, `false` maps to `0`, and `null` indicates an unknown outcome. PR text and profile fields reflect the current API response and may have changed since the PR was opened.

## Outputs and Resuming a Run

Both phases write CSV, Parquet, and a JSON summary to `sys-src/backend/data-collection/output/`. New Phase 2 exports use names such as `20260101T000000Z_20261128T000000Z_e_c20000_m20000_s42_<run-id>.csv`. The `c` and `m` values are the requested action counts, `s` is the seed, and `a0` appears when author-resolved PRs are excluded. Phase 2 publishes its JSON summary on completion with the final group counts, replacement counts, and API request totals.

Use the [enrichment inspection notebook](../../../sys-src/backend/data-collection/inspect-enrichment.ipynb) to review column coverage, duplicate rows excluding `pr_id`, merge outcomes, and resolution by author. Select a Jupyter kernel with `pandas` and `matplotlib`, and set `CSV_PATH` to inspect a different Phase 2 export.

Phase 2 also writes a run-specific log with UTC timestamps in the output directory. The console prints its path at startup. To follow the most recently updated enrichment log from a second PowerShell window, run these commands from the repository root.

```powershell
$log = Get-ChildItem .\sys-src\backend\data-collection\output\*.log |
    Where-Object { $_.Name -match '_e_c\d+_m\d+_s\d+|_enriched_' } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
Get-Content -LiteralPath $log.FullName -Tail 20 -Wait
```

To resume an interrupted run, rerun the same command. Phase 1 reuses completed daily checkpoints. Phase 2 resumes from its checkpoint when the source Parquet file, sample sizes, seed, and author filter are identical.
It appends progress to the same log.

Use the enriched Parquet file as input to [preprocessing](../preprocessing/user-guide.md).

## Run the Tests

From `sys-src/backend/data-collection/` with Python 3.12:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s test -v
```

The tests use local fixtures and mocked HTTP responses.
