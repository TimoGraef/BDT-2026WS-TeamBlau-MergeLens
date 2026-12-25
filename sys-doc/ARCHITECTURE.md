# MergeLens Architecture

**Status:** Living architecture

**Scope:** Solution space

**Last reviewed:** 2026-12-18

**Repository baseline:** audited `main` commit `df43b65`

This document describes how MergeLens realizes the requirements in [REQUIREMENTS.md](REQUIREMENTS.md). It records implementation structure, technologies, interfaces, deployment boundaries and current integration status. It does not introduce new business requirements.

## 1. Architecture principles

1. Keep offline acquisition, preprocessing and training separate from online maintainer-triggered prediction.
2. Preserve a stable model-independent prediction boundary between frontend and inference service.
3. Keep the text-only baseline reproducible before evaluating contributor metadata as an extension.
4. Treat model artifacts, datasets, configurations and metrics as versioned evidence.
5. Use locally reproducible containerized components with explicit configuration as the current realization of `NFR-LOC-01` and `NFR-REP-01`; containerization is an architecture decision, not a system requirement.
6. Realize `NFR-INT-01` by rejecting invalid interface data instead of silently coercing it.
7. Distinguish a component that works alone from a path that is connected end to end.
8. Keep diagrams synchronized with structural changes in the same pull request.

## 2. Status legend

| Status | Meaning |
|---|---|
| `IMPLEMENTED-STANDALONE` | Implemented and tested on current `main`, but not connected through the complete product path. |
| `INTEGRATED` | Connected to its immediate upstream and downstream components on current `main` and usable through that path. This does not imply scientific validity. |
| `PLACEHOLDER/MOCK` | Executable substitute used for UI, contract or integration development; not trained-model evidence. |
| `PLANNED/GAP` | Required target behavior, missing bridge, unresolved decision or unimplemented component. |
| `EXTERNAL` | Actor or system outside MergeLens. |

Diagram colors:

- Blue: `IMPLEMENTED-STANDALONE`
- Green: `INTEGRATED`
- Amber: `PLACEHOLDER/MOCK`
- Purple: `PLANNED/GAP`
- Grey: `EXTERNAL`

A status applies to the named boundary. The HTTP service supports trained ModernBERT checkpoints and a random placeholder mode. The full browser-to-trained-model path still requires end-to-end verification with the production artifacts.

## 3. C4 Level 1 — System context

```mermaid
flowchart LR
    maintainer["Maintainer<br/>Loads a pull request and requests triage"]
    github["GitHub<br/>Pull Request API and Users API"]
    archive["GH Archive<br/>Historical GitHub event stream"]
    mergelens["MergeLens<br/>Historical pull-request outcome analysis and interactive evaluation"]
    reviewer["Project team / reviewer<br/>Reviews evidence, limitations and architecture"]

    maintainer -->|PR reference and evaluation request| mergelens
    mergelens -->|PR and public profile requests| github
    github -->|PR text and nullable public metadata| mergelens
    archive -->|Historical PullRequestEvent data| mergelens
    mergelens -->|Demo or live-path result with provenance| maintainer
    reviewer -->|Model and architecture review| mergelens

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef integrated fill:#123b2b,stroke:#4ade80,color:#ffffff
    class maintainer,github,archive,reviewer external
    class mergelens integrated
```

The system boundary covers historical data processing, model training/evaluation, interactive pull-request loading and checkpoint-backed HTTP inference. GitHub and GH Archive remain external data providers.

## 4. C4 Level 2 — Containers and end-to-end data flow

```mermaid
flowchart LR
    user["Maintainer<br/>Web browser"]
    github["GitHub REST API<br/>PR + Users endpoints"]
    gharchive["GH Archive<br/>Hourly JSON.GZ events"]

    subgraph online["Online product path"]
        frontend["React frontend [INTEGRATED]<br/>TypeScript · Vite<br/>PR loading, presentation and inference client"]
        demo["Local demo evaluator [PLACEHOLDER/MOCK]<br/>deterministic text heuristic<br/>default frontend mode"]
        inference["Inference API [INTEGRATED contract]<br/>FastAPI · Pydantic<br/>GET /health · POST /predict"]
        random["HTTP predictor [PLACEHOLDER/MOCK]<br/>dummy-random-v1"]
        bridge["Trained inference bridge [INTEGRATED]<br/>text normalization · language detection · tokenization · checkpoint inference"]
    end

    subgraph offline["Offline learning path"]
        collection["Data collection + enrichment [IMPLEMENTED-STANDALONE]<br/>Python · Polars"]
        persistence["File persistence [INTEGRATED offline]<br/>Parquet · CSV · JSON checkpoints/reports"]
        database["PostgreSQL persistence [INTEGRATED offline]<br/>raw and preprocessed pull-request records"]
        preprocessing["Preprocessing [IMPLEMENTED-STANDALONE]<br/>cleaning · language · duplicates · balanced split"]
        tokenBridge["Text-to-tokenized dataset adapter [IMPLEMENTED-STANDALONE]<br/>ModernBERT tokenizer contract"]
        training["ModernBERT classifier [IMPLEMENTED-STANDALONE]<br/>Phase 1 text · Phase 2 metadata fusion"]
        artifact["Classifier checkpoints [IMPLEMENTED-STANDALONE]<br/>weights · tokenizer · run.json · metrics"]
    end

    user -->|PR URL or repository selection| frontend
    frontend -->|GET pull request and public profile| github
    github -->|title, body, state and nullable metadata| frontend
    frontend -->|default local evaluation| demo
    demo -->|class, P merged, mode and latency| frontend
    frontend -.->|live mode: POST /predict<br/>title + description| inference
    inference -->|explicit dummy mode| random
    random -->|random class and score| inference
    inference --> frontend
    inference -->|default checkpoint path| bridge
    bridge -->|class and score, optional warning| inference

    gharchive -->|historical event stream| collection
    github -.->|authenticated API enrichment| collection
    collection -->|CSV / Parquet / JSON| persistence
    persistence -->|validated import| database
    database -->|raw records| preprocessing
    persistence -->|enriched Parquet| preprocessing
    preprocessing -->|clean text, metadata and partitions| persistence
    preprocessing -->|transactional prepared records| database
    persistence -.-> tokenBridge
    tokenBridge -.->|input_ids + attention_mask| training
    training --> artifact
    artifact -->|read-only model volume| bridge

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef standalone fill:#17365d,stroke:#60a5fa,color:#ffffff
    classDef integrated fill:#123b2b,stroke:#4ade80,color:#ffffff
    classDef placeholder fill:#4a3512,stroke:#fbbf24,color:#ffffff
    classDef gap fill:#30204f,stroke:#a78bfa,color:#ffffff

    class user,github,gharchive external
    class frontend,persistence,database,inference,bridge integrated
    class collection,preprocessing,tokenBridge,training,artifact standalone
    class demo,random placeholder
```

Preprocessing emits cleaned text and partitions. The tokenization CLI adds classifier token columns to the prepared Parquet snapshot. HTTP inference can load configured checkpoints from local artifact storage. PostgreSQL is integrated as an optional offline persistence path with schema validation, transactional imports and verification.

### 4.1 Current contract boundary

The frontend retrieves nullable public contributor metadata and can include it in an evaluation request. The text-only baseline request is:

```json
{
  "title": "fix(parser): handle empty pull request body",
  "description": "Adds a null-safe fallback."
}
```

For the separate `FR-ML-05` experiment, the FastAPI request model accepts seven optional contributor fields. Live inference uses Phase 2 when its checkpoint and all seven fields are available, and Phase 1 otherwise. The supported runtime modes are:

- default `VITE_INFERENCE_MODE=mock`: deterministic `local-demo-heuristic-v0 (placeholder)` in the browser;
- live mode with Docker Compose: trained HTTP inference from `/models` by default;
- live mode with an explicitly empty `MERGELENS_MODEL_DIR`: `dummy-random-v1`.

When a model directory is configured, missing or invalid checkpoints cause startup to fail.

Normal prediction never trains a model.

### 4.2 Offline integration boundary

Data collection and enrichment persist local CSV, Parquet and JSON outputs. Preprocessing reads an enriched Parquet snapshot and writes a 12-column model-independent Parquet dataset plus JSON statistics. The `run_tokenization.py` adapter appends `input_ids` and `attention_mask` representing `[CLS] title [SEP] description [SEP]` for classifier training.

Preprocessing preserves metadata nulls. The offline Phase 2 experiment skips
rows with a null in any of its seven author fields before fitting its scaler or
building batches. The comparison uses the same eligible test rows for both
models. The reports record exclusion counts per split. Phase 2 prediction
requires all seven author fields for each input PR.

## 5. C4 Level 3 — Frontend and online-inference components

```mermaid
flowchart LR
    actor["Maintainer"]
    github["GitHub REST API"]

    subgraph browser["React frontend container [INTEGRATED]"]
        loader["PrLoaderForm<br/>PR URL and repository browser"]
        githubClient["githubApi.ts<br/>PR fetch, Users enrichment, error mapping"]
        app["App.tsx<br/>state, request IDs, batch flow, history"]
        preview["PrPreviewCard<br/>retrieved PR and public metadata"]
        inferenceClient["inferenceApi.ts<br/>mode selection, HTTP client, response normalization"]
        localMock["simulateLocalInference [PLACEHOLDER/MOCK]<br/>deterministic title/description heuristic"]
        prediction["PredictionPanel<br/>class, P merged, version, latency, disclaimer"]
        analytics["SessionAnalyticsBar + EvaluationHistory"]
        visual["MergeLens3DCanvas<br/>presentational only"]
    end

    subgraph api["FastAPI inference container [INTEGRATED contract]"]
        health["GET /health"]
        contract["PredictionRequest<br/>strict Pydantic validation"]
        endpoint["POST /predict"]
        randomPredictor["random() [PLACEHOLDER/MOCK]"]
        response["PredictionResponse"]
    end

    trained["Checkpoint Predictor [IMPLEMENTED-STANDALONE]<br/>pr-classifier/pr_classifier.py"]
    serving["ModelServer [INTEGRATED]<br/>shared text preparation · language detection · checkpoint inference"]

    actor --> loader
    loader --> githubClient
    githubClient -->|HTTP GET| github
    github -->|PR + nullable public profile fields| githubClient
    githubClient --> app
    app --> preview
    app -->|title + description| inferenceClient
    inferenceClient -->|default mock mode| localMock
    localMock --> inferenceClient
    inferenceClient -.->|live health probe| health
    inferenceClient -.->|live HTTP POST| contract
    contract --> endpoint
    endpoint -->|explicit dummy mode| randomPredictor
    randomPredictor --> response
    response --> inferenceClient
    inferenceClient --> app
    app --> prediction
    app --> analytics
    app --> visual
    prediction --> actor

    endpoint -->|configured checkpoint| serving
    trained --> serving
    serving --> response
    app -.->|invalidate active request ID when PR changes| app

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef standalone fill:#17365d,stroke:#60a5fa,color:#ffffff
    classDef integrated fill:#123b2b,stroke:#4ade80,color:#ffffff
    classDef placeholder fill:#4a3512,stroke:#fbbf24,color:#ffffff
    classDef gap fill:#30204f,stroke:#a78bfa,color:#ffffff

    class actor,github external
    class loader,githubClient,app,preview,inferenceClient,prediction,analytics,visual,health,contract,endpoint,response integrated
    class trained standalone
    class localMock,randomPredictor placeholder
    class serving integrated
```

### 5.1 Asynchronous correctness

`App.tsx` assigns request identifiers to evaluations. Loading another pull request invalidates the active identifier. A delayed result for pull request A may be retained in A's session history, but it cannot overwrite the visible panel after pull request B becomes active. This realizes `FR-UI-04` and `NFR-COR-01`.

## 6. Deployment view

```mermaid
flowchart TB
    subgraph host["Maintainer workstation / Docker host"]
        browser["Web browser"]

        subgraph compose["Docker Compose"]
            frontendContainer["frontend [INTEGRATED]<br/>React production bundle<br/>host port 3000"]
            inferenceContainer["inference [INTEGRATED contract]<br/>FastAPI / Uvicorn<br/>host loopback port 8000"]
            classifierContainer["pr-classifier [IMPLEMENTED-STANDALONE]<br/>training profile only"]
            postgresContainer["postgres [INTEGRATED offline]<br/>PostgreSQL 17<br/>schema + persistent volume"]
        end

        collectionProcess["data-collection local process [IMPLEMENTED-STANDALONE]"]
        preprocessingProcess["preprocessing local process [IMPLEMENTED-STANDALONE]"]
        files["Local files [INTEGRATED offline]<br/>CSV · Parquet · JSON · checkpoints"]
    end

    github["GitHub API<br/>api.github.com"]
    archive["GH Archive<br/>data.gharchive.org"]
    actions["GitHub Actions [INTEGRATED frontend only]<br/>Node.js 24 CI"]
    repository["GitHub repository"]

    browser -->|HTTP| frontendContainer
    browser -->|browser-side HTTPS| github
    browser -.->|live mode HTTP POST| inferenceContainer
    classifierContainer -->|read/write mounted input/output| files
    collectionProcess -->|read archive and API; write outputs| files
    preprocessingProcess -->|read/write local snapshots| files
    files -.->|validated batch import| postgresContainer
    postgresContainer -->|raw records| preprocessingProcess
    preprocessingProcess -->|transactional prepared records| postgresContainer
    archive --> collectionProcess
    collectionProcess --> github

    repository -->|frontend-scoped push / pull request| actions
    actions -->|npm ci · typecheck · tests · build| repository

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef standalone fill:#17365d,stroke:#60a5fa,color:#ffffff
    classDef integrated fill:#123b2b,stroke:#4ade80,color:#ffffff

    class browser,github,archive,repository external
    class classifierContainer,collectionProcess,preprocessingProcess standalone
    class frontendContainer,inferenceContainer,postgresContainer,files,actions integrated
```

`sys-src/docker-compose.yml` defines `frontend`, `inference`, PostgreSQL and a profile-gated `pr-classifier`. Data collection and preprocessing remain local CLI modules; preprocessing can use either file input or the PostgreSQL path. The browser calls the host-published inference port; a container-internal hostname is not directly resolvable by browser JavaScript. Runtime URLs and credentials remain configuration, not image constants.

## 7. Repository mapping

| Architectural element | Current repository location | Status |
|---|---|---|
| React frontend | `sys-src/frontend/` | `INTEGRATED` |
| GitHub API adapter | `sys-src/frontend/src/services/githubApi.ts` | `INTEGRATED` |
| Default local demo evaluator and live API client | `sys-src/frontend/src/services/inferenceApi.ts` | `PLACEHOLDER/MOCK` + `INTEGRATED` contract |
| Optional Phase 2 input and exact request preview | frontend settings, preview card and inference client | `INTEGRATED`; text-only baseline remains default |
| Frontend CI | `.github/workflows/frontend-ci.yml` | `INTEGRATED` for frontend only |
| FastAPI inference service | `sys-src/backend/inference/` | `INTEGRATED` HTTP contract and configurable trained predictor; placeholder mode available |
| Data collection and enrichment | `sys-src/backend/data-collection/` | `IMPLEMENTED-STANDALONE` |
| Preprocessing | `sys-src/backend/preprocessing/` | `IMPLEMENTED-STANDALONE` |
| ModernBERT classifier, training, evaluation and checkpoint predictor | `sys-src/backend/pr-classifier/` | `IMPLEMENTED-STANDALONE` |
| Compose definitions | `sys-src/docker-compose.yml` | `INTEGRATED` for frontend/inference/PostgreSQL; standalone training profile |
| File persistence | module output directories and configured paths | `INTEGRATED` offline files |
| PostgreSQL persistence, import and verification | `sys-src/database/` | `INTEGRATED` offline persistence with automated tests |
| Preprocessing text-to-token bridge | `sys-src/backend/preprocessing/tokenization.py`, `run_tokenization.py` | `IMPLEMENTED-STANDALONE`; pair tokenization reused by inference |
| Trained classifier HTTP adapter | `sys-src/backend/inference/model_serving.py` | `INTEGRATED`; production artifact E2E verification pending |
| Backend CI workflow | `.github/workflows/backend-ci.yml` | `INTEGRATED`; isolated core, classifier and Compose-contract jobs |

## 8. Interface contracts

### 8.1 GitHub integration

The frontend uses GitHub's pull-request and public-user endpoints. GitHub authentication is optional configuration. To realize `NFR-PRV-01`, the current frontend keeps tokens in memory and excludes them from committed artifacts. Profile-enrichment failure is isolated from pull-request retrieval, and unknown profile values remain nullable.

The offline enrichment CLI uses `GITHUB_TOKEN`, local resumable JSON checkpoints and API caches. Resolver-based exclusions are implemented as configurable collection/enrichment behavior, but the product policy for including or excluding author-resolved and unknown-resolver records remains an open requirement decision.

### 8.2 Prediction request

Current Pydantic request fields:

| Field | Type | Current use |
|---|---|---|
| `title` | non-empty stripped string | sent by frontend; read by browser mock; ignored by random HTTP predictor |
| `description` | string | sent by frontend; read by browser mock; ignored by random HTTP predictor |
| `user_followers` | nullable bounded count | accepted by API; not sent by current frontend prediction client |
| `user_following` | nullable bounded count | accepted by API; not sent by current frontend prediction client |
| `user_public_repos` | nullable bounded count | accepted by API; not sent by current frontend prediction client |
| `user_public_gists` | nullable bounded count | accepted by API; not sent by current frontend prediction client |
| `user_has_bio` | nullable boolean | accepted by API; not sent by current frontend prediction client |
| `user_has_public_email` | nullable boolean | accepted by API; not sent by current frontend prediction client |
| `account_age_days` | nullable bounded integer | accepted by API; not sent by current frontend prediction client |

In the current HTTP realization of `NFR-INT-01`, extra fields are forbidden and strict type validation is enabled. `description` is required by this interface contract but may be empty.

### 8.3 Prediction response

Canonical response:

```json
{
  "predicted_class": "merged",
  "merge_probability": 0.81,
  "model_version": "model-version",
  "latency_ms": 42.5,
  "warning": null
}
```

`merge_probability` represents `P(merged)`. The UI records execution mode. In live mode it prefers service-reported latency and falls back to browser-measured round-trip latency only if the response omits `latency_ms`; the current FastAPI response always supplies it.

The `warning` field contains an optional object with a machine-readable `code`
and a human-readable `message`. The trained inference service returns
`code: non_english` only for confidently non-English requests (`FR-UI-10`).
The HTTP response remains successful and includes the normal prediction. The
frontend warning presentation is pending.

`model_serving.py` reuses `clean_text()`, `detect_pr_language()` and
`tokenize_pair()` from `backend/preprocessing/` and uses the saved checkpoint tokenizer.
The language classification is used for the warning and never filters the request.
The inference Dockerfile copies these shared modules and installs the language
detector dependencies. Checkpoints enter at runtime through the read-only model volume.

### 8.4 Classifier prepared-data and artifact contract

The classifier reads one Parquet snapshot containing all three partitions. The
classifier adapter expects `pr_id`, `dataset_split`, `input_ids`,
`attention_mask` and `merged`. Phase 2 additionally expects all seven author
columns. The ModernBERT representation encodes
`[CLS] title [SEP] description [SEP]`, fits the configured context and uses right
padding.

Completed checkpoints contain `text/`, `tokenizer/` and `run.json`; Phase 2 also contains `fusion.safetensors` and fitted metadata scaling in `run.json`. The implementation verifies phase, representation, dataset hash and Phase 1 model provenance. These checkpoint mechanics are exercised by backend tests; no production-trained checkpoint is committed as the HTTP runtime model.

## 9. Data and model boundaries

1. Acquisition associates historical events, writes local snapshots and records collection metrics.
2. Optional API enrichment refreshes labels/profile fields and records resumable local checkpoints.
3. Preprocessing transforms model-independent records, preserves nullable metadata, identifies duplicates and creates group-aware balanced partitions.
4. The tokenization adapter transforms cleaned title and description into the classifier's prepared-data contract (`FR-PREP-06`). Inference reuses the same pair tokenization function with the checkpoint tokenizer.
5. Training consumes tokenized prepared partitions and writes self-contained Phase 1 or Phase 2 checkpoints.
6. The inference adapter loads a configured checkpoint and applies shared text normalization, language detection and checkpoint tokenization to raw HTTP requests (`FR-UI-09`, `FR-UI-10`).
7. Both phases select the checkpoint with the highest validation accuracy.
   Lower validation loss and then the earlier epoch break ties. The held-out
   test partition is reserved for the final evaluation under `FR-ML-02`.
8. Outcome-derived information and retrospective leakage are excluded from predictive input, as required by `BR-06`.

The optional `tune-phase2` command caches frozen text representations and scaled
metadata for training and validation in memory. Optuna TPE receives each trial's
best validation accuracy after three epochs before the next proposal. Synchronous
halving retains the top half rounded down, then advances each survivor by one
epoch until one remains. Each active candidate has a temporary best head and a
latest state for continuation, including AdamW and random generator states.
The winner uses the existing Phase-2 artifact contract with a separate
`summary.json` for search provenance. Inference reads the standard checkpoint.

Current persistence combines local Parquet/CSV/JSON and model checkpoint files with an optional PostgreSQL path for raw and preprocessed records. Database imports validate the expected schema, run transactionally and roll back on failure; verification compares database content with source exports. Exact balancing policy, resolver exclusions and metadata-null handling remain configurable implementation behavior rather than binding product/research policy unless explicitly adopted in requirements.

## 10. Verification architecture

| Boundary | Verification on audited main |
|---|---|
| Pure frontend formatting and normalization | Vitest unit tests |
| Frontend interaction and asynchronous state | React component/integration tests |
| GitHub request mapping and fallbacks | Frontend service tests with controlled responses |
| Browser mock and live response normalization | `inferenceApi` tests |
| Prediction HTTP contract | FastAPI live-service contract tests including validation and CORS |
| Data collection/enrichment | Python backend suites in the module |
| Preprocessing transformations and partition invariants | Python backend suites in the module |
| PostgreSQL import, repository access and source verification | `sys-src/database/tests/`; PostgreSQL-dependent verification requires a running test database |
| Classifier training, checkpoints, evaluation and offline prediction | `pr-classifier/test/test_pr_classifier.py` |
| Frontend installation and build | Node.js 24 GitHub Actions workflow |
| Backend automated workflow | GitHub Actions runs core suites against PostgreSQL, classifier tests in an isolated environment, and the containerized frontend-to-inference contract |
| Trained HTTP inference | `inference/test/test_model_serving.py` uses small trained fixtures; `inference/test/test_trained_inference.py` passed with both production checkpoints and the matching held-out PR dataset |
| Trained browser-to-service inference | Separate browser E2E verification pending |

## 11. Requirements traceability

| Requirement | Architecture realization | Implementation / evidence | Status |
|---|---|---|---|
| `FR-DATA-01`–`FR-DATA-05` | Historical collection, enrichment and local persistence | `backend/data-collection/` and its tests | `IMPLEMENTED-STANDALONE` |
| `FR-PREP-01`–`FR-PREP-05` | Cleaning, language filtering, metadata preparation, duplicates and split output | `backend/preprocessing/` and its tests | `IMPLEMENTED-STANDALONE` |
| `FR-DATA-05`, `FR-PREP-05`, `NFR-REP-02` | File persistence plus PostgreSQL import/repository/verification path | `backend/data-collection/`, `backend/preprocessing/`, `database/` and tests | `INTEGRATED` offline persistence; one complete acquisition-to-model run remains to be demonstrated |
| `FR-PREP-06` | Shared per-PR tokenization and offline dataset export | `backend/preprocessing/tokenization.py`, `backend/inference/model_serving.py` and `inference/test/test_trained_inference.py` | Verified through the deployed HTTP API on held-out PRs |
| `FR-ML-01`–`FR-ML-04` | ModernBERT Phase 1, evaluation, checkpoint and offline Predictor | `backend/pr-classifier/` and its tests | `IMPLEMENTED-STANDALONE` |
| `FR-ML-06` | Sequential Phase-2 search and synchronous halving | `backend/pr-classifier/hpo.py`, `test/test_hpo.py` | `IMPLEMENTED-STANDALONE` |
| `FR-ML-05` | Phase 2 fusion implementation and comparison command | classifier code/tests | `IMPLEMENTED-STANDALONE`; scientific suitability/evidence open |
| `FR-UI-01`, `FR-UI-02` | GitHub adapter and frontend state | `githubApi.ts`, frontend tests | `INTEGRATED` |
| `FR-UI-03`, `FR-UI-05`–`FR-UI-08` | Evaluation client, panels, mode/provenance, exact payload inspection, optional Phase 2 metadata and errors | frontend services/components/tests | `INTEGRATED` with placeholder predictors |
| `FR-UI-04`, `NFR-COR-01` | Request-ID invalidation | `App.tsx`, delayed-response regression test | `INTEGRATED` |
| `NFR-REP-01`, `AC-05` | Frontend and backend/container CI | `.github/workflows/frontend-ci.yml`, `.github/workflows/backend-ci.yml` | `INTEGRATED`; complete experiment provenance remains open |
| `NFR-INT-01`, `AC-04` | Strict Pydantic contract | inference HTTP contract tests | `INTEGRATED` contract |
| `FR-UI-10` | Shared per-PR language detection and optional prediction warning | `backend/inference/model_serving.py`, `backend/inference/main.py`, model-serving tests | Backend implemented; frontend presentation pending |
| `NFR-INT-02` | Offline/online separation | separate modules and Compose services | `INTEGRATED` separation |

## 12. Architecture decision log

| Decision | Status | Rationale |
|---|---|---|
| Title and description as binding MVP baseline inputs | Accepted | Preserves the research question and limits leakage and bias surface. |
| Separate online inference from training | Accepted | Keeps interactive requests lightweight and reproducible. |
| Explicit strict HTTP contract | Accepted | Prevents silent schema drift between frontend and model service. |
| Nullable contributor metadata in the broader contract | Provisional | Supports separate Phase 2 evaluation without claiming it belongs in the baseline. |
| File persistence retained | Accepted | Collection, preprocessing and training keep portable Parquet/CSV/JSON/checkpoint artifacts for reproducibility. |
| PostgreSQL as additional offline persistence | Accepted | Provides schema-validated shared storage, transactional imports and verification without making the database an MVP business requirement. |
| Preprocessing-to-token bridge | Open gap | Required by the current ModernBERT realization to satisfy `FR-PREP-06`. |
| Trained checkpoint-to-HTTP bridge | Open gap | Required by the current classifier realization to satisfy `FR-UI-09`. |
| Class balancing policy | Open | Code currently enforces equal classes and 80/10/10 partitions, but binding scientific policy is not settled. |
| Resolver exclusion policy | Open | Enrichment supports author-resolver filtering; the product/research inclusion rule is not settled. |
| Metadata-null policy for Phase 2 | Current offline implementation | Use complete author records and record exclusions. Comparative evidence and selection bias remain to be assessed. |

## 13. Documentation maintenance rule

Update this file in the same pull request when a change adds, removes or rewires:

- an external system or actor relationship,
- a deployable container,
- a component or module boundary,
- an endpoint or shared interface,
- a persistence responsibility,
- a model-artifact dependency,
- a dependency direction.

A behavior-only change inside an existing boundary does not require diagram churn. If the change also modifies what the system must achieve, update [REQUIREMENTS.md](REQUIREMENTS.md) in the same pull request and preserve strict problem/solution separation. Keep operational commands and module-specific procedures in the corresponding user guides rather than this product architecture document.
