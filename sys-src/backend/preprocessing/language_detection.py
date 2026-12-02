"""Detect and filter confidently non-English pull requests."""

import re
from dataclasses import dataclass
from functools import lru_cache

import polars as pl
from lingua import Language, LanguageDetectorBuilder


@dataclass(frozen=True)
class LanguageDetectionConfig:
    min_alpha_chars: int = 20
    min_words: int = 4
    confidence_threshold: float = 0.90
    min_confidence_margin: float = 0.20


@lru_cache(maxsize=1)
def get_detector():
    """Initialize the language detector only once."""

    return (
        LanguageDetectorBuilder
        .from_all_languages()
        .build()
    )


def extract_language_text(text: str | None) -> str:
    """Remove technical noise for language detection only."""

    if not text:
        return ""

    # Remove fenced Markdown code blocks.
    text = re.sub(
        r"```.*?```|~~~.*?~~~",
        " ",
        text,
        flags=re.DOTALL,
    )

    # Remove inline code.
    text = re.sub(r"`[^`\n]*`", " ", text)

    # Remove HTML comments and tags.
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)

    # Remove URLs.
    text = re.sub(r"https?://\S+|www\.\S+", " ", text)

    # Remove file paths.
    text = re.sub(
        r"\S*[/\\]\S+",
        " ",
        text,
    )

    # Remove common filenames.
    text = re.sub(
        r"\b[\w.-]+\."
        r"(?:py|js|ts|java|cpp|json|yaml|yml|md|html|css|txt|xml)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )

    # Remove function calls.
    text = re.sub(
        r"\b\w+\([^()\n]*\)",
        " ",
        text,
    )

    # Remove camelCase and PascalCase identifiers.
    text = re.sub(
        r"\b[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*\b",
        " ",
        text,
    )

    # Remove snake_case identifiers.
    text = re.sub(
        r"\b\w+_\w+\b",
        " ",
        text,
    )

    # Remove version numbers.
    text = re.sub(
        r"\bv?\d+(?:\.\d+)+\b",
        " ",
        text,
    )

    # Remove standalone uppercase technical abbreviations.
    text = re.sub(r"\b[A-Z]{2,}\b", " ", text)

    # Retain alphabetic Unicode characters and whitespace.
    text = "".join(
        char if char.isalpha() else " "
        for char in text
    )

    # Normalize whitespace.
    return " ".join(text.split())


def has_sufficient_text(
    text: str,
    config: LanguageDetectionConfig,
) -> bool:
    """Check whether enough linguistic evidence is available."""

    alpha_chars = sum(char.isalpha() for char in text)
    words = len(text.split())

    # Chinese and Japanese do not normally separate
    # every word with whitespace.
    cjk_chars = len(
        re.findall(r"[\u3040-\u30ff\u3400-\u9fff]", text)
    )

    if cjk_chars >= 10:
        return True

    return (
        alpha_chars >= config.min_alpha_chars
        and words >= config.min_words
    )


def classify_text(
    text: str,
    config: LanguageDetectionConfig,
) -> str:
    """Classify extracted natural-language text."""

    if not has_sufficient_text(text, config):
        return "insufficient_text"

    confidence_values = (
        get_detector()
        .compute_language_confidence_values(text)
    )

    if len(confidence_values) < 2:
        return "uncertain"

    best = confidence_values[0]
    second = confidence_values[1]

    margin = best.value - second.value

    if (
        best.value < config.confidence_threshold
        or margin < config.min_confidence_margin
    ):
        return "uncertain"

    if best.language == Language.ENGLISH:
        return "english"

    return "non_english"


def detect_pr_language(
    title: str | None,
    description: str | None,
    config: LanguageDetectionConfig = LanguageDetectionConfig(),
) -> str:
    """Determine the language classification of one PR."""

    title_text = extract_language_text(title)
    description_text = extract_language_text(description)

    combined_text = f"{title_text} {description_text}".strip()

    combined_result = classify_text(combined_text, config)

    # Check title and description separately to avoid
    # excluding PRs that contain meaningful English text.
    if combined_result == "non_english":

        title_result = classify_text(title_text, config)
        description_result = classify_text(
            description_text,
            config,
        )

        if "english" in (title_result, description_result):
            return "uncertain"

    return combined_result


def filter_by_language(
    data: pl.DataFrame,
    config: LanguageDetectionConfig = LanguageDetectionConfig(),
) -> tuple[pl.DataFrame, dict[str, int]]:
    """Remove confidently non-English PRs and report statistics."""

    for column in ("title", "description"):

        if column not in data.columns:
            raise ValueError(f"Missing required column: {column}")

        if data.schema[column] != pl.String:
            raise ValueError(
                f"Invalid type for {column}: "
                f"expected String, got {data.schema[column]}"
            )

    statistics = {
        "input_records": data.height,
        "english": 0,
        "non_english": 0,
        "uncertain": 0,
        "insufficient_text": 0,
    }

    keep_mask = []

    for title, description in data.select(
        "title", "description"
    ).iter_rows():

        result = detect_pr_language(
            title,
            description,
            config,
        )

        statistics[result] += 1

        keep_mask.append(result != "non_english")

    filtered = data.filter(
        pl.Series("keep", keep_mask, dtype=pl.Boolean)
    )

    statistics["remaining_records"] = filtered.height

    return filtered, statistics