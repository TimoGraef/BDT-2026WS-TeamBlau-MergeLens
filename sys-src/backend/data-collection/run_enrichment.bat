@echo off
cd /d "%~dp0"

if not exist .env (
    echo Missing .env with GITHUB_TOKEN.
    exit /b 1
)

docker build -t mergelens-data-collection .
if errorlevel 1 exit /b 1

docker run --rm --env-file .env --mount "type=bind,source=%CD%\output,target=/app/output" --entrypoint python mergelens-data-collection -u api_enrichment.py %*
exit /b %errorlevel%
