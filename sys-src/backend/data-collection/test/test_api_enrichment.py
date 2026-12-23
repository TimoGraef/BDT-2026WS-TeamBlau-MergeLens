import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, call, patch

import polars as pl
from polars.testing import assert_frame_equal
import requests

from api_enrichment import ENRICHED_SCHEMA, IntegrityError, boolean_option, run_enrichment
from api_enrichment import select_sample
from data_collection import SCHEMA, parse_timestamp
from github_api import API_VERSION, ApiError, GitHubApi, UnavailableResource

ROOT = "https://api.github.com"
TOKEN = "test-token"
REQUESTED = {"closed": 2, "merged": 2}


def source_row(pr_id, action, merged=None):
    return {
        "pr_id": pr_id, "repo_id": 2, "pr_api": f"{ROOT}/repos/example/project/pulls/{pr_id}",
        "user_api": f"{ROOT}/users/archive-user", "title": "Archive title",
        "opened_at": parse_timestamp("2026-01-01T00:00:00Z"),
        "closed_at": parse_timestamp("2026-01-01T01:00:00Z"),
        "terminal_action": action, "merged": merged,
    }


def response(payload=None, status=200, **headers):
    result = requests.Response()
    result.status_code = status
    result.headers.update(headers)
    result._content = json.dumps(payload).encode()
    return result


def pull(pr_id, merged, user_id=10, state="closed", merger=None):
    return {
        "id": pr_id, "title": f"API title {pr_id}", "body": None if pr_id == 2 else "New\nbody",
        "state": state, "merged": merged,
        "user": {"id": user_id, "url": f"{ROOT}/users/creator-{user_id}", "type": "User"},
        "merged_by": merger, "issue_url": f"{ROOT}/repos/example/project/issues/{pr_id}",
    }


def user(user_id, account_type="User"):
    return {
        "id": user_id, "type": account_type, "created_at": "2020-01-02T02:00:00+02:00",
        "followers": 2, "following": 0, "public_repos": 5, "public_gists": 1,
        "bio": "Private fixture text", "email": None,
    }


class EnrichmentTests(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.output / "phase1.parquet"
        self.session = MagicMock()
        self.session.headers = {}

    def write_source(self, rows):
        frame = pl.from_dicts(rows, schema=SCHEMA)
        frame.write_parquet(self.source)
        frame.write_csv(self.source.with_suffix(".csv"))
        self.source.with_name("phase1_summary.json").write_text('{"phase": 1}', encoding="utf-8")
        return frame

    def run_sample(self):
        return run_enrichment(self.session, TOKEN, self.source, 42, REQUESTED)

    def assert_no_exports(self):
        self.assertEqual([path.name for path in self.output.glob("*_e_c*_m*_s*")
                          if path.suffix != ".log"], [])

    def test_sampling_1000_per_group_without_replacement(self):
        rows = [source_row(i, "closed" if i <= 1050 else "merged") for i in range(1, 2101)]
        self.write_source(rows + [rows[0], rows[-1], source_row(1, "merged")])
        requested = {"closed": 1000, "merged": 1000}
        sample = select_sample(self.source, 42, requested)
        self.assertEqual(sample["pr_id"].n_unique(), 2000)
        self.assertEqual(dict(sample.group_by("terminal_action").len().iter_rows()), requested)
        self.assertEqual(sample.schema, SCHEMA)
        assert_frame_equal(sample, select_sample(self.source, 42, requested))
        self.assertNotEqual(sample["pr_id"].to_list(),
                            select_sample(self.source, 43, requested)["pr_id"].to_list())
        with self.assertRaisesRegex(ValueError, "Requested 1100 distinct closed PRs.*1050"):
            select_sample(self.source, 42, {"closed": 1100, "merged": 1000})

    def test_enrichment_metadata_and_source_protection(self):
        original = self.write_source([
            source_row(1, "merged", True), source_row(2, "closed", True),
            source_row(3, "closed"), source_row(4, "merged", True), source_row(5, "merged", True),
        ])
        before = {file: file.read_bytes() for file in self.output.iterdir()}
        endpoints = {
            "pulls/1": pull(1, True, merger={"id": 10}),
            "pulls/2": pull(2, False),
            "pulls/3": pull(3, False, user_id=11, state="open"),
            "pulls/4": pull(4, True, user_id=40),
            "pulls/5": pull(5, True, merger={"id": 10}),
            "issues/2": {"number": 2, "state": "closed", "closed_by": {"id": 20}},
            "users/creator-10": user(10),
            "users/creator-11": {"id": 11, "type": "User"},
            "users/creator-40": user(40, "Bot"),
        }
        self.session.get.side_effect = lambda url, **_: response(
            endpoints[url.split("/project/")[-1] if "/project/" in url else url.split(ROOT + "/")[1]]
        )
        csv, parquet, summary = self.run_sample()
        frame = pl.read_parquet(parquet)
        assert_frame_equal(pl.read_csv(csv, schema_overrides=ENRICHED_SCHEMA), frame)
        self.assertEqual(frame.schema, ENRICHED_SCHEMA)
        rows = {row["pr_id"]: row for row in frame.to_dicts()}
        self.assertEqual(set(rows), {1, 2, 3, 5})
        self.assertEqual(rows[1]["title"], "API title 1")
        self.assertEqual(rows[1]["description"], "New\nbody")
        self.assertIsNone(rows[2]["description"])
        self.assertIs(rows[1]["resolved_by_author"], True)
        self.assertIs(rows[2]["resolved_by_author"], False)
        self.assertIsNone(rows[3]["resolved_by_author"])
        self.assertIs(rows[2]["merged"], False)
        self.assertIs(rows[3]["merged"], False)
        self.assertEqual(rows[1]["user_api"], f"{ROOT}/users/creator-10")
        self.assertEqual(rows[1]["user_created_at"], parse_timestamp("2020-01-02T00:00:00Z"))
        self.assertEqual(rows[1]["user_followers"], 2)
        self.assertEqual(rows[1]["user_following"], 0)
        self.assertEqual(rows[1]["user_public_repos"], 5)
        self.assertEqual(rows[1]["user_public_gists"], 1)
        self.assertIs(rows[1]["user_has_bio"], True)
        self.assertIs(rows[1]["user_has_public_email"], False)
        self.assertIsNone(rows[3]["user_has_public_email"])
        assert_frame_equal(frame.select("pr_id", "opened_at", "closed_at", "terminal_action")
                           .sort("pr_id"), original.filter(pl.col("pr_id") != 4)
                           .select("pr_id", "opened_at", "closed_at", "terminal_action"))
        report = json.loads(summary.read_text(encoding="utf-8"))
        self.assertEqual(report["source_metadata"], "phase1_summary.json")
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["actual_sample_counts"], REQUESTED)
        self.assertEqual(report["attempted_sample_counts"], {"closed": 2, "merged": 3})
        self.assertEqual(report["replacement_counts"], {"closed": 0, "merged": 1})
        self.assertEqual(report["datasets"], {"csv": csv.name, "parquet": parquet.name})
        self.assertRegex(parquet.name, r"^phase1_e_c2_m2_s42_[0-9a-f]{20}\.parquet$")
        metrics = report["metrics"]
        for key, expected in {
            "successful_enrichments": 4, "verified_merged": 2, "verified_unmerged": 2,
            "unknown_outcomes_resolved": 1, "corrected_merge_labels": 1,
            "resolved_by_author_true": 2, "resolved_by_author_false": 1,
            "resolved_by_author_null": 1, "pr_state_discrepancies": 1, "excluded_bot_prs": 1,
            "excluded_bot_accounts": 1, "pr_requests": 5, "issue_requests": 1,
            "user_requests": 3, "cache_hits": 2, "failed_records": 0,
        }.items():
            self.assertEqual(metrics[key], expected, key)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        for path in self.output.rglob("*.json"):
            contents = path.read_text(encoding="utf-8")
            self.assertNotIn(TOKEN, contents)
            self.assertNotIn("Private fixture text", contents)
        self.session.get.reset_mock()
        self.assertEqual(self.run_sample(), (csv, parquet, summary))
        self.session.get.assert_not_called()

        run_id = parquet.stem.rsplit("_", 1)[-1]
        old_prefix = f"phase1_enriched_closed2_merged2_seed42_{run_id}"
        old_paths = tuple(self.output / f"{old_prefix}{suffix}"
                          for suffix in (".csv", ".parquet", "_summary.json"))
        for path, old in zip((csv, parquet, summary), old_paths):
            path.rename(old)
        self.assertEqual(self.run_sample(), old_paths)
        self.session.get.assert_not_called()

    def test_only_other_resolvers_are_exported_and_replaced_within_group(self):
        self.source = self.output / "pull_requests_20260101T000000Z_20261128T000000Z.parquet"
        self.write_source([source_row(i, "closed" if i < 4 else "merged") for i in range(1, 7)])
        requested = {"closed": 2, "merged": 2}
        initial = select_sample(self.source, 42, requested)
        author_closed = initial.filter(pl.col("terminal_action") == "closed")["pr_id"][0]
        unknown_merged = initial.filter(pl.col("terminal_action") == "merged")["pr_id"][0]

        def api_response(url, **_):
            if "/users/" in url:
                self.assertTrue(url.endswith("/creator-10"))
                return response(user(10))
            pr_id = int(url.rsplit("/", 1)[-1])
            author_id = 20 if pr_id == author_closed else 10
            if "/issues/" in url:
                closer_id = author_id if pr_id == author_closed else 99
                return response({
                    "number": pr_id, "state": "closed",
                    "pull_request": {"url": source_row(pr_id, "closed")["pr_api"]},
                    "user": {"id": author_id, "url": f"{ROOT}/users/archive-user"},
                    "closed_by": {"id": closer_id},
                })
            if pr_id < 4:
                return response(pull(pr_id, False, user_id=author_id))
            if pr_id == unknown_merged:
                return response(pull(pr_id, True, user_id=50))
            return response(pull(pr_id, True, merger={"id": 99}))

        self.session.get.side_effect = api_response
        csv, parquet, summary = run_enrichment(
            self.session, TOKEN, self.source, 42, requested, include_resolved_by_author=False
        )
        self.assertRegex(parquet.name,
                         r"^20260101T000000Z_20261128T000000Z_e_c2_m2_s42_a0_[0-9a-f]{20}\.parquet$")
        frame = pl.read_parquet(parquet)
        assert_frame_equal(pl.read_csv(csv, schema_overrides=ENRICHED_SCHEMA), frame)
        self.assertEqual(set(frame["pr_id"]), set(range(1, 7)) - {author_closed, unknown_merged})
        self.assertEqual(frame["resolved_by_author"].to_list(), [False] * 4)
        report = json.loads(summary.read_text(encoding="utf-8"))
        self.assertIs(report["include_resolved_by_author"], False)
        self.assertEqual(report["replacement_counts"], {"closed": 1, "merged": 1})
        self.assertEqual(report["metrics"]["excluded_resolved_by_author"], 1)
        self.assertEqual(report["metrics"]["excluded_unknown_resolver"], 1)
        self.assertEqual(report["metrics"]["excluded_by_issue_prefilter"], 1)
        self.assertEqual(report["metrics"]["pr_requests"], 5)
        self.assertEqual(report["metrics"]["issue_requests"], 6)
        urls = [request.args[0] for request in self.session.get.call_args_list]
        for pr_id in range(1, 7):
            pr_url = source_row(pr_id, "closed")["pr_api"]
            issue_url = pr_url.replace("/pulls/", "/issues/")
            self.assertEqual(urls.count(issue_url), 1)
            if pr_id == author_closed:
                self.assertNotIn(pr_url, urls)
            else:
                self.assertLess(urls.index(issue_url), urls.index(pr_url))
        self.assertEqual(report["metrics"]["user_requests"], 1)
        self.assertEqual(report["metrics"]["cache_hits"], 3)
        self.assertFalse(boolean_option("False"))
        self.assertTrue(boolean_option("TRUE"))

    def test_prefetched_issue_is_reused_after_interruption_and_redirect(self):
        self.write_source([source_row(1, "closed"), source_row(2, "merged", True)])
        requested = {"closed": 1, "merged": 1}
        moved_issue = f"{ROOT}/repos/example/renamed/issues/1"
        closed = pull(1, False)
        closed["issue_url"] = moved_issue
        self.session.get.side_effect = [
            response({"url": moved_issue, "number": 1, "state": "closed",
                      "closed_by": {"id": 99}}),
            KeyboardInterrupt(),
        ]
        with self.assertRaises(KeyboardInterrupt):
            run_enrichment(self.session, TOKEN, self.source, 42, requested, False)
        self.assert_no_exports()
        self.session.get.reset_mock()
        self.session.get.side_effect = [
            response(closed), response(user(10)), response(status=404),
            response(pull(2, True, merger={"id": 99})),
        ]
        _, parquet, summary = run_enrichment(self.session, TOKEN, self.source, 42, requested, False)
        urls = [request.args[0] for request in self.session.get.call_args_list]
        self.assertEqual(urls, [
            f"{ROOT}/repos/example/project/pulls/1", f"{ROOT}/users/creator-10",
            f"{ROOT}/repos/example/project/issues/2", f"{ROOT}/repos/example/project/pulls/2",
        ])
        self.assertEqual(pl.read_parquet(parquet)["resolved_by_author"].to_list(), [False, False])
        report = json.loads(summary.read_text(encoding="utf-8"))
        self.assertEqual(report["metrics"]["issue_requests"], 2)

    def test_404_replacement_keeps_its_action_and_survives_interruption(self):
        self.write_source([source_row(1, "closed"), source_row(2, "merged", True),
                           source_row(3, "closed")])
        requested = {"closed": 1, "merged": 1}
        first_sample = select_sample(self.source, 42, requested)
        unavailable = first_sample.filter(pl.col("terminal_action") == "closed")["pr_id"].item()
        replacement = 4 - unavailable
        self.session.get.side_effect = [
            response(status=404), response(pull(2, True)), response(user(10)),
            KeyboardInterrupt(),
        ]
        with self.assertLogs(level="INFO"):
            with self.assertRaises(KeyboardInterrupt):
                run_enrichment(self.session, TOKEN, self.source, 42, requested)
        reserve = next(self.output.glob(".enrichment-checkpoints/*/reserve-*.parquet"))
        self.assertEqual(pl.read_parquet(reserve)["pr_id"].to_list(), [replacement])
        self.assert_no_exports()
        log, = self.output.glob("*_e_c*_m*_s*.log")
        before_resume = log.read_text(encoding="utf-8")
        self.assertRegex(before_resume, r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z INFO")
        self.assertIn("Enrichment interrupted", before_resume)
        self.assertIn("HTTP 404", before_resume)
        self.session.get.reset_mock()
        self.session.get.side_effect = [
            response(pull(replacement, False)), response({"state": "closed", "closed_by": None}),
        ]
        with self.assertLogs(level="INFO"):
            _, parquet, report_path = run_enrichment(self.session, TOKEN, self.source, 42, requested)
        self.assertEqual(list(self.output.glob("*_e_c*_m*_s*.log")), [log])
        after_resume = log.read_text(encoding="utf-8")
        self.assertTrue(after_resume.startswith(before_resume))
        self.assertIn("Resuming enrichment", after_resume)
        self.assertIn("Enrichment complete: 2 PRs", after_resume)
        self.assertNotIn(TOKEN, after_resume)
        self.assertEqual([request.args[0] for request in self.session.get.call_args_list], [
            f"{ROOT}/repos/example/project/pulls/{replacement}",
            f"{ROOT}/repos/example/project/issues/{replacement}",
        ])
        frame = pl.read_parquet(parquet)
        self.assertEqual(set(frame["pr_id"]), {2, replacement})
        self.assertEqual(frame["resolved_by_author"].null_count(), 2)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["actual_sample_counts"], requested)
        self.assertEqual(report["replacement_counts"], {"closed": 1, "merged": 0})
        metrics = report["metrics"]
        self.assertEqual(metrics["skipped_unavailable"], 1)
        self.assertEqual((metrics["pr_requests"], metrics["issue_requests"],
                          metrics["user_requests"], metrics["cache_hits"]), (4, 1, 1, 1))

    def test_exhausted_action_group_preserves_checkpoint_without_publishing(self):
        self.write_source([source_row(1, "closed"), source_row(2, "merged", True)])
        self.session.get.side_effect = [response(status=404), response(pull(2, True)),
                                        response(user(10))]
        with self.assertLogs("api_enrichment", level="WARNING"):
            with self.assertRaisesRegex(ValueError, "Requested 1 distinct closed PRs.*0"):
                run_enrichment(self.session, TOKEN, self.source, 42, {"closed": 1, "merged": 1})
        self.assert_no_exports()
        status = next(self.output.glob(".enrichment-checkpoints/*/status.json"))
        self.assertEqual(json.loads(status.read_text(encoding="utf-8"))["remaining"],
                         {"closed": 1, "merged": 0})

    def test_rejects_missing_pr_id_and_requires_token(self):
        self.write_source([source_row(1, "closed"), source_row(2, "merged")])
        self.session.get.return_value = response({"merged": True})
        requested = {"closed": 1, "merged": 1}
        with self.assertRaisesRegex(ValueError, "GITHUB_TOKEN"):
            run_enrichment(self.session, " ", self.source, 42, requested)
        self.session.get.assert_not_called()
        with self.assertRaisesRegex(IntegrityError, "missing or invalid PR ID"):
            run_enrichment(self.session, TOKEN, self.source, 42, requested)
        self.assert_no_exports()

    def test_replaces_mismatched_pr_without_copying_its_data(self):
        self.write_source([source_row(1, "closed"), source_row(2, "merged", True),
                           source_row(3, "closed")])
        requested = {"closed": 1, "merged": 1}
        sample = select_sample(self.source, 42, requested)
        mismatched = sample.filter(pl.col("terminal_action") == "closed")["pr_id"].item()
        replacement = 4 - mismatched
        self.session.get.side_effect = [
            response(pull(99, True, user_id=99)), response(pull(2, True)), response(user(10)),
            response(pull(replacement, True)),
        ]
        with self.assertLogs("api_enrichment", level="WARNING") as logs:
            _, parquet, summary = run_enrichment(self.session, TOKEN, self.source, 42, requested)
        self.assertIn(f"PR ID 99; expected {mismatched}", logs.output[0])
        frame = pl.read_parquet(parquet)
        self.assertEqual(set(frame["pr_id"]), {2, replacement})
        self.assertNotIn("API title 99", frame["title"].to_list())
        report = json.loads(summary.read_text(encoding="utf-8"))
        self.assertEqual(report["metrics"]["skipped_pr_id_mismatch"], 1)
        self.assertEqual(report["metrics"]["user_requests"], 1)
        self.assertEqual(report["replacement_counts"], {"closed": 1, "merged": 0})

    def test_interruption_keeps_completed_pr_and_verified_pr_response(self):
        self.write_source([source_row(1, "closed"), source_row(2, "merged", True)])
        requested = {"closed": 1, "merged": 1}
        unresolved = pull(2, True, user_id=20)
        unresolved.pop("merged")
        self.session.get.side_effect = [
            response(pull(1, True, merger={"id": 10})), response(user(10)),
            response(unresolved), KeyboardInterrupt(),
        ]
        with self.assertRaises(KeyboardInterrupt):
            run_enrichment(self.session, TOKEN, self.source, 42, requested)
        self.assert_no_exports()
        self.session.get.reset_mock()
        self.session.get.side_effect = [response(user(20))]
        _, parquet, summary = run_enrichment(self.session, TOKEN, self.source, 42, requested)
        self.session.get.assert_called_once_with(f"{ROOT}/users/creator-20",
                                                timeout=(10, 30), allow_redirects=False)
        row = pl.read_parquet(parquet).filter(pl.col("pr_id") == 2).row(0, named=True)
        self.assertIsNone(row["merged"])
        self.assertIsNone(row["resolved_by_author"])
        metrics = json.loads(summary.read_text(encoding="utf-8"))["metrics"]
        self.assertEqual(metrics["unresolved_outcomes"], 1)
        self.assertEqual(metrics["pr_requests"], 2)


class GitHubApiTests(unittest.TestCase):
    @patch("github_api.sleep")
    def test_distinguishes_oversized_pr_from_other_422_responses(self, sleep):
        session = MagicMock()
        pr_url = f"{ROOT}/repos/example/project/pulls/1"
        message = "The request could not be processed because too many files changed"
        session.get.side_effect = [
            response({"message": message}, 422),
            response({"message": "Validation Failed"}, 422),
            response({"message": "secondary rate limit"}, 422, **{"Retry-After": "15"}),
            response({"id": 1}),
        ]
        api = GitHubApi(session, TOKEN)
        with self.assertRaisesRegex(UnavailableResource, "too many files"):
            api.get(pr_url, "pr")
        with self.assertRaisesRegex(ApiError, "HTTP 422") as failure:
            api.get(pr_url, "pr")
        self.assertNotIsInstance(failure.exception, UnavailableResource)
        with self.assertLogs("github_api", level="WARNING"):
            self.assertEqual(api.get(pr_url, "pr"), {"id": 1})
        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 15, delta=1)

    @patch("github_api.sleep")
    @patch("github_api.time", return_value=100)
    def test_honors_primary_secondary_and_transient_errors(self, clock, sleep):
        session = MagicMock()
        session.headers = {}
        session.get.side_effect = [
            response({"id": 1}, **{"X-RateLimit-Limit": "12", "X-RateLimit-Remaining": "0",
                                  "X-RateLimit-Reset": "110"}),
            response({"message": "secondary rate limit"}, 403, **{"Retry-After": "15"}),
            requests.Timeout(),
            response({"id": 2}),
        ]
        api = GitHubApi(session, TOKEN)
        with self.assertLogs("github_api", level="WARNING"):
            self.assertEqual(api.get(f"{ROOT}/users/one", "user"), {"id": 1})
            self.assertEqual(api.get(f"{ROOT}/users/two", "user"), {"id": 2})
        self.assertEqual(sleep.call_args_list, [call(11), call(15), call(4)])
        self.assertEqual(api.metrics["last_rate_limit"], 12)
        self.assertEqual(api.metrics["rate_limit_waits"], 2)
        self.assertEqual(api.metrics["retries"], 2)
        self.assertEqual(api.metrics["user_requests"], 4)
        self.assertEqual(session.headers["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual(session.headers["X-GitHub-Api-Version"], API_VERSION)

    @patch("github_api.sleep")
    def test_bounded_retry_and_redirect_validation(self, sleep):
        session = MagicMock()
        session.get.return_value = response(status=503)
        api = GitHubApi(session, TOKEN)
        with self.assertLogs("github_api", level="WARNING"):
            with self.assertRaisesRegex(ApiError, "HTTP 503"):
                api.get(f"{ROOT}/users/one", "user")
        self.assertEqual(session.get.call_count, 5)
        self.assertEqual(sleep.call_args_list, [call(2), call(4), call(8), call(16)])
        session.get.reset_mock()
        session.get.return_value = response(status=301, Location="https://evil.invalid/users/one")
        with self.assertRaisesRegex(ApiError, "Invalid GitHub user API URL"):
            api.get(f"{ROOT}/users/one", "user")
        session.get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
