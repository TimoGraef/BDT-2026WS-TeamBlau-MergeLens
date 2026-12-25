# MergeLens Requirements

**Status:** Living specification

**Scope:** Problem space only

**Last reviewed:** 2026-12-18

**Repository baseline:** audited `main` commit `df43b65`

This document defines what MergeLens must achieve and why. It intentionally avoids implementation technologies, component layouts, libraries, internal packages, interfaces and deployment choices. Those belong in [ARCHITECTURE.md](ARCHITECTURE.md). Section 8 summarizes satisfaction by requirement ID so that implemented standalone work is not mistaken for an integrated product capability.

## 1. Purpose

Maintainers frequently need to triage pull requests before a complete technical review is available. MergeLens investigates whether historical pull-request **title and description** can provide a lightweight indication of the probability that a pull request will eventually be merged.

The prediction is an assistive historical signal. It is not proof of code quality, not an explanation for closure and not an automated merge recommendation.

## 2. Stakeholders

| Stakeholder | Need |
|---|---|
| Maintainer | Load a pull request, request an indication and understand its limitations. |
| Project team | Build and evaluate a reproducible prediction pipeline. |
| Research reviewer | Trace claims to data, experiments, implementation and verification evidence. |
| Data subject / GitHub user | Have public data handled proportionately without fabricated or unnecessary personal information. |

## 3. Scope

### 3.1 MVP scope

- Historical public pull-request acquisition and terminal-outcome labeling.
- A text-only binary baseline whose predictive inputs are the pull-request title and description.
- Reproducible preprocessing, leakage-resistant partitioning, training and evaluation.
- Maintainer-triggered prediction for a selected pull request using the trained text baseline.
- Presentation of predicted class, probability, model identity, execution mode, latency and limitations.
- Local, reproducible execution of deliverable system components.

Title and description remain the binding baseline even when experimental extensions exist. An executable demo or random placeholder does not satisfy the trained-prediction parts of the MVP.

### 3.2 Explicitly outside the MVP

- Automatic pull-request acceptance or rejection.
- Treating merge outcome as ground truth for technical quality.
- Source-code, patch or repository-context analysis as baseline predictive input.
- Contributor-profile metadata as a baseline predictive input.
- Training a model during a normal prediction request.
- Mandatory public-cloud hosting.
- Fabricating missing fields or inferring private profile information.

### 3.3 Separate research experiment: contributor metadata

Seven public contributor features may be evaluated in a separate research experiment: follower count, following count, public repository count, public gist count, presence of a public biography, presence of a public email and account age at pull-request opening.

This experiment is outside the MVP. It must remain separately identifiable from the title-and-description baseline, require complete and scientifically justified feature handling, and report incremental effect, bias risks, privacy implications and missing-data limitations. It must not silently replace the baseline or be presented as an integrated production capability merely because fusion code exists.

## 4. Domain rules

| ID | Rule |
|---|---|
| `BR-01` | A merged pull request is the positive class (`1`). |
| `BR-02` | A pull request closed without merging is the negative class (`0`). |
| `BR-03` | Open, unknown or otherwise nonterminal outcomes are not negative labels. |
| `BR-04` | Review feedback such as requested changes is not a terminal outcome. |
| `BR-05` | All observations belonging to the same pull request must remain in one dataset partition. |
| `BR-06` | Predictive inputs must not contain outcome-derived or future-only information. |
| `BR-07` | The displayed probability always means the estimated probability of the historical class `merged`. |
| `BR-08` | A prediction must be presented as a triage indicator and never as an authority decision. |
| `BR-09` | Unknown metadata remains unknown; missing numeric and boolean values must not be replaced with invented zero/false values. |
| `BR-10` | Account age, when used descriptively or experimentally, is measured at pull-request opening time. |
| `BR-11` | Exact and near-duplicate pull requests identified as one duplicate group must remain in one dataset partition. |

Equal class balancing, an exact 80/10/10 partition ratio, exclusion of self-resolved pull requests and exclusion of records with an unknown resolver are **not** domain rules. They are current implementation or scientific choices requiring confirmation before becoming binding requirements.

## 5. Functional requirements

### 5.1 Historical data and labels

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-DATA-01` | The system shall collect historical public pull-request events for a defined observation period. | A bounded run records its period, source and completion status. |
| `FR-DATA-02` | The system shall associate related events with a stable pull-request identity. | Duplicate observations can be detected and one pull request cannot be split into unrelated identities. |
| `FR-DATA-03` | The system shall determine terminal merged and closed-without-merge outcomes according to the domain rules. | Open and indeterminate pull requests are excluded from binary labels. |
| `FR-DATA-04` | The system shall tolerate unavailable optional enrichment data. | A missing optional profile field does not invalidate an otherwise usable pull request. |
| `FR-DATA-05` | The system shall persist collected records so later stages do not depend on repeating the complete acquisition process. | A later stage can resume from persisted output with recorded provenance. The requirement does not prescribe a database. |

### 5.2 Preprocessing and partitions

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-PREP-01` | The system shall clean and normalize pull-request title and description without changing the historical label. | The transformation is deterministic for the same input and configuration. |
| `FR-PREP-02` | The system shall identify unusable or out-of-scope records, including records that do not meet the selected language policy. | Exclusion counts and reasons are reported. Resolver-based exclusions, if used, are separately reported rather than assumed by this requirement. |
| `FR-PREP-03` | The system shall create disjoint training, validation and test partitions while isolating each exact- or near-duplicate group. | No pull-request identity or identified duplicate group occurs in more than one partition. The chosen ratios and any balancing policy are recorded with the run. |
| `FR-PREP-04` | The system shall preserve nullable candidate metadata independently of the text-only baseline. | Missing values remain explicitly missing after preprocessing. |
| `FR-PREP-05` | The system shall persist prepared datasets and their configuration. | A training run can identify the exact prepared dataset and split definition used. |
| `FR-PREP-06` | The system shall produce or derive the title-and-description representation required by baseline training and prediction. | The same documented input transformation and representation rules can be applied to prepared records and interactive requests. |

### 5.3 Training and evaluation

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-ML-01` | The system shall train a binary classifier using pull-request title and description as the MVP predictive inputs. | The baseline training input contains no contributor, outcome-derived, source-code or patch features. |
| `FR-ML-02` | The system shall evaluate generalization on a held-out test partition not used for fitting or model selection. | Test results are produced only after model selection and refer to a recorded model version. |
| `FR-ML-03` | The system shall report class-sensitive evaluation evidence. | At minimum, per-class precision, recall and F1 plus a confusion matrix are available. |
| `FR-ML-04` | The system shall preserve the trained model and all information required for consistent prediction. | The preserved model identifies its version, preprocessing assumptions and input-representation contract. |
| `FR-ML-05` | If the separate seven-feature metadata experiment is conducted, it shall be evaluated against the text-only baseline without replacing it. | Results state incremental predictive effect and discuss completeness, bias, privacy and scientific suitability; the experiment remains outside MVP acceptance. |
| `FR-ML-06` | The metadata experiment shall support a bounded, traceable search for training settings while preserving the deployed prediction contract. | Candidates are selected using validation data only. The search records settings, intermediate results and elimination decisions, and preserves one deployable winner. |

### 5.4 Interactive triage

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-UI-01` | A maintainer shall be able to select a real public pull request. | The system displays the resolved repository, pull-request number, title and description or an actionable retrieval error. |
| `FR-UI-02` | The system shall retrieve available public author-profile metadata without making it mandatory for baseline prediction. | Profile failure does not block loading or evaluating an otherwise available pull request. |
| `FR-UI-03` | A maintainer shall explicitly initiate prediction. | Merely loading a pull request does not start training or automatically decide its disposition. |
| `FR-UI-04` | The system shall keep a prediction associated with the pull request that produced it. | A delayed response for pull request A cannot appear as the current result after pull request B is selected. |
| `FR-UI-05` | The system shall display the predicted historical outcome and `P(merged)`. | The class and probability are consistent with one another and clearly labeled. |
| `FR-UI-06` | The system shall expose prediction provenance. | The response view identifies model version, execution mode and latency source, and visibly distinguishes placeholders from a trained classifier. |
| `FR-UI-07` | The system shall explain the decision boundary. | The interface states that the result is not proof of quality and does not automate review decisions. |
| `FR-UI-08` | The system shall provide actionable error feedback. | Retrieval, validation, connectivity and inference failures are distinguishable to the maintainer. |
| `FR-UI-09` | The live MVP prediction path shall apply the trained title-and-description baseline to the selected pull request. | A raw pull-request request is transformed with the artifact's input contract and served by the recorded trained model; a heuristic or random result does not pass. |
| `FR-UI-10` | The system shall provide a language-related reliability warning alongside a valid prediction when the PR is confidently detected as non-English. | The prediction remains available with a warning for confidently non-English input. English, uncertain and insufficient-text classifications do not trigger this warning. |

## 6. Non-functional requirements

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `NFR-COR-01` | Results shall remain correctly associated under asynchronous interaction. | The delayed-response regression scenario passes automatically. |
| `NFR-REP-01` | Builds and tests shall be reproducible from committed dependency declarations. | Clean automated environments can install dependencies, run the applicable automated verification and build every deliverable component. |
| `NFR-REP-02` | Data and model experiments shall be traceable. | Dataset, split, configuration, model version and metrics can be connected to one run. |
| `NFR-LOC-01` | The deliverable system shall support local execution. | Required components can be started without mandatory external cloud infrastructure. |
| `NFR-INT-01` | Component interfaces shall use explicit, validated contracts. | Invalid or unexpected request fields are rejected rather than silently accepted. |
| `NFR-INT-02` | Offline training and online prediction shall remain separate responsibilities. | A normal prediction does not modify training data or fit model parameters. |
| `NFR-INT-03` | Delivery status shall distinguish standalone implementation, integrated behavior, placeholders and gaps. | Product documentation and user-visible provenance do not describe isolated or placeholder behavior as end-to-end trained inference. |
| `NFR-PRV-01` | Only relevant public data shall be collected. | Secrets and private profile values are absent from persisted project artifacts. |
| `NFR-PRV-02` | Missing information shall not be fabricated. | Unknown values remain nullable through acquisition and preprocessing. |
| `NFR-USE-01` | The result shall be understandable to a maintainer. | Probability meaning, class, limitations, execution mode and errors are visible without inspecting raw logs. |
| `NFR-PERF-01` | Interactive prediction latency shall be measured. | The integrated evaluation reports latency on the target local environment and distinguishes service/model latency from browser round-trip or local-demo timing. |

## 7. System-level acceptance scenarios

### `AC-01` — Successful trained real-PR evaluation

1. The maintainer provides a valid public pull-request reference.
2. The system resolves and displays the pull request.
3. Optional public profile metadata is displayed when available.
4. The maintainer initiates evaluation.
5. The system transforms the title and description according to the recorded baseline artifact contract.
6. The trained baseline returns a class, `P(merged)`, model version and latency.
7. The interface displays the execution mode and non-authority disclaimer.

A deterministic heuristic or random placeholder result may support demonstrations and contract testing, but does not satisfy this scenario.

### `AC-02` — Optional profile data unavailable

1. The pull request is available.
2. The public user-profile request fails or lacks fields.
3. The pull request remains loadable and evaluable by the text-only baseline.
4. Unknown profile values remain unknown.

### `AC-03` — Delayed response safety

1. Pull request A is selected and evaluation begins.
2. Before A returns, pull request B is selected.
3. A returns after B is active.
4. A's result does not overwrite B's current prediction panel.

### `AC-04` — Invalid prediction request

1. A request violates the published input contract.
2. The system rejects it with a validation response.
3. No prediction is presented as successful.

### `AC-05` — Reproducible component verification

1. A pull request changes a deliverable component or its workflow.
2. Automated verification installs locked dependencies.
3. The applicable static checks, automated tests and deliverable build run.
4. The pull request receives a visible pass or fail result.

### `AC-06` — Duplicate-group partition isolation

1. Exact or near-duplicate records are assigned one duplicate-group identity.
2. Training, validation and test partitions are generated.
3. Every retained member of that group appears in only one partition.
4. An automated invariant check fails if a group crosses partitions.

### `AC-07` — Baseline prediction consistency

1. A completed text-baseline model and its input-representation contract are selected.
2. A title-and-description request is submitted through the deployed prediction path.
3. The selected trained model is used rather than a heuristic or random generator.
4. The response identifies the model version and is consistent with the model's recorded prediction behavior for the same transformed input, within declared numeric tolerance.

## 8. Requirement satisfaction against audited main

Detailed technologies, components, interfaces and implementation evidence belong in [ARCHITECTURE.md](ARCHITECTURE.md). This summary prevents partial realization from being mistaken for end-to-end acceptance without importing solution-space detail into this specification.

| Requirement group | Satisfaction on audited `main` `df43b65` | Remaining requirement gap |
|---|---|---|
| `FR-DATA-01`–`FR-DATA-05` | Substantially satisfied; collected records can be persisted as files and imported into PostgreSQL | Automatic continuity from acquisition into every later stage is not yet demonstrated as one reproducible run. |
| `FR-PREP-01`–`FR-PREP-05`, `AC-06` | Substantially satisfied; preprocessing supports file-based and PostgreSQL-backed execution | Final scientific policies identified in Section 10 remain open. |
| `FR-PREP-06` | Shared representation implemented | Predictions for prepared records and the deployed API agreed on selected held-out cases. |
| `FR-ML-01`–`FR-ML-04` | Substantially satisfied for standalone training, evaluation and deployed inference | Browser-to-model verification remains pending. |
| `FR-ML-05` | Experimental implementation counts exclusions for missing author data and compares both models on the same eligible test PRs | Scientific suitability and comparative evidence remain open. |
| `FR-UI-01`–`FR-UI-08` | Substantially satisfied, including placeholder-backed evaluation, exact payload inspection and optional Phase 2 metadata input | Placeholder behavior is not trained-model evidence. |
| `FR-UI-09`, `AC-01`, `AC-07` | Trained API path verified; browser validation pending | The deployed API applies the recorded trained baseline and matches the offline predictor for selected held-out PRs. |
| `NFR-REP-01` | Substantially satisfied: frontend and backend workflows install locked dependencies, run component tests, exercise PostgreSQL and verify the containerized frontend-to-inference contract | Scientific experiment provenance and one complete raw-data-to-served-model reproduction remain to be demonstrated. |

## 9. Traceability convention

Each future feature or structural PR should reference affected requirement IDs. [ARCHITECTURE.md](ARCHITECTURE.md) maps these requirements to their architectural realization and implementation evidence. Tests and run evidence should retain the same identifiers where practical. Status claims must use `IMPLEMENTED-STANDALONE`, `INTEGRATED`, `PLACEHOLDER/MOCK` or `PLANNED/GAP` consistently.

## 10. Open requirement decisions

- Final observation period and dataset-size target.
- Exact language policy and treatment of empty descriptions.
- Final quality and latency thresholds for the trained text baseline.
- Confirmation or replacement of the current equal-class, exact 80/10/10 split policy.
- Whether self-resolved pull requests and records with unknown resolvers should be excluded from the scientific dataset.
- Missing-metadata handling and suitability criteria for the separate seven-feature experiment.
- Required retention period for datasets, run manifests and model artifacts.

Database use is not a requirement. The accepted persistence, retention, reproducibility and operational needs determine whether the architecture requires one.
