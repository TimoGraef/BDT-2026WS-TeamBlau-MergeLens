import os
from contextlib import asynccontextmanager
from random import random
from time import perf_counter
from typing import Annotated, Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

PLACEHOLDER_VERSION = "dummy-random-v1"
MODEL_VERSION = PLACEHOLDER_VERSION  # Kept for backwards compatibility of imports.
DEFAULT_ORIGINS = "http://localhost:3000,http://localhost:5173"
ProfileCount = Annotated[int, Field(ge=0, le=2**63 - 1)]
AccountAgeDays = Annotated[int, Field(ge=0, le=2**31 - 1)]
NON_ENGLISH_WARNING = (
    "The model was fine-tuned on predominantly English pull requests. "
    "The detected language differs from the training data, which may affect prediction reliability."
)


def load_server():
    """Return a ModelServer when MERGELENS_MODEL_DIR is set, otherwise None (placeholder mode).

    A configured but unloadable model is a deployment error: startup fails loudly
    instead of silently serving random predictions.
    """
    model_dir = os.getenv("MERGELENS_MODEL_DIR", "").strip()
    if not model_dir:
        return None
    from model_serving import ModelServer  # Imported lazily: torch is only needed with a model.

    return ModelServer(model_dir, device=os.getenv("MERGELENS_DEVICE", "cpu"))


@asynccontextmanager
async def lifespan(application):
    application.state.server = load_server()
    yield


app = FastAPI(title="MergeLens Inference", description="Merge-outcome predictions for pull requests",
              lifespan=lifespan)
app.state.server = None
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv("INFERENCE_CORS_ORIGINS", DEFAULT_ORIGINS).split(",")
        if origin.strip()
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class PredictionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]  # PR API: title
    description: str  # PR API: body
    user_followers: ProfileCount | None = None  # Users API: followers
    user_following: ProfileCount | None = None  # Users API: following
    user_public_repos: ProfileCount | None = None  # Users API: public_repos
    user_public_gists: ProfileCount | None = None  # Users API: public_gists
    user_has_bio: bool | None = None  # Users API: presence of bio
    user_has_public_email: bool | None = None  # Users API: presence of email
    account_age_days: AccountAgeDays | None = None  # PR and Users APIs: created_at delta --> Account age in days at PR opening


class PredictionWarning(BaseModel):
    code: Literal["non_english"]
    message: str


class PredictionResponse(BaseModel):
    predicted_class: Literal["merged", "closed_without_merge"]  # Inference: score threshold
    merge_probability: Annotated[float, Field(ge=0, le=1)]  # Inference: P(merged) from the served model
    model_version: str  # Inference: service model identifier
    latency_ms: Annotated[float, Field(ge=0)]  # Inference: elapsed prediction time
    warning: PredictionWarning | None = None


@app.get("/health")
def health() -> dict:
    server = app.state.server
    if server is None:
        return {"status": "ok", "model_version": PLACEHOLDER_VERSION}
    return {"status": "ok", "model_version": server.version(server.phases[-1]), "phases": server.phases}


@app.post("/predict")
def predict(request: PredictionRequest) -> PredictionResponse:
    started = perf_counter()
    server = app.state.server
    warning = None
    if server is None:
        probability, version = random(), PLACEHOLDER_VERSION
    else:
        metadata = request.model_dump(exclude={"title", "description"})
        probability, version, language = server.predict(request.title, request.description, metadata)
        if language == "non_english":
            warning = PredictionWarning(code="non_english", message=NON_ENGLISH_WARNING)
    return PredictionResponse(
        predicted_class="merged" if probability >= 0.5 else "closed_without_merge",
        merge_probability=probability,
        model_version=version,
        latency_ms=(perf_counter() - started) * 1000,
        warning=warning,
    )
