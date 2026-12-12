# Pull Request Analysis with GitHub Archive and Language Models

## Project Overview

This project explores the analysis of GitHub pull requests (PRs) using historical GH Archive data and language models. The planned workflow collects public GitHub events related to pull requests, extracts relevant information, prepares and stores a structured dataset, and uses it to fine-tune and evaluate a pretrained language model.

A web-based interface is planned for repository maintainers. PR information, including the title and description, is intended to be retrieved through the GitHub API or webhooks rather than entered manually. The maintainer can view the PR information in the frontend and request a model-generated prediction.

The diagram and workflow below describe the **proposed technical architecture**. Individual components, model choices, data formats, and deployment details may change during implementation.

## Project Objectives

- Collect and filter relevant **pull-request-related GitHub events** from GH Archive.
- Associate PR text (title and description) with an observed outcome, where available.
- Store filtered records and preprocessed data in a database for downstream processing.
- Prepare consistent, English-language text inputs for modeling.
- Fine-tune a pretrained large language model (LLM) on the preprocessed data.
- Evaluate the resulting model on separate validation and test data.
- Provide a frontend in which maintainers can view PR information retrieved via the GitHub API or webhooks and request predictions.
- Containerize the project's modules using Docker to support integration and a clean project structure.

## Technical Workflow

```mermaid
flowchart TD
    A[GH Archive] --> B[Retrieve raw GitHub events]
    B --> C[Filter PR-related events and extract fields]
    C --> D[(Database)]
    D --> E[Data preprocessing: clean text, standardize fields, select English records, split dataset]
    E -->|Store preprocessed datasets| D
    D -->|Prepared training data| G[LLM fine-tuning]
    G --> H[Fine-tuned model]
    H --> I[Inference API]
    P[GitHub API or webhooks] -->|PR title and description| J[Web frontend]
    J -->|Request PR evaluation| I
    I -->|Prediction / planned probability score| J
    D -. Validation and test data .-> K[Testing and evaluation]
    H -. Evaluate .-> K
```

### 1. Data Acquisition — GH Archive

The starting point is **GH Archive**, which provides historical records of public GitHub activity. Raw event data is retrieved for the selected observation period. This source is used to identify events related to pull requests and, potentially, their review activity.

### 2. Event Filtering and Field Extraction

The raw data is filtered to retain relevant PR-related events and remove unnecessary fields. The initial feature set shown in the project sketch includes:

- **PR title** — a concise summary of the proposed change.
- **PR description** — the text explaining the proposed change.
- **PR status/outcome** — whether the pull request was merged or closed without merging, when this can be established.

The label represents the historical merge outcome. Confirmed merges are positive examples, and confirmed closures without a merge are negative examples. The outcome is a proxy learning signal and does not establish technical quality or the reason for closure.

For a quick start covering both phases, see the [data collection user guide](sys-doc/data-collection/user-guide.md).

#### Run Phase 1 locally

From `sys-src/backend/data-collection/` in PowerShell:

```powershell
New-Item -ItemType Directory -Force output | Out-Null
docker build -t mergelens-data-collection .
docker run --rm --mount "type=bind,source=$((Get-Location).Path)/output,target=/app/output" mergelens-data-collection
```

`run.bat` provides the same workflow on Windows. With Python 3.12 and the module's requirements installed, run `python data_collection.py` directly. The default starts on January 1, 2026 at 00:00 UTC and ends at the start of the current UTC day, exclusive. This uses complete UTC days. Set explicit dates for a smaller run, for example `--start 2026-01-01T00:00:00Z --end 2026-01-01T02:00:00Z`. For `docker run`, place the options after the image name. Phase 1 uses public GH Archive downloads without a GitHub token.

The collector streams one archive at a time and retries transient download failures up to four times, waiting 2, 4, 8 and 16 seconds or longer when the server sends a `Retry-After` header. It saves compact daily checkpoints under `output/.archive-checkpoints-v1/` and matches one group of PR IDs at a time. After an interruption, rerun with the same output directory to reuse finished days and resume from the missing day.

It writes CSV and Parquet for PRs whose opening and terminal events both fall within the interval. The first opening supplies creator and text fields. Missing fields remain null, and bot filtering uses the opening actor's `[bot]` suffix. A later terminal event replaces an earlier one only if it provides stronger evidence, with confirmed merge preferred over confirmed non-merge and unknown status. The exported terminal timestamp and action describe the selected event.

The accompanying `*_summary.json` records the bounds, dataset filenames, outcome and bot counts, pending PRs, malformed records, download retries, and the frequency of each observed action. Retry counts reflect the downloads behind the successful checkpoints, including checkpoints reused from prior runs.

Parquet preserves the typed schema. To read the CSV with the same types in Polars, use `pl.read_csv(path, schema_overrides=SCHEMA)` with `SCHEMA` from `data_collection.py`. Phase 1 exports are development datasets for inspection and later enrichment.

#### Run Phase 2 locally

From `sys-src/backend/data-collection/`, set `GITHUB_TOKEN` in the local `.env` file and choose a Phase 1 Parquet filename in `output/`.

```powershell
.\run_enrichment.bat --source pull_requests_20260101T000000Z_20261128T000000Z.parquet
```

With the existing image built, the equivalent Docker command is:

```powershell
docker run --rm --env-file .env --mount "type=bind,source=$((Get-Location).Path)/output,target=/app/output" --entrypoint python mergelens-data-collection -u api_enrichment.py --source pull_requests_20260101T000000Z_20261128T000000Z.parquet
```

With Python 3.12, installed dependencies, and `GITHUB_TOKEN` already in the environment, use `python api_enrichment.py --source <filename>.parquet`. The default target is 1,000 enriched records per observed terminal action with seed 42. Set `--closed 1 --merged 1` for a smoke test or `--seed` to choose another sample. Permanently unavailable PRs, PRs whose API response identifies a different PR, and API-verified bots are replaced with unused PRs from the same action group. Missing fields in otherwise successful API responses remain nullable.

Rerun with the same source, sample sizes, and seed to reuse `output/.enrichment-checkpoints/`. A checkpoint binds the sample to the source file's content hash and stores selected replacements, completed lookup stages, and reduced user metadata. The collector requests one resource at a time, waits for GitHub's quota reset or retry delay, and backs off on transient failures. If retries are exhausted, rerunning resumes the same candidate. Final enriched CSV, Parquet, and summary JSON appear once both action targets are met. The summary reports attempted candidates, replacements, and exclusions. It is published last and serves as the completion marker.

Phase 2 saves progress in a run-specific log file alongside the exports and appends to it when resumed. See the [user guide](sys-doc/data-collection/user-guide.md) for the author filter, filename format, and command to follow the latest log.

GitHub returns current PR text, merge status, and creator metadata. Text may have changed since opening, and a PR may have reopened since the archived terminal event. Phase 2 preserves the historical lifecycle fields and reports current-state discrepancies. `resolved_by_author` and creator metadata are diagnostic data. The initial model uses only title and description.

### 3. Data Storage

The extracted and filtered records are stored in a **database**. The **preprocessed data is also written back to the database** so that large datasets can be managed and accessed by subsequent stages without relying solely on intermediate local files. The database technology and final schema are still to be selected.

### 4. Data Preprocessing

Records are prepared for use as model inputs. The planned preprocessing tasks include:

1. Clean and normalize textual data.
2. Remove irrelevant or unusable records.
3. Standardize the extracted information into a consistent format, accounting for differences between individual PR templates and descriptions.
4. Restrict the training text to **English-language** entries, as currently planned.
5. Split the dataset into **training, validation, and test sets**.
6. Store the resulting preprocessed datasets in the database for fine-tuning and evaluation.

**This stage prepares data; it does not train a model.**

### 5. LLM Fine-Tuning

This is the **model training stage**. An existing pretrained **large language model (LLM)** is adapted using the prepared training data; the model is **not trained from scratch**. Planned considerations include:

- Selecting a suitable pretrained base model.
- Deciding which model parameters or layers to adapt, including whether to modify an output layer.
- Establishing the required GPU resources.
- Saving the fine-tuned model for inference.

The [PR classifier module](sys-doc/backend/pr-classifier/user-guide.md) uses ModernBERT-base.
Phase 1 fine-tunes the text-only baseline. By default, the final two of
ModernBERT's 22 Transformer layers (layers 21 and 22) and the classification
head are trainable. The encoder layer count is configurable via
`--unfrozen-layers`. Phase 2 trains a separate fusion head
on the frozen Phase-1 text representations and seven author features. The two
checkpoints can be compared on the same held-out split. The guide covers the
prepared input contract, Docker commands, evaluation, and inference.

```mermaid
flowchart TD
    T["Tokenized PR title and description"] --> E["ModernBERT-base · 22 layers"]
    E --> R["Text representation · 768 features"]
    R -->|Phase 1| B["Text classifier · 768 → 2"]
    B --> O1["2 class logits"]
    R -->|Phase 2 · frozen Phase-1 text model| C["Concatenate · 775 features"]
    M["7 author features"] --> C
    C --> F["Fusion MLP · 775 → 128 → 32 → 2"]
    F --> O2["2 class logits"]
```

### 6. Frontend and Inference

The planned frontend allows a repository maintainer to evaluate PRs through the fine-tuned model:

1. PR information, including the **title and description**, is retrieved through the **GitHub API or webhooks**.
2. The maintainer can view this information in the frontend.
3. The maintainer triggers an evaluation of the PR.
4. The frontend requests inference through an API and displays the model's prediction.

A **probability score** is currently planned as part of the model output, although the exact presentation may change during development.

#### Run the inference dummy locally

From the repository root, run `docker compose -f sys-src/docker-compose.yml up --build inference`. The API is available at `http://localhost:8000`. Set `INFERENCE_PORT` to change the host port or `INFERENCE_CORS_ORIGINS` to supply a comma-separated list of browser origins. The defaults cover the frontend on localhost ports 3000 and 5173.

- `POST /predict` accepts a JSON object with `title` and `description`. The title must be nonblank, and the description may be empty. It returns a random `merge_probability` from 0 to 1, the corresponding `predicted_class` (`merged` or `closed_without_merge`), `model_version` (`dummy-random-v1`), and `latency_ms`.
- `GET /health` returns the service status and model version.

For additional contributor features, the request also accepts optional `user_followers`, `user_following`, `user_public_repos`, `user_public_gists`, `user_has_bio`, `user_has_public_email`, and `account_age_days`. Missing values may be omitted or set to `null`. Calculate account age in completed days from account creation to PR opening. The dummy validates these fields and returns a random score. The verified `merged` field belongs to the training dataset as the target label.

For browser integration, set the frontend to Live Inference and point it at the published API URL. Set the same URL at build time to make it the frontend default. The random score is for integration testing. With the API running, execute `python sys-src/backend/inference/test_http_contract.py` to verify the HTTP contract. Set `INFERENCE_TEST_URL` to use a different URL or to enable these integration tests during `unittest discover`.

**Optional extension, if time permits:** GitHub login could enable maintainers to see a list of open PRs in a repository, select a PR, review its title and description, and request a model evaluation directly from that view.

## Testing and Evaluation

**Training, validation, and test data are separated during preprocessing**. Model performance will be evaluated using data not used for fine-tuning; the final metrics and baselines will be defined during implementation.

Care is needed to avoid data leakage: events and updates associated with the same pull request should not be split across datasets in a way that reveals the target outcome.

## Docker Containerization

The individual **project modules are planned to be developed and delivered as Docker containers**. Containerization is intended to make the components easier to integrate, keep their responsibilities separated, and support a clean project structure.

This applies to the modules described in the workflow, including data acquisition and filtering, data preprocessing, LLM fine-tuning/inference, and the frontend, with database integration considered as part of the overall setup. The exact container boundaries, configuration, and orchestration approach have not yet been finalized.

## Branching & Contribution Guidelines

To maintain a clean repository structure and ensure smooth collaboration, the following Git conventions should be followed.

### Branch Naming

Branches should use descriptive names with predefined prefixes:

- `feature/<feature-name>` – For implementing new features.
- `bugfix/<fix-name>` – For fixing existing issues.

### Commit Messages

A consistent commit message format is recommended but not required:

- `feature(scope): <description>`
- `bugfix(scope): <description>`

Suggested scopes include `database`, `frontend`, and `backend`.

### Merging Workflow

- Changes should be implemented on dedicated feature or bugfix branches.
- Direct pushes to `main` should be avoided whenever possible.
- Completed changes should be merged into `main` through a **Pull Request (PR)**.
- PRs should be reviewed before merging whenever possible.

## Current Design Decisions to Finalize

- Observation period and coverage of GH Archive records.
- Whether review events will be included as additional signals.
- Whether additional user-related data will be included, such as account age, commit history, or stars.
- Database system and schema.
- Text preprocessing rules and procedures.
- Target compute environment for larger training runs.
- Evaluation metrics and training/validation/test split.
- API framework, frontend technology, and deployment.
- Docker container boundaries and integration approach.

## Project Status

The standalone collector implements GH Archive extraction and sampled GitHub API enrichment.
The classifier module supports standalone training, evaluation, and inference
from prepared token sequences. Integration with database and preprocessing work
from the other feature branches is a separate step.
