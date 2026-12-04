from collections import Counter
import logging
import math
import re
from time import sleep, time
from urllib.parse import urljoin, urlsplit

import requests
from urllib3.exceptions import InvalidHeader
from urllib3.util import Retry

from data_collection import RETRY_DELAYS, RETRY_STATUSES, as_object

API_VERSION = "2026-03-10"
LOGGER = logging.getLogger(__name__)
REPO_PATH = r"(?:repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+|repositories/[0-9]+)"
PATHS = {
    "pr": rf"/{REPO_PATH}/pulls/[0-9]+",
    "issue": rf"/{REPO_PATH}/issues/[0-9]+",
    "user": r"/(?:users/[A-Za-z0-9_-]+(?:%5[Bb]bot%5[Dd]|\[bot\])?|user/[0-9]+)",
}


class ApiError(RuntimeError):
    pass


class UnavailableResource(ApiError):
    pass


def validate_url(url, kind):
    try:
        parts = urlsplit(url) if isinstance(url, str) else None
    except ValueError:
        parts = None
    if (
        parts is None
        or not url.isascii()
        or any(char.isspace() for char in url)
        or parts.scheme != "https"
        or parts.netloc.lower() != "api.github.com"
        or parts.query
        or parts.fragment
        or not re.fullmatch(PATHS[kind], parts.path)
        or any(part in {".", ".."} for part in parts.path.split("/"))
    ):
        raise ApiError(f"Invalid GitHub {kind} API URL")


def integer_header(response, name):
    value = response.headers.get(name, "")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def error_message(response):
    try:
        message = as_object(response.json()).get("message")
    except ValueError:
        return ""
    return message.casefold() if isinstance(message, str) else ""


class GitHubApi:
    def __init__(self, session, token, metrics=None, save_metrics=None):
        self.session = session
        self.metrics = metrics if metrics is not None else Counter()
        self.save_metrics = save_metrics
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "MergeLens-Phase-2",
        })
        self.reset_at = self.metrics.get("next_request_at")

    def record(self, metric):
        self.metrics[metric] += 1
        if self.save_metrics is not None:
            self.save_metrics(self.metrics)

    def wait_for_limit(self, seconds):
        self.record("rate_limit_waits")
        LOGGER.warning("GitHub rate limit reached, waiting %.1f seconds", seconds)
        sleep(seconds)

    def set_reset(self, deadline):
        self.reset_at = deadline
        if deadline is None:
            self.metrics.pop("next_request_at", None)
        else:
            self.metrics["next_request_at"] = deadline

    def get(self, url, kind):
        attempt = 0
        redirects = 0
        while True:
            validate_url(url, kind)
            if self.reset_at is not None:
                remaining_wait = self.reset_at - time()
                if remaining_wait > 0:
                    self.wait_for_limit(remaining_wait)
                self.set_reset(None)
            self.record(f"{kind}_requests")
            try:
                response = self.session.get(url, timeout=(10, 30), allow_redirects=False)
            except requests.exceptions.SSLError:
                raise ApiError(f"GitHub {kind} request failed TLS verification") from None
            except (requests.Timeout, requests.ConnectionError,
                    requests.exceptions.ChunkedEncodingError) as exc:
                delay = RETRY_DELAYS[attempt] if attempt < len(RETRY_DELAYS) else None
                reason = type(exc).__name__
                rate_limited = False
            except requests.RequestException as exc:
                raise ApiError(f"GitHub {kind} request failed ({type(exc).__name__})") from None
            else:
                status = response.status_code
                limit = integer_header(response, "X-RateLimit-Limit")
                remaining = integer_header(response, "X-RateLimit-Remaining")
                reset = integer_header(response, "X-RateLimit-Reset")
                if limit is not None:
                    self.metrics["last_rate_limit"] = limit
                if remaining == 0 and reset:
                    self.set_reset(reset + 1)
                if status in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location")
                    if not location or redirects >= 5:
                        raise ApiError(f"GitHub {kind} returned an invalid redirect")
                    url = urljoin(url, location)
                    redirects += 1
                    continue
                if status == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        raise ApiError(f"GitHub {kind} returned invalid JSON") from None
                    if not isinstance(payload, dict):
                        raise ApiError(f"GitHub {kind} returned an unexpected JSON structure")
                    return payload
                if status == 401:
                    raise ApiError("GitHub rejected GITHUB_TOKEN (HTTP 401)")
                rate_limited = self.is_rate_limited(response, remaining)
                if not rate_limited and status in {403, 404, 410, 451}:
                    raise UnavailableResource(f"GitHub {kind} resource unavailable (HTTP {status})")
                if (
                    not rate_limited and kind == "pr" and status == 422
                    and "too many files changed" in error_message(response)
                ):
                    raise UnavailableResource("GitHub PR changes too many files (HTTP 422)")
                reason = f"HTTP {status}"
                delay = self.retry_delay(response, attempt, rate_limited)
                if rate_limited and delay is not None:
                    self.set_reset(time() + delay)
                    if attempt == len(RETRY_DELAYS):
                        delay = None
            if delay is None:
                raise ApiError(f"GitHub {kind} request failed ({reason})")
            attempt += 1
            self.record("retries")
            if not rate_limited:
                LOGGER.warning("GitHub %s request failed (%s), retrying in %.1f seconds",
                               kind, reason, delay)
                sleep(delay)

    @staticmethod
    def is_rate_limited(response, remaining):
        if response.status_code == 429:
            return True
        if response.status_code not in {403, 422}:
            return False
        if remaining == 0 or "Retry-After" in response.headers:
            return True
        return "rate limit" in error_message(response)

    def retry_delay(self, response, attempt, rate_limited):
        if not rate_limited and attempt >= len(RETRY_DELAYS):
            return None
        try:
            retry_after = Retry().get_retry_after(response) or 0  # pyright: ignore[reportArgumentType]
        except InvalidHeader:
            retry_after = 0
        backoff = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]
        if rate_limited:
            reset_wait = max(0, math.ceil(self.reset_at - time())) if self.reset_at else 0
            wait = max(retry_after, reset_wait) or 60 * 2**attempt
            return max(backoff, wait)
        if response.status_code in RETRY_STATUSES:
            return max(backoff, retry_after)
        return None
