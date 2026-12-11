# MergeLens Requirements

**Status:** Living specification
**Scope:** Problem space only
**Last reviewed:** 2026-12-11

This document defines what MergeLens must achieve and why. It intentionally avoids implementation technologies, container layouts, libraries, internal packages and deployment choices. Those belong in [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Purpose

Maintainers frequently need to triage pull requests before a complete technical review is available. MergeLens investigates whether historical pull-request text can provide a lightweight indication of the probability that a pull request will eventually be merged.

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
- A text-only binary baseline using the pull-request title and description.
- Reproducible preprocessing, splitting, training and evaluation.
- Maintainer-triggered prediction for a selected pull request.
- Presentation of predicted class, probability, model identity, latency and limitations.
- Local, reproducible execution of deliverable system components.

### 3.2 Explicitly outside the MVP

- Automatic pull-request acceptance or rejection.
- Treating merge outcome as ground truth for technical quality.
- Source-code, patch or repository-context analysis as baseline predictive input.
- Training a model during a normal prediction request.
- Mandatory public-cloud hosting.
- Fabricating missing fields or inferring private profile information.

### 3.3 Candidate extensions

Public contributor metadata may be collected as nullable descriptive information and may later be evaluated as an experimental predictive extension. Any such model must be compared separately with the text-only baseline and must not silently replace it.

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
| `BR-10` | Account age, when used descriptively, is measured at pull-request opening time. |

## 5. Functional requirements

### 5.1 Historical data and labels

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-DATA-01` | The system shall collect historical public pull-request events for a defined observation period. | A bounded run records its period, source and completion status. |
| `FR-DATA-02` | The system shall associate related events with a stable pull-request identity. | Duplicate observations can be detected and one pull request cannot be split into unrelated identities. |
| `FR-DATA-03` | The system shall determine terminal merged and closed-without-merge outcomes according to the domain rules. | Open and indeterminate pull requests are excluded from binary labels. |
| `FR-DATA-04` | The system shall tolerate unavailable optional enrichment data. | A missing optional profile field does not invalidate an otherwise usable pull request. |
| `FR-DATA-05` | The system shall persist collected records so later stages do not depend on repeating the complete acquisition process. | A later stage can resume from persisted output with recorded provenance. |

### 5.2 Preprocessing and partitions

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-PREP-01` | The system shall clean and normalize pull-request title and description without changing the historical label. | The transformation is deterministic for the same input and configuration. |
| `FR-PREP-02` | The system shall identify unusable or out-of-scope records, including records that do not meet the selected language policy. | Exclusion counts and reasons are reported. |
| `FR-PREP-03` | The system shall create disjoint training, validation and test partitions. | No pull-request identity occurs in more than one partition. |
| `FR-PREP-04` | The system shall preserve nullable candidate metadata independently of the text-only baseline. | Missing values remain explicitly missing after preprocessing. |
| `FR-PREP-05` | The system shall persist prepared datasets and their configuration. | A training run can identify the exact prepared dataset and split definition used. |

### 5.3 Training and evaluation

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-ML-01` | The system shall train a binary classifier using pull-request title and description as the MVP predictive inputs. | The baseline training input contains no contributor, outcome-derived, source-code or patch features. |
| `FR-ML-02` | The system shall evaluate generalization on a held-out test partition not used for fitting or model selection. | Test results are produced only after model selection and refer to a recorded model version. |
| `FR-ML-03` | The system shall report class-sensitive evaluation evidence. | At minimum, per-class precision, recall and F1 plus a confusion matrix are available. |
| `FR-ML-04` | The system shall preserve the trained model and all information required for consistent prediction. | The exported artifact identifies its model version, preprocessing assumptions and tokenizer/input contract. |
| `FR-ML-05` | An optional metadata model shall be evaluated separately from the text-only baseline. | Results state the incremental predictive effect and discuss potential bias and privacy implications. |

### 5.4 Interactive triage

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `FR-UI-01` | A maintainer shall be able to select a real public pull request. | The system displays the resolved repository, pull-request number, title and description or an actionable retrieval error. |
| `FR-UI-02` | The system shall retrieve available public author-profile metadata without making it mandatory for prediction. | Profile failure does not block loading or evaluating an otherwise available pull request. |
| `FR-UI-03` | A maintainer shall explicitly initiate prediction. | Merely loading a pull request does not start training or automatically decide its disposition. |
| `FR-UI-04` | The system shall keep a prediction associated with the pull request that produced it. | A delayed response for pull request A cannot appear as the current result after pull request B is selected. |
| `FR-UI-05` | The system shall display the predicted historical outcome and `P(merged)`. | The class and probability are consistent with one another and clearly labeled. |
| `FR-UI-06` | The system shall expose prediction provenance. | The response view identifies model version, execution mode and latency source. |
| `FR-UI-07` | The system shall explain the decision boundary. | The interface states that the result is not proof of quality and does not automate review decisions. |
| `FR-UI-08` | The system shall provide actionable error feedback. | Retrieval, validation, connectivity and inference failures are distinguishable to the maintainer. |

## 6. Non-functional requirements

| ID | Requirement | Acceptance criteria |
|---|---|---|
| `NFR-COR-01` | Results shall remain correctly associated under asynchronous interaction. | The delayed-response regression scenario passes automatically. |
| `NFR-REP-01` | Builds and tests shall be reproducible from committed dependency declarations. | A clean automated environment can install, typecheck, test and build the frontend. |
| `NFR-REP-02` | Data and model experiments shall be traceable. | Dataset, split, configuration, model version and metrics can be connected to one run. |
| `NFR-LOC-01` | The deliverable system shall support local execution. | Required components can be started without mandatory external cloud infrastructure. |
| `NFR-INT-01` | Component interfaces shall use explicit, validated contracts. | Invalid or unexpected request fields are rejected rather than silently accepted. |
| `NFR-INT-02` | Offline training and online prediction shall remain separate responsibilities. | A normal prediction does not modify training data or fit model parameters. |
| `NFR-PRV-01` | Only relevant public data shall be collected. | Secrets and private profile values are absent from persisted project artifacts. |
| `NFR-PRV-02` | Missing information shall not be fabricated. | Unknown values remain nullable through acquisition and preprocessing. |
| `NFR-USE-01` | The result shall be understandable to a maintainer. | Probability meaning, class, limitations and errors are visible without inspecting raw logs. |
| `NFR-PERF-01` | Interactive prediction latency shall be measured. | The integrated evaluation reports latency on the target local environment and distinguishes model/API latency from browser round-trip fallback. |
| `NFR-TEST-01` | Behavior changes shall be developed test-first. | A focused test demonstrates the missing or defective behavior before implementation, except for pure documentation changes. |
| `NFR-DOC-01` | Requirements and architecture shall remain consistent and traceable. | Significant features or structural changes update both canonical documents in the same PR where affected. |

## 7. System-level acceptance scenarios

### `AC-01` — Successful real-PR evaluation

1. The maintainer provides a valid public pull-request reference.
2. The system resolves and displays the pull request.
3. Optional public profile metadata is displayed when available.
4. The maintainer initiates evaluation.
5. The system returns a class, `P(merged)`, model version and latency.
6. The interface displays the non-authority disclaimer.

### `AC-02` — Optional profile data unavailable

1. The pull request is available.
2. The public user-profile request fails or lacks fields.
3. The pull request remains loadable and evaluable.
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

### `AC-05` — Reproducible frontend verification

1. A pull request changes the frontend or its workflow.
2. Automated verification installs locked dependencies.
3. Type checking, automated tests and the production build run.
4. The pull request receives a visible pass or fail result.

## 8. Traceability convention

Each future feature or structural PR should reference affected requirement IDs. [ARCHITECTURE.md](ARCHITECTURE.md) maps these requirements to containers and components. Tests and run evidence should retain the same identifiers where practical.

## 9. Open requirement decisions

- Final observation period and dataset-size target.
- Exact language policy and treatment of empty descriptions.
- Final quality and latency thresholds for the trained classifier.
- Whether and under what safeguards public contributor metadata becomes an experimental predictive feature.
- Required retention period for datasets, run manifests and model artifacts.
