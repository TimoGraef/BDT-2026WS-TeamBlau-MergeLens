import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import file_digest, sha256
import json
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import gmtime
from urllib.parse import urlsplit

import polars as pl
import requests

from data_collection import OUTPUT_DIR, SCHEMA, as_int, as_object, as_string, parse_timestamp, presence
from github_api import API_VERSION, ApiError, GitHubApi, UnavailableResource, validate_url

LOGGER = logging.getLogger(__name__)
ENRICHED_SCHEMA = {**SCHEMA, "resolved_by_author": pl.Boolean}
COUNTS = ("followers", "following", "public_repos", "public_gists")
API_METRICS = ("pr_requests", "issue_requests", "user_requests", "cache_hits", "retries",
               "rate_limit_waits")
RESULT_METRICS = (
    "successful_enrichments", "failed_records", "skipped_unavailable", "skipped_pr_id_mismatch",
    "unresolved_records",
    "verified_merged", "verified_unmerged", "unknown_outcomes_resolved",
    "corrected_merge_labels", "unresolved_outcomes",
    "resolved_by_author_true", "resolved_by_author_false", "resolved_by_author_null",
    "excluded_resolved_by_author", "excluded_unknown_resolver",
    "excluded_by_issue_prefilter",
    "excluded_bot_prs", "excluded_bot_accounts", "pr_state_discrepancies",
    "issue_state_discrepancies", "merged_action_discrepancies", "unverified_creator_type",
)


class IntegrityError(RuntimeError):
    pass


class MismatchedPullRequest(IntegrityError):
    pass


class InsufficientCandidates(ValueError):
    pass


def utc_now():
    return datetime.now(UTC).isoformat()


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Could not read checkpoint {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise IntegrityError(f"Expected a JSON object in checkpoint {path}")
    return data


def write_json(path, value):
    with TemporaryDirectory(dir=path.parent) as temporary:
        staged = Path(temporary) / path.name
        staged.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        staged.replace(path)


@contextmanager
def run_lock(directory):
    with (directory / "run.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError(f"Could not lock enrichment checkpoint {directory}") from None
        yield


@contextmanager
def run_log(path):
    handler = logging.FileHandler(path, mode="a", encoding="utf-8")
    formatter = logging.Formatter("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
    formatter.converter = gmtime
    handler.setFormatter(formatter)
    handler.setLevel(logging.INFO)
    handler.addFilter(lambda record: record.name in {LOGGER.name, "github_api"})
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield
    except KeyboardInterrupt:
        LOGGER.warning("Enrichment interrupted")
        raise
    except Exception:
        LOGGER.exception("Enrichment stopped with an error")
        raise
    finally:
        root.removeHandler(handler)
        handler.close()


def select_sample(source, seed, requested, excluded_ids=()):
    data = pl.scan_parquet(source)
    if data.collect_schema() != SCHEMA:
        raise ValueError("Source Parquet must have the Phase 1 schema")
    candidates = (
        data.select("pr_id", "terminal_action", "pr_api")
        .filter(pl.col("terminal_action").is_in(list(requested)),
                pl.col("pr_id") > 0, pl.col("pr_api").is_not_null(), pl.col("pr_api") != "")
        .unique(subset="pr_id", keep="first", maintain_order=True)
        .filter(~pl.col("pr_id").is_in(pl.Series(excluded_ids, dtype=pl.Int64).implode()))
        .select("pr_id", "terminal_action")
        .collect()
        .sort("pr_id")
    )
    groups = []
    for action, count in requested.items():
        if not count:
            continue
        eligible = candidates.filter(pl.col("terminal_action") == action)
        if eligible.height < count:
            raise InsufficientCandidates(f"Requested {count} distinct {action} PRs, "
                                         f"but only {eligible.height} are eligible")
        groups.append(eligible.sample(n=count, seed=seed, with_replacement=False, shuffle=True))
    selected = pl.concat(groups).with_row_index("sample_order")
    return (
        data.filter(pl.col("pr_id").is_in(selected["pr_id"].implode()),
                    pl.col("pr_api").is_not_null(), pl.col("pr_api") != "")
        .join(selected.lazy(), on=["pr_id", "terminal_action"])
        .unique(subset="pr_id", keep="first", maintain_order=True)
        .sort("sample_order")
        .select(list(SCHEMA))
        .collect()
    )


def get_sample(source, directory, config):
    manifest = directory / "manifest.json"
    sample_path = directory / "sample.parquet"
    if manifest.is_file():
        saved = read_json(manifest)
        if saved["configuration"] != config:
            raise IntegrityError("Checkpoint does not match the source and sampling configuration")
        sample = pl.read_parquet(sample_path)
        if sample.schema != SCHEMA or sample["pr_id"].to_list() != saved["sample_pr_ids"]:
            raise IntegrityError(f"Sample does not match checkpoint manifest {manifest}")
        return sample, saved
    sample = select_sample(source, config["seed"], config["requested_sample_counts"])
    saved = {
        "configuration": config,
        "started_at": utc_now(),
        "sample_pr_ids": sample["pr_id"].to_list(),
        "actual_sample_counts": dict(sample.group_by("terminal_action").len().iter_rows()),
    }
    write_sample(sample_path, sample)
    write_json(manifest, saved)
    return sample, saved


def write_sample(path, frame):
    with TemporaryDirectory(dir=path.parent) as temporary:
        staged = Path(temporary) / path.name
        frame.write_parquet(staged)
        staged.replace(path)


def api_id(value):
    return as_int(as_object(value).get("id")) or None


def read_pr(api, row):
    payload = api.get(row["pr_api"], "pr")
    returned_id = api_id(payload)
    if returned_id is None:
        raise IntegrityError(f"GitHub returned a missing or invalid PR ID for PR {row['pr_id']}")
    if returned_id != row["pr_id"]:
        raise MismatchedPullRequest(f"GitHub returned PR ID {returned_id}; expected {row['pr_id']}")
    repo = as_object(as_object(payload.get("base")).get("repo"))
    if repo.get("private") is True or repo.get("visibility") in ("internal", "private"):
        raise UnavailableResource("PR repository is no longer public")
    creator = as_object(payload.get("user"))
    creator_url = as_string(creator.get("url"))
    creator_id = api_id(creator)
    if creator_url is None and creator_id is not None:
        creator_url = f"https://api.github.com/user/{creator_id}"
    if creator_url is not None:
        validate_url(creator_url, "user")
    merged = payload.get("merged")
    pr = {
        "creator_id": creator_id,
        "creator_url": creator_url,
        "creator_type": as_string(creator.get("type")),
        "merger_id": api_id(payload.get("merged_by")),
        "issue_url": as_string(payload.get("issue_url")),
        "state": as_string(payload.get("state")),
        "merged": merged if type(merged) is bool else None,
    }
    title, body = as_string(payload.get("title")), as_string(payload.get("body"))
    if title is not None:
        pr["title"] = title
    if body is not None or ("body" in payload and payload["body"] is None):
        pr["description"] = body
    return pr


def get_creator(api, user_cache, pr):
    url, creator_id = pr["creator_url"], pr["creator_id"]
    if url is None:
        return {}
    key = str(creator_id) if creator_id else sha256(url.lower().encode()).hexdigest()
    path = user_cache / f"{key}.json"
    if path.is_file():
        profile = read_json(path)
        api.record("cache_hits")
        return profile
    payload = api.get(url, "user")
    user_id = api_id(payload)
    if user_id is None or (creator_id is not None and user_id != creator_id):
        raise IntegrityError("GitHub user ID could not be verified against the PR creator")
    profile = {
        "id": user_id,
        "type": as_string(payload.get("type")),
        "user_created_at": as_string(payload.get("created_at")),
        **{f"user_{field}": as_int(payload.get(field)) for field in COUNTS},
        "user_has_bio": presence(payload, "bio"),
        "user_has_public_email": presence(payload, "email"),
    }
    write_json(path, profile)
    return profile


def fetch_issue(api, url):
    payload = api.get(url, "issue")
    author = as_object(payload.get("user"))
    issue = {
        "url": as_string(payload.get("url")),
        "pr_url": as_string(as_object(payload.get("pull_request")).get("url")),
        "state": as_string(payload.get("state")),
        "author_url": as_string(author.get("url")),
        "author_id": api_id(author),
        "closer_id": api_id(payload.get("closed_by")),
    }
    if "number" in payload:
        issue["number"] = as_int(payload["number"])
    return issue


def prefetch_issue(api, row):
    validate_url(row["pr_api"], "pr")
    repository, number = row["pr_api"].rsplit("/pulls/", 1)
    url = f"{repository}/issues/{number}"
    try:
        return {"url": url, "issue": fetch_issue(api, url)}
    except UnavailableResource as exc:
        return {"url": url, "unavailable": str(exc)}


def same_url(first, second):
    return bool(first and second and first.casefold() == second.casefold())


def rejected_by_issue(row, issue):
    return (
        issue.get("state") == "closed"
        and issue.get("number") == int(urlsplit(row["pr_api"]).path.rsplit("/", 1)[-1])
        and same_url(issue.get("pr_url"), row["pr_api"])
        and same_url(issue.get("author_url"), row["user_api"])
        and issue.get("author_id") is not None
        and issue["author_id"] == issue.get("closer_id")
    )


def read_issue(api, row, pr, prefetch):
    issue_url = pr["issue_url"]
    validate_url(issue_url, "issue")
    expected_number = int(urlsplit(row["pr_api"]).path.rsplit("/", 1)[-1])
    if int(urlsplit(issue_url).path.rsplit("/", 1)[-1]) != expected_number:
        raise IntegrityError(f"Issue URL does not match PR number for PR {row['pr_id']}")
    if urlsplit(issue_url).path.split("/")[:-2] != urlsplit(row["pr_api"]).path.split("/")[:-2]:
        # The PR may have moved. GitHub's PR payload supplies the current issue URL.
        LOGGER.info("GitHub returned a current issue URL in a different repository path")
    if prefetch and (
        same_url(prefetch["url"], issue_url)
        or same_url(prefetch.get("issue", {}).get("url"), issue_url)
    ):
        if "unavailable" in prefetch:
            raise UnavailableResource(prefetch["unavailable"])
        issue = prefetch["issue"]
    else:
        issue = fetch_issue(api, issue_url)
    if "number" in issue and issue["number"] != expected_number:
        raise IntegrityError(f"GitHub returned a different issue number for PR {row['pr_id']}")
    return {"state": issue["state"], "closer_id": issue["closer_id"]}


def resolve_by_author(api, path, row, state, pr):
    actor_id = None
    if pr["state"] == "closed":
        if pr["merged"] is True:
            actor_id = pr["merger_id"]
        elif pr["merged"] is False and pr["issue_url"] is not None:
            if "issue" not in state:
                state["issue"] = read_issue(api, row, pr, state.get("issue_prefetch"))
                write_json(path, state)
            if state["issue"]["state"] == "closed":
                actor_id = state["issue"]["closer_id"]
    author_id = pr["creator_id"]
    return author_id == actor_id if author_id and actor_id else None


def enrich_record(api, user_cache, path, row, state, include_resolved_by_author):
    if not include_resolved_by_author:
        if "issue_prefetch" not in state:
            state["issue_prefetch"] = prefetch_issue(api, row)
            write_json(path, state)
        if rejected_by_issue(row, state["issue_prefetch"].get("issue", {})):
            state["excluded_resolution"] = "excluded_resolved_by_author"
            state["excluded_by_issue_prefilter"] = True
            return

    if "pr" not in state:
        state["pr"] = read_pr(api, row)
        write_json(path, state)
    pr = state["pr"]
    if pr["creator_type"] == "Bot":
        state["excluded_bot"] = pr["creator_id"] or pr["creator_url"]
        return

    resolved = None
    if not include_resolved_by_author:
        if pr["creator_id"]:
            resolved = resolve_by_author(api, path, row, state, pr)
        if resolved is not False:
            state["excluded_resolution"] = (
                "excluded_resolved_by_author" if resolved else "excluded_unknown_resolver"
            )
            return

    creator = get_creator(api, user_cache, pr)
    if creator.get("type") == "Bot":
        state["excluded_bot"] = creator.get("id") or pr["creator_id"] or pr["creator_url"]
        return
    if include_resolved_by_author:
        resolved = resolve_by_author(api, path, row, state, pr)
    updates = {
        **{key: value for key, value in pr.items() if key in ("title", "description")},
        **{name: creator.get(name) for name in SCHEMA if name.startswith("user_")
           and name != "user_api"},
        "user_api": pr["creator_url"] or row["user_api"],
        "merged": pr["merged"],
        "resolved_by_author": resolved,
    }
    account_type = creator.get("type") or pr["creator_type"]
    state["creator_type_verified"] = account_type in {"User", "Organization", "Mannequin"}
    state["updates"] = updates


def summarize(sample, directory):
    metrics = Counter({name: 0 for name in RESULT_METRICS})
    records = []
    bot_accounts = set()
    for row in sample.iter_rows(named=True):
        path = directory / f"{row['pr_id']}.json"
        state = read_json(path) if path.is_file() else {}
        if "unavailable" in state:
            metrics["skipped_unavailable"] += 1
        elif "pr_id_mismatch" in state:
            metrics["skipped_pr_id_mismatch"] += 1
        elif "excluded_bot" in state:
            metrics["excluded_bot_prs"] += 1
            if state["excluded_bot"] is not None:
                bot_accounts.add(state["excluded_bot"])
        elif "excluded_resolution" in state:
            metrics[state["excluded_resolution"]] += 1
            metrics["excluded_by_issue_prefilter"] += bool(state.get("excluded_by_issue_prefilter"))
        elif "updates" in state:
            updates = state["updates"]
            merged, resolved = updates["merged"], updates["resolved_by_author"]
            metrics["successful_enrichments"] += 1
            metrics["verified_merged"] += merged is True
            metrics["verified_unmerged"] += merged is False
            metrics["unknown_outcomes_resolved"] += row["merged"] is None and merged is not None
            metrics["corrected_merge_labels"] += (
                row["merged"] is not None and merged is not None and row["merged"] != merged
            )
            metrics["unresolved_outcomes"] += merged is None
            metrics["resolved_by_author_true"] += resolved is True
            metrics["resolved_by_author_false"] += resolved is False
            metrics["resolved_by_author_null"] += resolved is None
            metrics["pr_state_discrepancies"] += state["pr"]["state"] != "closed"
            metrics["issue_state_discrepancies"] += (
                "issue" in state and state["issue"]["state"] != "closed"
            )
            metrics["merged_action_discrepancies"] += row["terminal_action"] == "merged" and (
                merged is False
            )
            metrics["unverified_creator_type"] += not state["creator_type_verified"]
            metrics["unresolved_records"] += (
                merged is None or resolved is None or not state["creator_type_verified"]
            )
            records.append({**row, **updates,
                            "user_created_at": parse_timestamp(updates["user_created_at"])})
    metrics["excluded_bot_accounts"] = len(bot_accounts)
    metrics["pending_records"] = sample.height - (
        len(records) + metrics["skipped_unavailable"] + metrics["skipped_pr_id_mismatch"]
        + metrics["excluded_bot_prs"] + metrics["excluded_resolved_by_author"]
        + metrics["excluded_unknown_resolver"]
    )
    return pl.from_dicts(records, schema=ENRICHED_SCHEMA), metrics


def publish(data, report, csv, parquet, metadata):
    with TemporaryDirectory(dir=csv.parent) as temporary:
        staging = Path(temporary)
        staged_csv = staging / csv.name
        staged_parquet = staging / parquet.name
        staged_metadata = staging / metadata.name
        data.write_csv(staged_csv)
        data.write_parquet(staged_parquet)
        staged_metadata.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        staged_csv.replace(csv)
        staged_parquet.replace(parquet)
        staged_metadata.replace(metadata)


def process_batch(batch, api, pr_cache, user_cache, include_resolved_by_author):
    for index, row in enumerate(batch.iter_rows(named=True), start=1):
        if index == 1 or index % 50 == 0:
            LOGGER.info("Processing batch candidate %d of %d", index, batch.height)
        path = pr_cache / f"{row['pr_id']}.json"
        state = read_json(path) if path.is_file() else {}
        if any(key in state for key in ("updates", "excluded_bot", "unavailable", "pr_id_mismatch",
                                        "excluded_resolution")):
            continue
        try:
            enrich_record(api, user_cache, path, row, state, include_resolved_by_author)
        except UnavailableResource as exc:
            state["unavailable"] = str(exc)
            LOGGER.warning("Skipping PR %s: %s", row["pr_id"], exc)
        except MismatchedPullRequest as exc:
            state["pr_id_mismatch"] = str(exc)
            LOGGER.warning("Skipping PR %s: %s", row["pr_id"], exc)
        except (ApiError, IntegrityError) as exc:
            exc.add_note(f"While enriching PR {row['pr_id']}")
            raise
        write_json(path, state)


def action_counts(frame, requested):
    counts = dict(frame.group_by("terminal_action").len().iter_rows())
    return {action: counts.get(action, 0) for action in requested}


def fill_sample(source, sample, seed, requested, directory, api, pr_cache, user_cache,
                include_resolved_by_author):
    reserve = sorted(directory.glob("reserve-*.parquet"))
    if reserve:
        sample = pl.concat([sample, *[pl.read_parquet(path) for path in reserve]])
        if sample["pr_id"].n_unique() != sample.height:
            raise IntegrityError("Checkpoint contains duplicate sampled PR IDs")
    batch = sample
    round_number = len(reserve)
    while True:
        process_batch(batch, api, pr_cache, user_cache, include_resolved_by_author)
        data, metrics = summarize(sample, pr_cache)
        actual = action_counts(data, requested)
        LOGGER.info("Enriched PRs so far: %s. Targets: %s", actual, requested)
        deficits = {action: requested[action] - actual[action] for action in requested}
        if not any(deficits.values()):
            return sample, data, metrics
        if any(count < 0 for count in deficits.values()):
            raise IntegrityError("Enrichment exceeds the requested sample counts")
        round_number += 1
        replacement_seed = (seed + round_number) % 2**64
        try:
            batch = select_sample(source, replacement_seed, deficits, sample["pr_id"].to_list())
        except InsufficientCandidates as exc:
            write_json(directory / "status.json", {
                "status": "incomplete", "actual_sample_counts": actual, "remaining": deficits,
                "metrics": dict(metrics), "reason": str(exc),
            })
            raise
        write_sample(directory / f"reserve-{round_number:06d}.parquet", batch)
        LOGGER.info("Selected %d replacements for %s", batch.height, deficits)
        sample = pl.concat([sample, batch])


def run_enrichment(session, token, source, seed, requested, include_resolved_by_author=True):
    if not token.strip():
        raise ValueError("GITHUB_TOKEN is required for GitHub API enrichment")
    if not 0 <= seed < 2**64 or any(count < 1 for count in requested.values()):
        raise ValueError("Sample sizes must be positive and the seed must be an unsigned 64-bit integer")
    with source.open("rb") as original:
        digest = file_digest(original, "sha256").hexdigest()
    config = {
        "source": source.name,
        "source_sha256": digest,
        "seed": seed,
        "requested_sample_counts": requested,
        "github_api_version": API_VERSION,
        "version": 2,
    }
    # Preserve the existing run ID and checkpoints for the default selection policy.
    if not include_resolved_by_author:
        config["include_resolved_by_author"] = False
        config["issue_prefilter"] = True
    run_id = sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:20]
    directory = source.parent / ".enrichment-checkpoints" / run_id
    directory.mkdir(parents=True, exist_ok=True)
    source_stem = source.stem.removeprefix("pull_requests_")
    author_suffix = "" if include_resolved_by_author else "_a0"
    prefix = f"{source_stem}_e_c{requested['closed']}_m{requested['merged']}_s{seed}{author_suffix}_{run_id}"
    legacy_prefix = (f"{source.stem}_enriched_closed{requested['closed']}_merged{requested['merged']}"
                     f"_seed{seed}_{run_id}")
    suffixes = (".csv", ".parquet", "_summary.json")
    csv, parquet, metadata = (source.parent / f"{prefix}{suffix}"
                              for suffix in suffixes)
    legacy_paths = tuple(source.parent / f"{legacy_prefix}{suffix}" for suffix in suffixes)
    pr_cache = directory / "prs"
    user_cache = directory / "users"
    api_counts = directory / "api.json"
    log_path = source.parent / f"{prefix}.log"
    legacy_log = source.parent / f"{legacy_prefix}.log"
    if legacy_log.is_file() and not log_path.is_file():
        log_path = legacy_log
    with run_lock(directory), run_log(log_path):
        LOGGER.info("Progress log: %s", log_path)
        LOGGER.info("%s enrichment for %s with targets %s and seed %d",
                    "Resuming" if (directory / "manifest.json").is_file() else "Starting",
                    source.name, requested, seed)
        LOGGER.info("Include author-resolved PRs: %s", include_resolved_by_author)
        sample, manifest = get_sample(source, directory, config)
        if all(path.is_file() for path in (csv, parquet, metadata)):
            LOGGER.info("Enrichment already complete. Summary: %s", metadata.name)
            return csv, parquet, metadata
        if all(path.is_file() for path in legacy_paths):
            LOGGER.info("Enrichment already complete. Summary: %s", legacy_paths[-1].name)
            return legacy_paths
        pr_cache.mkdir(exist_ok=True)
        user_cache.mkdir(exist_ok=True)
        api_metrics = Counter(read_json(api_counts) if api_counts.is_file() else {})
        api = GitHubApi(session, token.strip(), api_metrics,
                        lambda counts: write_json(api_counts, counts))
        try:
            sample, data, metrics = fill_sample(source, sample, seed, requested, directory, api,
                                                pr_cache, user_cache, include_resolved_by_author)
        finally:
            write_json(api_counts, api_metrics)
        attempted = action_counts(sample, requested)
        report = {
            **config,
            "include_resolved_by_author": include_resolved_by_author,
            "source_metadata": (f"{source.stem}_summary.json" if
                                source.with_name(f"{source.stem}_summary.json").is_file() else None),
            "actual_sample_counts": action_counts(data, requested),
            "attempted_sample_counts": attempted,
            "replacement_counts": {action: attempted[action] - requested[action]
                                   for action in requested},
            "started_at": manifest["started_at"],
            "finished_at": utc_now(),
            "status": "completed",
            "metrics": {**metrics, **{key: api_metrics[key] for key in API_METRICS}},
            "last_rate_limit": api_metrics.get("last_rate_limit"),
        }
        report["datasets"] = {"csv": csv.name, "parquet": parquet.name}
        publish(data, report, csv, parquet, metadata)
        if (directory / "status.json").is_file():
            write_json(directory / "status.json", report)
        LOGGER.info("Enrichment complete: %d PRs. Summary: %s", data.height, metadata.name)
    return csv, parquet, metadata


def boolean_option(value):
    values = {"true": True, "false": False}
    try:
        return values[value.casefold()]
    except KeyError:
        raise argparse.ArgumentTypeError("expected true or false") from None


def main():
    parser = argparse.ArgumentParser(description="Enrich a reproducible Phase 1 sample via GitHub.")
    parser.add_argument("--source", required=True, help="Phase 1 Parquet filename in the output folder")
    parser.add_argument("--closed", type=int, default=1000, help="Number of closed-action PRs")
    parser.add_argument("--merged", type=int, default=1000, help="Number of merged-action PRs")
    parser.add_argument("--seed", type=int, default=42, help="Sampling seed")
    parser.add_argument("--include-resolved-by-author", "--include_resolved_by_author",
                        type=boolean_option, default=True, metavar="{true,false}",
                        help="Use false to retain only PRs confirmed to be resolved by someone else")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR,
                        help="Directory for the input, outputs, and checkpoints")
    args = parser.parse_args()
    if Path(args.source).name != args.source or Path(args.source).suffix.lower() != ".parquet":
        parser.error("--source must be a Parquet filename in the output directory")
    token = os.getenv("GITHUB_TOKEN", "")
    if not token.strip():
        parser.error("GITHUB_TOKEN is required for GitHub API enrichment")
    logging.basicConfig(format="%(levelname)s %(message)s", level=logging.INFO)
    with requests.Session() as session:
        paths = run_enrichment(session, token, args.output_dir / args.source, args.seed,
                               {"closed": args.closed, "merged": args.merged},
                               include_resolved_by_author=args.include_resolved_by_author)
    for path in paths:
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()
