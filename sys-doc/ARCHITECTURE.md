# MergeLens Architecture

**Status:** Living architecture
**Scope:** Solution space
**Last reviewed:** 2026-12-11

This document describes how MergeLens realizes the requirements in [REQUIREMENTS.md](REQUIREMENTS.md). It records implementation structure, technologies, interfaces, deployment boundaries and current integration status. It does not introduce new business requirements.

## 1. Architecture principles

1. Keep offline acquisition, preprocessing and training separate from online maintainer-triggered prediction.
2. Preserve a stable model-independent prediction boundary between frontend and inference service.
3. Keep the text-only baseline reproducible before evaluating contributor metadata as an extension.
4. Treat model artifacts, datasets, configurations and metrics as versioned evidence.
5. Prefer locally reproducible containerized components with explicit configuration.
6. Reject invalid interface data instead of silently coercing it.
7. Keep diagrams synchronized with structural changes in the same pull request.

## 2. Status legend

| Status | Meaning |
|---|---|
| `MAIN` | Implemented and reachable from the current `main` branch. |
| `BRANCH` | Implemented on a feature branch but not integrated into `main`. |
| `PLANNED` | Target architecture or unresolved integration. |
| `EXTERNAL` | Actor or system outside MergeLens. |

Diagram colors:

- Green: `MAIN`
- Amber: `BRANCH`
- Purple: `PLANNED`
- Grey: `EXTERNAL`

## 3. C4 Level 1 — System context

```mermaid
flowchart LR
    maintainer["Maintainer<br/>Loads a pull request and requests triage"]
    github["GitHub<br/>Pull Request API and Users API"]
    archive["GH Archive<br/>Historical GitHub event stream"]
    mergelens["MergeLens<br/>Historical pull-request outcome analysis and interactive inference"]
    reviewer["Project team / reviewer<br/>Reviews evidence, limitations and architecture"]

    maintainer -->|PR reference and evaluation request| mergelens
    mergelens -->|PR and public profile requests| github
    github -->|PR text and nullable public metadata| mergelens
    archive -->|Historical PullRequestEvent data| mergelens
    mergelens -->|P merged, predicted class and provenance| maintainer
    reviewer -->|Model and architecture review| mergelens

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef main fill:#123b2b,stroke:#4ade80,color:#ffffff
    class maintainer,github,archive,reviewer external
    class mergelens main
```

The system boundary covers historical data processing, model training/evaluation, interactive pull-request loading and online prediction. GitHub and GH Archive remain external data providers.

## 4. C4 Level 2 — Containers and end-to-end data flow

```mermaid
flowchart LR
    user["Maintainer<br/>Web browser"]
    github["GitHub REST API<br/>PR + Users endpoints"]
    gharchive["GH Archive<br/>Hourly JSON.GZ events"]

    subgraph online["Online inference path"]
        frontend["React frontend [MAIN]<br/>TypeScript · Vite<br/>PR loading, state, errors, presentation"]
        inference["Inference API [MAIN]<br/>FastAPI · Pydantic<br/>GET /health · POST /predict"]
        runtimeModel["Runtime predictor [PLANNED]<br/>Current: dummy-random-v1<br/>Target: versioned trained classifier"]
    end

    subgraph offline["Offline learning path"]
        collection["Data collection [MAIN]<br/>Python · Polars<br/>download, filter, enrich, deduplicate"]
        persistence["Persistent data [BRANCH]<br/>Parquet / PostgreSQL"]
        preprocessing["Preprocessing [BRANCH]<br/>normalization · text cleaning<br/>group-aware train/val/test split"]
        training["Classifier [BRANCH]<br/>ModernBERT + optional metadata fusion"]
        artifact["Versioned model artifact [PLANNED]<br/>weights · tokenizer · input contract · metrics"]
    end

    user -->|PR URL or repository selection| frontend
    frontend -->|GET pull request and public profile| github
    github -->|title, body, state and nullable metadata| frontend
    frontend -->|POST /predict<br/>MVP: title + description| inference
    inference -->|Validated features| runtimeModel
    runtimeModel -->|class, P merged, version and latency| inference
    inference -->|PredictionResponse| frontend
    frontend -->|Triage indication and provenance| user

    gharchive -->|Historical PullRequestEvent stream| collection
    github -.->|Optional API enrichment| collection
    collection -->|Labeled, deduplicated records| persistence
    persistence -->|Model-independent rows| preprocessing
    preprocessing -->|Leakage-safe partitions| training
    training -->|Export| artifact
    artifact -.->|Target runtime integration| runtimeModel

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef main fill:#123b2b,stroke:#4ade80,color:#ffffff
    classDef branch fill:#4a3512,stroke:#fbbf24,color:#ffffff
    classDef planned fill:#30204f,stroke:#a78bfa,color:#ffffff

    class user,github,gharchive external
    class frontend,inference,collection main
    class persistence,preprocessing,training branch
    class artifact,runtimeModel planned
```

### 4.1 Current contract boundary

The frontend retrieves nullable public contributor metadata, but the current MVP prediction call deliberately sends only:

```json
{
  "title": "fix(parser): handle empty pull request body",
  "description": "Adds a null-safe fallback."
}
```

The inference API currently also accepts optional contributor fields so the boundary can evolve without breaking clients. The integrated dummy predictor does not provide scientific model evidence and must remain visibly identified as `dummy-random-v1`.

Normal prediction never trains a model.

## 5. C4 Level 3 — Frontend and online-inference components

```mermaid
flowchart LR
    actor["Maintainer"]
    github["GitHub REST API"]

    subgraph browser["React frontend container [MAIN]"]
        loader["PrLoaderForm<br/>PR URL and repository browser"]
        githubClient["githubApi.ts<br/>URL parsing, PR fetch, Users enrichment, error mapping"]
        app["App.tsx<br/>Application state, request IDs, batch flow, history"]
        preview["PrPreviewCard<br/>Retrieved PR and public metadata"]
        inferenceClient["inferenceApi.ts<br/>Typed request, health check, response normalization"]
        prediction["PredictionPanel<br/>Class, P merged, version, latency, disclaimer"]
        analytics["SessionAnalyticsBar + EvaluationHistory<br/>Session-level triage context"]
        visual["MergeLens3DCanvas<br/>Presentational only"]
    end

    subgraph api["FastAPI inference container [MAIN]"]
        health["GET /health"]
        contract["PredictionRequest<br/>strict Pydantic validation"]
        endpoint["POST /predict"]
        predictor["Predictor adapter<br/>dummy now / trained model target"]
        response["PredictionResponse"]
    end

    actor --> loader
    loader --> githubClient
    githubClient -->|HTTP GET| github
    github -->|PR + nullable public profile fields| githubClient
    githubClient --> app
    app --> preview
    app -->|title + description| inferenceClient
    inferenceClient -.->|health probe| health
    inferenceClient -->|HTTP POST| contract
    contract --> endpoint
    endpoint --> predictor
    predictor --> response
    response --> inferenceClient
    inferenceClient --> app
    app --> prediction
    app --> analytics
    app --> visual
    prediction --> actor

    app -.->|Invalidate active request ID when PR changes| app

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef main fill:#123b2b,stroke:#4ade80,color:#ffffff
    classDef planned fill:#30204f,stroke:#a78bfa,color:#ffffff

    class actor,github external
    class loader,githubClient,app,preview,inferenceClient,prediction,analytics,visual,health,contract,endpoint,response main
    class predictor planned
```

### 5.1 Asynchronous correctness

`App.tsx` assigns request identifiers to evaluations. Loading another pull request invalidates the active identifier. A delayed result for pull request A may be retained in A's session history, but it cannot overwrite the visible panel after pull request B becomes active. This realizes `FR-UI-04` and `NFR-COR-01`.

## 6. Deployment view

```mermaid
flowchart TB
    subgraph host["Maintainer workstation / Docker host"]
        browser["Web browser"]

        subgraph compose["Docker Compose network"]
            frontendContainer["frontend container [MAIN]<br/>React production bundle<br/>host port 3000"]
            inferenceContainer["inference container [MAIN]<br/>FastAPI / Uvicorn<br/>host port 8000"]
            databaseContainer["PostgreSQL container [BRANCH]<br/>persistent volume"]
            classifierContainer["classifier / training container [BRANCH]<br/>CPU or accelerator workload"]
        end

        artifacts["Datasets and artifacts [PLANNED]<br/>Parquet · model weights · tokenizer · run manifests"]
    end

    github["GitHub API<br/>api.github.com"]
    archive["GH Archive<br/>data.gharchive.org"]
    actions["GitHub Actions [MAIN]<br/>Node.js 24 frontend CI"]
    repository["GitHub repository"]

    browser -->|HTTP| frontendContainer
    frontendContainer -->|Browser-side HTTPS| github
    browser -->|HTTP POST /predict| inferenceContainer
    inferenceContainer -.->|Load target model| artifacts
    classifierContainer -->|Read/write| artifacts
    classifierContainer -->|Read prepared data| databaseContainer
    archive -->|Historical downloads| artifacts

    repository -->|Push / pull request| actions
    actions -->|npm ci · typecheck · tests · build| repository

    classDef external fill:#263447,stroke:#8da2b8,color:#ffffff
    classDef main fill:#123b2b,stroke:#4ade80,color:#ffffff
    classDef branch fill:#4a3512,stroke:#fbbf24,color:#ffffff
    classDef planned fill:#30204f,stroke:#a78bfa,color:#ffffff

    class browser,github,archive,repository external
    class frontendContainer,inferenceContainer,actions main
    class databaseContainer,classifierContainer branch
    class artifacts planned
```

The browser calls the host-published inference port. A container-internal hostname is not directly resolvable by browser JavaScript. Runtime URLs and credentials remain configuration, not image constants.

## 7. Repository mapping

| Architectural element | Current repository location | Status |
|---|---|---|
| React frontend | `sys-src/frontend/` | `MAIN` |
| GitHub API adapter | `sys-src/frontend/src/services/githubApi.ts` | `MAIN` |
| Inference API client | `sys-src/frontend/src/services/inferenceApi.ts` | `MAIN` |
| Frontend CI | `.github/workflows/frontend-ci.yml` | `MAIN` |
| Inference API | `sys-src/backend/inference/` | `MAIN` |
| Data collection | `sys-src/backend/data-collection/` | `MAIN` |
| Database | `sys-src/database/` | `BRANCH` |
| Preprocessing | `sys-src/backend/preprocessing/` | `BRANCH` |
| ModernBERT classifier | `sys-src/backend/pr-classifier/` | `BRANCH` |
| Integrated trained runtime model | inference service + model artifact contract | `PLANNED` |

## 8. Interface contracts

### 8.1 GitHub integration

The frontend uses GitHub's pull-request and public-user endpoints. GitHub authentication is optional configuration. Tokens remain in memory and must not be committed.

Profile-enrichment failure is isolated from pull-request retrieval. Unknown profile values remain nullable.

### 8.2 Prediction request

Current Pydantic request fields:

| Field | Type | Baseline use |
|---|---|---|
| `title` | non-empty string | predictive input |
| `description` | string | predictive input |
| `user_followers` | nullable bounded count | carried for extension; not sent by current frontend baseline |
| `user_following` | nullable bounded count | carried for extension; not sent by current frontend baseline |
| `user_public_repos` | nullable bounded count | carried for extension; not sent by current frontend baseline |
| `user_public_gists` | nullable bounded count | carried for extension; not sent by current frontend baseline |
| `user_has_bio` | nullable boolean | carried for extension; not sent by current frontend baseline |
| `user_has_public_email` | nullable boolean | carried for extension; not sent by current frontend baseline |
| `account_age_days` | nullable bounded integer | carried for extension; not sent by current frontend baseline |

Extra fields are forbidden and strict type validation is enabled.

### 8.3 Prediction response

Canonical response:

```json
{
  "predicted_class": "merged",
  "merge_probability": 0.81,
  "model_version": "model-version",
  "latency_ms": 42.5
}
```

`merge_probability` always represents `P(merged)`. The UI distinguishes live model/API latency from locally measured demo latency.

## 9. Data and model boundaries

1. Acquisition determines stable identity and terminal outcome.
2. Preprocessing transforms model-independent records and creates group-safe partitions.
3. Training consumes prepared partitions and exports a versioned artifact.
4. Inference loads that artifact and does not depend on the training process at request time.
5. The held-out test partition is not used for fitting or model selection.
6. Outcome-derived information and retrospective leakage are excluded from predictive input.

The authoritative persistence arrangement between Parquet and PostgreSQL remains an open architecture decision. The current diagrams therefore show both without claiming a finalized source of truth.

## 10. Verification architecture

| Boundary | Verification |
|---|---|
| Pure frontend formatting and normalization | Unit tests |
| Frontend interaction and asynchronous state | Component/integration tests |
| GitHub request mapping and fallbacks | Service tests with controlled responses |
| Prediction HTTP contract | Live service contract tests including validation and CORS |
| Frontend installation and build | Node.js 24 GitHub Actions workflow |
| Future trained predictor | Unit, smoke, evaluation and artifact-compatibility tests |
| Future database | Schema, constraint and persistence integration tests |
| Critical browser-to-service flow | Planned browser E2E test |

## 11. Requirements traceability

| Requirement | Architecture realization | Implementation / evidence |
|---|---|---|
| `FR-UI-01`, `FR-UI-02` | GitHub adapter and frontend state | `githubApi.ts`, `githubApi.test.ts` |
| `FR-UI-03`, `FR-UI-05`, `FR-UI-06` | Inference client and prediction panel | `inferenceApi.ts`, `PredictionPanel.tsx`, frontend tests |
| `FR-UI-04`, `NFR-COR-01` | Request-ID invalidation | `App.tsx`, delayed-response regression test |
| `FR-UI-08` | Typed service errors and UI alerts | frontend service/component tests |
| `NFR-REP-01`, `AC-05` | Frontend CI | `.github/workflows/frontend-ci.yml`, successful GitHub runs |
| `NFR-INT-01`, `AC-04` | Strict Pydantic contract | inference HTTP contract tests |
| `NFR-INT-02` | Offline/online container separation | data/training components vs. inference API |
| `NFR-DOC-01` | Canonical requirements and architecture | this document and `REQUIREMENTS.md` |

## 12. Architecture decision log

| Decision | Status | Rationale |
|---|---|---|
| Text-only baseline for MVP prediction | Accepted | Preserves the research question and limits leakage and bias surface. |
| Separate online inference from training | Accepted | Keeps interactive requests lightweight and reproducible. |
| Explicit strict HTTP contract | Accepted | Prevents silent schema drift between frontend and model service. |
| Nullable contributor metadata in the broader contract | Provisional | Supports future evaluation without claiming it belongs in the baseline. |
| PostgreSQL vs. Parquet authority | Open | Existing branches implement different parts of the persistence path. |
| Trained artifact format and loading contract | Open | Must be agreed when the classifier is connected to inference. |
| Graphify local knowledge graph | Open | Tool behavior and professor expectation require verification before adoption. |

## 13. Documentation maintenance rule

Update this file in the same pull request when a change adds, removes or rewires:

- an external system or actor relationship,
- a deployable container,
- a component or module boundary,
- an endpoint or shared interface,
- a persistence responsibility,
- a model-artifact dependency,
- a dependency direction.

A behavior-only change inside an existing boundary does not require diagram churn. If the change also modifies what the system must achieve, update [REQUIREMENTS.md](REQUIREMENTS.md) in the same pull request and preserve strict problem/solution separation.

Generated knowledge-graph output such as `graphify-out/` is a local analysis artifact and must not be committed.
