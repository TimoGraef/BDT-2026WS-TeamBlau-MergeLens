# MergeLens Inference User Guide

The inference API returns random predictions for frontend and HTTP integration
tests. It identifies itself as `dummy-random-v1`.

## Start the API

From the repository root, run:

```sh
docker compose -f sys-src/docker-compose.yml up --build inference
```

The default URL is `http://localhost:8000`. Set `INFERENCE_PORT` to change the
host port. For browser testing, set the frontend to **Live Inference** and use
the published URL. `INFERENCE_CORS_ORIGINS` accepts a comma-separated list of
allowed browser origins and defaults to `http://localhost:3000,http://localhost:5173`.
Set `VITE_INFERENCE_API_URL` at frontend build time to make that URL the default.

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

Optional author fields are `user_followers`, `user_following`, `user_public_repos`,
`user_public_gists`, `user_has_bio`, `user_has_public_email`, and
`account_age_days`. Omit unknown values or send `null`. Count account age in
completed days at PR opening. The dummy validates these fields and generates its
score independently of their values.

## Run the HTTP Tests

With the API running, use this command from the repository root:

```sh
python sys-src/backend/inference/test/test_http_contract.py
```

The script defaults to `http://127.0.0.1:8000`. Set `INFERENCE_TEST_URL` for another
URL or to enable the HTTP tests when using `unittest discover -s test` from the
inference module directory.
