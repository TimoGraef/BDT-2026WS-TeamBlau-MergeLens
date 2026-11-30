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

The sample sizes refer to the archived `terminal_action`. The GitHub API supplies the `merged` value used for labeling. `true` maps to `1`, `false` maps to `0`, and `null` indicates an unknown outcome. PR text and profile fields reflect the current API response and may have changed since the PR was opened.

## Outputs and Resuming a Run

Both phases write CSV, Parquet, and a JSON summary to `sys-src/backend/data-collection/output/`. Phase 2 writes separate files with `_enriched_` in their names. It publishes its JSON summary on completion with the final group counts, replacement counts, and API request totals.

Phase 2 also writes a run-specific `*_enriched_*.log` file with UTC timestamps in the output directory. The console prints its path at startup. To follow the most recently updated enrichment log from a second PowerShell window, run these commands from the repository root.

```powershell
$log = Get-ChildItem .\sys-src\backend\data-collection\output\*_enriched_*.log |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
Get-Content -LiteralPath $log.FullName -Tail 20 -Wait
```

To resume an interrupted run, rerun the same command. Phase 1 reuses completed daily checkpoints. Phase 2 resumes from its checkpoint when the source Parquet file, sample sizes, and seed are identical.
It appends progress to the same log.
