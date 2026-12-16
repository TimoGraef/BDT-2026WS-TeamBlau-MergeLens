import os
from random import random
from time import perf_counter
from typing import Annotated, Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MODEL_VERSION = "dummy-random-v1"
DEFAULT_ORIGINS = "http://localhost:3000,http://localhost:5173"
ProfileCount = Annotated[int, Field(ge=0, le=2**63 - 1)]
AccountAgeDays = Annotated[int, Field(ge=0, le=2**31 - 1)]

app = FastAPI(title="MergeLens Inference", description="Random predictions for integration tests")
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


class PredictionResponse(BaseModel):
    predicted_class: Literal["merged", "closed_without_merge"]  # Inference: score threshold
    merge_probability: Annotated[float, Field(ge=0, le=1)]  # Inference: random score
    model_version: str  # Inference: service model identifier
    latency_ms: Annotated[float, Field(ge=0)]  # Inference: elapsed prediction time


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "model_version": MODEL_VERSION}


@app.post("/predict")
def predict(request: PredictionRequest) -> PredictionResponse:
    started = perf_counter()
    probability = random()
    return PredictionResponse(
        predicted_class="merged" if probability >= 0.5 else "closed_without_merge",
        merge_probability=probability,
        model_version=MODEL_VERSION,
        latency_ms=(perf_counter() - started) * 1000,
    )
