# MergeLens Inference User Guide

The inference API predicts PR merge outcomes using the trained MergeLens classifier.
Phase 1 uses PR text, and Phase 2 additionally uses author metadata.

## Obtain the Model Artifacts

With access to the private [MergeLens-Artifacts](https://github.com/TimoGraef/MergeLens-Artifacts)
repository and Git LFS installed, clone it alongside the MergeLens repository:

```sh
git lfs install
git clone https://github.com/TimoGraef/MergeLens-Artifacts.git
git -C MergeLens-Artifacts lfs pull
```

`Classifier/` contains the available model runs, each in its own directory
(for example, `Classifier/full-run-batch8-17-12/`). Copy `phase1/` and `phase2/`
from the same run into `sys-src/backend/inference/models/`:

```text
models/
  phase1/
    run.json
    text/
    tokenizer/
  phase2/
    run.json
    text/
    tokenizer/
    fusion.safetensors
```

The checkpoint directories contain the trained weights, model configuration,
tokenizer and run metadata. Phase 2 also contains the fusion weights and the
training-derived metadata scaling in `run.json`. The model artifacts are excluded
from Git and mounted read-only by Docker Compose.

## Start the API

Set the following in a local `sys-src/.env` file, using your configured local
database password. Compose requires `POSTGRES_PASSWORD` even when starting only inference.

```dotenv
POSTGRES_PASSWORD=your-local-password
```

Compose loads the trained checkpoints at `/models` by default. Alternatively,
set `MERGELENS_MODELS_PATH` to an absolute path to the selected model run to mount
its checkpoints directly. Missing or invalid checkpoints cause startup to fail.

From the MergeLens repository root, run:

```sh
docker compose --env-file sys-src/.env -f sys-src/docker-compose.yml up --build inference
```

The default URL is `http://localhost:8000`. Set `INFERENCE_PORT` to change the
host port. For browser testing, set the frontend to **Live Inference** and use
the published URL. `INFERENCE_CORS_ORIGINS` accepts a comma-separated list of
allowed browser origins and defaults to `http://localhost:3000,http://localhost:5173`.
Set `VITE_INFERENCE_API_URL` at frontend build time to make that URL the default.

The service uses the CPU by default. Check `GET /health` to confirm that the
model has loaded. With both checkpoints available, `phases` contains `phase1`
and `phase2`, and `model_version` starts with `modernbert-`.

## Send a Request

`GET /health` reports the service status and model version. Send a nonblank
`title` and a string `description` to `POST /predict`. The description may be
empty. For example, in PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/predict `
    -ContentType 'application/json' -Body '{"title":"Fix parser","description":""}'
```

The response contains `merge_probability` (0 to 1), `predicted_class`
(`merged` or `closed_without_merge`), `model_version`, and `latency_ms`.
It also includes `warning`, which is `null` unless the trained inference path
classifies the input as confidently non-English. In that case the response retains
the prediction and includes the following warning object.

```json
{
  "code": "non_english",
  "message": "The model was fine-tuned on predominantly English pull requests. The detected language differs from the training data, which may affect prediction reliability."
}
```

Trained inference reuses the text normalization, language detection and tokenization
functions from preprocessing, with the tokenizer saved in the checkpoint.
Language detection does not filter prediction requests.
English, uncertain and insufficient-text inputs receive no warning.

Optional author fields are `user_followers`, `user_following`, `user_public_repos`,
`user_public_gists`, `user_has_bio`, `user_has_public_email`, and
`account_age_days`. Omit unknown values or send `null`. Count account age in
completed days at PR opening. Trained inference uses Phase 2 when its
checkpoint and all seven author features are available. Otherwise it uses Phase 1.

## Run the HTTP Tests

The HTTP contract tests expect the dummy predictor. Set `MERGELENS_MODEL_DIR=` in
the local environment file and restart the API with the Compose command above.
Confirm that `/health` reports `dummy-random-v1`, then run from the repository root:

```sh
python sys-src/backend/inference/test/test_http_contract.py
```

The script defaults to `http://127.0.0.1:8000`. Set `INFERENCE_TEST_URL` for another
URL or to enable the HTTP tests when using `unittest discover -s test` from the
inference module directory.

Remove the empty `MERGELENS_MODEL_DIR` setting or set it to `/models`, then restart
the service for trained inference.

## Verify Trained Inference

From `sys-src/`, start the trained API and run the artifact-backed HTTP tests.
Use the tokenized Parquet snapshot associated with the selected model run and
substitute its filename below. Both checkpoints must be available.

```sh
docker compose up -d --build --wait inference
docker compose run --rm --no-deps -e INFERENCE_TEST_URL=http://inference:8000 -e INFERENCE_TEST_DATASET=/test-data/prepared.parquet -e PYTHONPATH=/app -v "./backend/pr-classifier/input/tokenized_<timestamp>.parquet:/test-data/prepared.parquet:ro" -v "./backend/inference/test/test_trained_inference.py:/test-data/test_trained_inference.py:ro" --entrypoint python inference -m unittest discover -s /test-data -p test_trained_inference.py -v
```

The tests verify the dataset hash and compare the API against the offline
predictor for four held-out PRs per model phase, covering both outcome classes
and short and long inputs. They also verify Phase 1 fallback with incomplete
metadata. Probabilities must agree within an absolute tolerance of `1e-5`.
