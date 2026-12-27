import importlib.util
import hashlib
import json
import tempfile
import pathlib
import unittest
from unittest.mock import patch

path = pathlib.Path(__file__).resolve().parents[1] / "sdk_release_guard.py"
spec = importlib.util.spec_from_file_location("sdk_release_guard", path)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class ReleaseGuards(unittest.TestCase):
    def test_pending_pypi_possible_but_existing_wrong_repo_or_version_denied(self):
        guard.check_python_project(None)
        good = {"info": {"name": "hookstride", "project_urls": {"Repository": guard.REPO_URL}}, "releases": {}}
        guard.check_python_project(good)
        with self.assertRaises(RuntimeError):
            guard.check_python_project({"info": {"name": "hookstride", "project_urls": {}}, "releases": {}})
        with self.assertRaises(RuntimeError):
            guard.check_python_project(good | {"releases": {guard.VERSION: []}})

    def test_npm_first_stage_and_verified_existing_registry_gates(self):
        guard.check_npm_project(None, first=True)
        with self.assertRaises(RuntimeError):
            guard.check_npm_project(None)
        good = {"name": "hookstride", "repository": {"url": "git+" + guard.REPO_URL + ".git"}, "versions": {}}
        guard.check_npm_project(good)
        for payload, first in [
            (good, True), (good | {"repository": {"url": "https://example.invalid"}}, False),
            (good | {"versions": {guard.VERSION: {}}}, False),
        ]:
            with self.assertRaises(RuntimeError):
                guard.check_npm_project(payload, first=first)

    def test_env_protection_requires_native_reviewers_and_only_main(self):
        good = {"protection_rules": [{"type": "required_reviewers", "reviewers": [{"type": "User"}]}],
                "deployment_branch_policy": {"custom_branch_policies": True}}
        branches = {"branch_policies": [{"name": "main", "type": "branch"}]}
        guard.validate_environment_config(good, branches)
        for wrong in [
            good | {"protection_rules": []},
            good | {"deployment_branch_policy": None},
        ]:
            with self.assertRaises(RuntimeError):
                guard.validate_environment_config(wrong, branches)
        for policy in [
            [], [{"name": "*", "type": "branch"}],
            [{"name": "main", "type": "tag"}],
            [{"name": "main", "type": "branch"}, {"name": "dev", "type": "branch"}],
        ]:
            with self.assertRaises(RuntimeError):
                guard.validate_environment_config(good, {"branch_policies": policy})

    def test_approval_history_binds_native_review_to_exact_environment(self):
        good = {"state": "approved", "user": {"login": "owner"},
                "environments": [{"id": 22, "name": "sdk-pypi"}]}
        guard.validate_environment_approval([good], 22, "sdk-pypi")
        for invalid in (
            [], [good | {"state": "rejected"}], [good | {"user": {}}],
            [good | {"environments": [{"id": 21, "name": "sdk-pypi"}]}],
            [good | {"environments": [{"id": 22, "name": "sdk-npm"}]}],
            [good, good | {"state": "rejected"}],
        ):
            with self.assertRaises(RuntimeError):
                guard.validate_environment_approval(invalid, 22, "sdk-pypi")

    @patch.object(guard, "git", return_value="a" * 40)
    def test_owner_context_requires_exact_owner_main_and_commit(self, git):
        good = {"GITHUB_REPOSITORY": guard.REPO, "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GITHUB_REF": "refs/heads/main", "GITHUB_ACTOR": "quarj0",
                "GITHUB_TRIGGERING_ACTOR": "quarj0", "GITHUB_SHA": "a" * 40}
        with patch.dict(guard.os.environ, good, clear=True):
            self.assertEqual(guard.owner_context(), "a" * 40)
        for key, value in (("GITHUB_ACTOR", "other"), ("GITHUB_TRIGGERING_ACTOR", "other"),
                           ("GITHUB_REF", "refs/heads/dev"), ("GITHUB_EVENT_NAME", "push"),
                           ("GITHUB_REPOSITORY", "other/repo"), ("GITHUB_SHA", "b" * 40)):
            with self.subTest(key=key), patch.dict(guard.os.environ, good | {key: value}, clear=True):
                with self.assertRaises(RuntimeError):
                    guard.owner_context()

    @patch.object(guard, "validate_live_v2_health")
    @patch.object(guard, "validate_release_evidence")
    @patch.object(guard, "live_ref_commit", return_value="a"*40)
    @patch.object(guard, "git", return_value="a"*40)
    @patch.object(guard, "get_json")
    def test_release_must_be_immutable_stable_published_owner_exact_tag(self, get_json, git, live, evidence, health):
        good = {"tag_name": guard.RELEASE_TAG, "draft": False, "prerelease": False,
                "immutable": True, "published_at": "2026-12-26", "author": {"login": "quarj0"}}
        get_json.return_value = good
        guard.validate_release_tag(guard.RELEASE_TAG, "a"*40)
        for key, value in (("draft", True), ("prerelease", True), ("published_at", None),
                           ("immutable", False), ("author", {"login": "other"})):
            get_json.return_value = good | {key: value}
            with self.assertRaises(RuntimeError):
                guard.validate_release_tag(guard.RELEASE_TAG, "a"*40)
        get_json.return_value = good
        for remote in (("b"*40, "a"*40), ("a"*40, "b"*40)):
            live.side_effect = remote
            with self.assertRaises(RuntimeError):
                guard.validate_release_tag(guard.RELEASE_TAG, "a"*40)
        with self.assertRaises(RuntimeError):
            guard.validate_release_tag("wrong-tag", "a"*40)
        with self.assertRaises(RuntimeError):
            guard.validate_release_tag(guard.RELEASE_TAG, "b"*40)

    @patch.object(guard, "validate_live_v2_health")
    @patch.object(guard, "validate_release_evidence", return_value="d"*64)
    @patch.object(guard, "live_ref_commit", return_value="a"*40)
    @patch.object(guard, "git", return_value="a"*40)
    @patch.object(guard, "get_json")
    def test_ruby_only_release_preserves_independent_priority_gate_and_live_evidence(self, get_json, git, live, evidence, health):
        sha = "a"*40
        good = {"tag_name": guard.RUBY_RELEASE_TAG, "draft": False, "prerelease": False,
                "immutable": True, "published_at": "2026-12-27T19:00:00Z",
                "author": {"login": "quarj0"}, "body": "Hookstride-Release-Registry: rubygems"}
        get_json.return_value = good
        self.assertEqual(guard.validate_ruby_release_tag(guard.RUBY_RELEASE_TAG, sha), "d"*64)
        evidence.assert_called_once_with(good, sha)
        health.assert_called_once_with()
        self.assertEqual([item.args[0] for item in live.call_args_list], ["tags/ruby-v0.2.0", "heads/main"])
        with self.assertRaises(RuntimeError):
            guard.validate_release_tag(guard.RUBY_RELEASE_TAG, sha)
        for tag in (guard.RELEASE_TAG, guard.GO_TAG, "ruby-v0.2.1", "v0.2.0"):
            with self.assertRaises(RuntimeError):
                guard.validate_ruby_release_tag(tag, sha)
        for bad in ({"body": ""}, {"body": "Hookstride-Release-Registry: pypi"},
                    {"body": "Hookstride-Release-Registry: rubygems\nHookstride-Release-Registry: npm"},
                    {"immutable": False}, {"prerelease": True}, {"draft": True}, {"author":{"login":"other"}}):
            get_json.return_value = good | bad
            with self.assertRaises(RuntimeError):
                guard.validate_ruby_release_tag(guard.RUBY_RELEASE_TAG, sha)
        get_json.return_value = good
        with patch.object(guard, "VERSION", "0.3.0"), self.assertRaises(RuntimeError):
            guard.validate_ruby_release_tag(guard.RUBY_RELEASE_TAG, sha)
        live.return_value = "b"*40
        with self.assertRaises(RuntimeError):
            guard.validate_ruby_release_tag(guard.RUBY_RELEASE_TAG, sha)

    @patch.object(guard, "validate_live_v2_health")
    @patch.object(guard, "validate_release_evidence", return_value="d"*64)
    @patch.object(guard, "live_ref_commit", return_value="a"*40)
    @patch.object(guard, "git", return_value="a"*40)
    @patch.object(guard, "get_json")
    def test_single_priority_registry_tag_requires_exact_immutable_marker_and_scope(self, get_json, git, live, evidence, health):
        sha = "a"*40
        for registry, tag in guard.PRIORITY_RELEASE_TAGS.items():
            marker = guard.PRIORITY_RELEASE_MARKERS[registry]
            release = {"tag_name": tag, "draft": False, "prerelease": False,
                       "immutable": True, "published_at": "2026-12-27T19:00:00Z",
                       "author": {"login": "quarj0"}, "body": "Hookstride-Release-Registry: " + marker}
            get_json.return_value = release
            self.assertEqual(guard.validate_priority_release_tag(tag, sha, {registry}), "d"*64)
            self.assertEqual(guard.validate_priority_release_tag(tag, sha, set()), "d"*64)
            with self.assertRaises(RuntimeError):
                guard.validate_release_tag(tag, sha)
            with self.assertRaises(RuntimeError):
                guard.validate_ruby_release_tag(tag, sha)
            for other in set(guard.PRIORITY_RELEASE_TAGS) - {registry}:
                for requested in ({other}, {registry, other}):
                    with self.assertRaises(RuntimeError):
                        guard.validate_priority_release_tag(tag, sha, requested)
            for body in ("", "Hookstride-Release-Registry: rubygems", release["body"] + "\n" + release["body"]):
                get_json.return_value = release | {"body": body}
                with self.assertRaises(RuntimeError):
                    guard.validate_priority_release_tag(tag, sha, {registry})
            get_json.return_value = release | {"immutable": False}
            with self.assertRaises(RuntimeError):
                guard.validate_priority_release_tag(tag, sha, {registry})
            with patch.object(guard, "VERSION", "0.3.0"), self.assertRaises(RuntimeError):
                guard.validate_priority_release_tag(tag, sha, {registry})
        for wrong in (guard.RUBY_RELEASE_TAG, guard.GO_TAG, "v0.2.0", "python-v0.2.1"):
            with self.assertRaises(RuntimeError):
                guard.validate_priority_release_tag(wrong, sha, {"python"})
        self.assertTrue(evidence.called and health.called)

    @patch.object(guard.urllib.request, "build_opener")
    def test_live_v2_health_rejects_contradictory_marker_and_wrong_version(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.geturl.side_effect = ["https://api.hookstride.com/api/v2/health/", "https://api-dev.hookstride.com/api/v2/health/"]
        response.headers = {"X-Hookstride-Data-Plane": "go"}
        response.read.return_value = b'{"status":"ok","runtime":"go","api_version":"v2"}'
        guard.validate_live_v2_health()
        self.assertEqual(opener.return_value.open.call_count, 2)
        for marker, body in (("other", response.read.return_value), ("go", b'{"status":"ok","runtime":"go","api_version":"v1"}')):
            response.geturl.side_effect = None
            response.geturl.return_value = "https://api.hookstride.com/api/v2/health/"
            response.headers = {"X-Hookstride-Data-Plane": marker}
            response.read.return_value = body
            with self.assertRaises(RuntimeError): guard.validate_live_v2_health()

    @patch.object(guard.urllib.request, "build_opener")
    def test_phase_one_and_two_health_contracts_on_both_fixed_origins(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        expected = ["https://api.hookstride.com/api/v2/health/", "https://api-dev.hookstride.com/api/v2/health/"]
        for body in (b'{"status":"ok","runtime":"go","api_version":"v2"}', b'{"status":"ok","api_version":"v2"}'):
            response.geturl.side_effect = expected
            response.headers = {}
            response.read.return_value = body
            opener.return_value.open.reset_mock()
            guard.validate_live_v2_health()
            requests = [call.args[0] for call in opener.return_value.open.call_args_list]
            self.assertEqual([request.full_url for request in requests], expected)
            self.assertTrue(all(request.get_header("Authorization") is None for request in requests))
        for body, header, origin in (
            (b'{"status":"ok","runtime":"django","api_version":"v2"}', {}, expected[0]),
            (b'{"status":"ok","api_version":"v1"}', {}, expected[0]),
            (b'{"status":"ok","api_version":"v2"}', {"X-Hookstride-Data-Plane": "other"}, expected[0]),
            (b'{"status":"ok","api_version":"v2"}', {}, "https://wrong.invalid/api/v2/health/"),
        ):
            response.geturl.side_effect = None
            response.geturl.return_value = origin
            response.headers = header
            response.read.return_value = body
            with self.assertRaises(RuntimeError):
                guard.validate_live_v2_health()

    @patch.object(guard, "get_json")
    def test_live_tag_peels_annotated_object_and_rejects_drift_or_cycle(self, get_json):
        ref = "tags/" + guard.RELEASE_TAG
        initial = {"ref": "refs/" + ref, "object": {"sha": "a"*40, "type": "tag"}}
        annotated = {"sha": "a"*40, "object": {"sha": "b"*40, "type": "commit"}}
        get_json.side_effect = [initial, annotated]
        self.assertEqual(guard.live_ref_commit(ref), "b"*40)
        get_json.side_effect = [initial, annotated | {"object": initial["object"]}]
        with self.assertRaises(RuntimeError):
            guard.live_ref_commit(ref)
        get_json.side_effect = [initial | {"ref": "refs/tags/wrong"}]
        with self.assertRaises(RuntimeError):
            guard.live_ref_commit(ref)

    @patch.object(guard, "download_evidence_asset")
    @patch.object(guard, "get_json")
    def test_evidence_pins_exact_main_success_and_all_jobs(self, get_json, download):
        sha = "a"*40
        release = {"body": f"Hookstride-Production-API-Version: v2\nHookstride-SDK-Default-API-Version: v2\nHookstride-Release-Evidence: {sha} 123 {'b'*64}",
                   "assets": [{"name": "live-acceptance-evidence.json", "state": "uploaded", "digest": "sha256:" + "b"*64, "size": 500}]}
        download.return_value = self.receipt(sha)
        run = {"head_sha": sha, "head_branch": "main", "path": ".github/workflows/sdk-validation.yml",
               "event": "push", "status": "completed", "conclusion": "success", "repository": {"full_name": guard.REPO}}
        jobs = [{"name": name, "status": "completed", "conclusion": "success"} for name in guard.VALIDATION_JOBS]
        get_json.side_effect = [run, {"total_count": len(jobs), "jobs": jobs}]
        guard.validate_release_evidence(release, sha)
        for key, value in (("head_sha", "b"*40), ("head_branch", "dev"), ("event", "pull_request"), ("conclusion", "failure")):
            get_json.side_effect = [run | {key: value}]
            with self.assertRaises(RuntimeError):
                guard.validate_release_evidence(release, sha)
        get_json.side_effect = [run, {"total_count": len(jobs)-1, "jobs": jobs[:-1]}]
        with self.assertRaises(RuntimeError):
            guard.validate_release_evidence(release, sha)
        get_json.side_effect = [run, {"total_count": len(jobs), "jobs": jobs[:-1] + [jobs[-1] | {"conclusion": "skipped"}]}]
        with self.assertRaises(RuntimeError):
            guard.validate_release_evidence(release, sha)
        for wrong in (release | {"body": ""}, release | {"body": release["body"] + "\n" + release["body"]}, release | {"body": release["body"].replace("b"*64, "0"*64)}, release | {"assets": []}, release | {"body": release["body"].replace("Hookstride-Production-API-Version: v2", "Hookstride-Production-API-Version: v1")}, release | {"body": release["body"].replace("Hookstride-SDK-Default-API-Version: v2\n", "")}):
            with self.assertRaises(RuntimeError):
                guard.validate_release_evidence(wrong, sha)

    @staticmethod
    def receipt(sha):
        ts = "2026-12-26T14:00:00+00:00"
        results = [{"environment": env, "api_origin": origin, "api_version": "v2",
                    "initial_http_status": 201, "duplicate_http_status": 200,
                    "initial_state": "pending", "duplicate_state": "delivered",
                    "same_event_id": True, "same_idempotency_key_and_data": True,
                    "event_id_sha256": "e"*64, "https_posts_observed": 2,
                    "tls_protocols": ["TLSv1.3"], "started_at": ts, "finished_at": ts,
                    "signed_receiver_proof": None}
                   for env, origin in (("production", "https://api.hookstride.com"),
                                       ("development", "https://api-dev.hookstride.com"))]
        return {"schema": "hookstride-sdk-live-acceptance-v2", "sdk_commit": sha,
                "sdk_version": guard.VERSION, "sdk_wheel_sha256": "c"*64, "sdk_validation_run": 123,
                "owner_validation_run": 456, "generated_at": ts, "results": results,
                "no_automatic_retries": True, "no_replay": True, "production_api_version": "v2",
                "sdk_default_production_api_version": "v2", "production_witness_matches_sdk_default": True,
                "production_default_invocation": True}

    def test_exact_receipt_rejects_prior_version_and_explicit_v2_compatibility_witness(self):
        good = self.receipt("a"*40)
        self.assertEqual(guard.validate_receipt_content(good, "a"*40, "123"), "c"*64)
        for key, value in (("sdk_commit", "b"*40), ("sdk_version", "0.1.0"),
                           ("sdk_validation_run", 456), ("sdk_default_production_api_version", "v1"),
                           ("production_api_version", "v1"), ("production_witness_matches_sdk_default", False),
                           ("production_default_invocation", False), ("schema", "hookstride-sdk-live-acceptance-v1"),
                           ("sdk_wheel_sha256", "0"*64), ("no_automatic_retries", False)):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                guard.validate_receipt_content(good | {key: value}, "a"*40, "123")
        for key, value in (("api_origin", "https://other.invalid"), ("api_version", "v1"),
                           ("https_posts_observed", 3), ("same_event_id", False),
                           ("initial_http_status", 202), ("secret", "not permitted")):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                guard.validate_receipt_content(good | {"results": [good["results"][0] | {key: value}, good["results"][1]]}, "a"*40, "123")

    @patch.object(guard.urllib.request, "build_opener")
    def test_download_actual_immutable_bytes_not_metadata_only(self, opener):
        data = json.dumps(self.receipt("a"*40)).encode()
        digest = hashlib.sha256(data).hexdigest()
        asset = {"id": 42, "size": len(data)}
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = data
        with patch.dict(guard.os.environ, {"GH_TOKEN": "fixture"}):
            self.assertEqual(guard.download_evidence_asset(asset, digest)["sdk_commit"], "a"*40)
            with self.assertRaises(RuntimeError):
                guard.download_evidence_asset(asset, "b"*64)
            response.read.return_value = data + b" "
            with self.assertRaises(RuntimeError):
                guard.download_evidence_asset(asset, digest)

    @patch.object(guard.urllib.request, "build_opener")
    def test_redirect_signed_allowlist_never_forwards_github_token(self, opener):
        data = json.dumps(self.receipt("a"*40)).encode()
        asset = {"id": 42, "size": len(data)}
        response = opener.return_value.open.return_value
        response.__enter__.return_value.status = 200
        response.__enter__.return_value.read.return_value = data
        for host in ("release-assets.githubusercontent.com", "evil.invalid"):
            redirect = guard.urllib.error.HTTPError("https://api.github.com/", 302, "", {"Location": f"https://{host}/github-production-release-asset-123/synthetic?sig=fake"}, None)
            opener.return_value.open.reset_mock()
            opener.return_value.open.side_effect = [redirect, response]
            with patch.dict(guard.os.environ, {"GH_TOKEN": "fixture"}):
                if host == "evil.invalid":
                    with self.assertRaises(RuntimeError):
                        guard.download_evidence_asset(asset, hashlib.sha256(data).hexdigest())
                    self.assertEqual(opener.return_value.open.call_count, 1)
                else:
                    guard.download_evidence_asset(asset, hashlib.sha256(data).hexdigest())
                    self.assertIsNone(opener.return_value.open.call_args.args[0].get_header("Authorization"))

    def test_exact_built_wheel_must_match_owner_tested_bytes(self):
        with tempfile.TemporaryDirectory() as t:
            folder = pathlib.Path(t) / "python"
            folder.mkdir()
            wheel = folder / f"hookstride-{guard.VERSION}-py3-none-any.whl"
            wheel.write_bytes(b"fixture")
            digest = hashlib.sha256(b"fixture").hexdigest()
            guard.validate_witness_wheel(t, digest)
            wheel.write_bytes(b"replacement")
            with self.assertRaises(RuntimeError):
                guard.validate_witness_wheel(t, digest)


class WorkflowReleaseGates(unittest.TestCase):
    def test_workflow_only_manual_and_scoped(self):
        workflow = (path.parents[1] / ".github/workflows/sdk-release.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("\n  push:", workflow)
        self.assertNotIn("\n  pull_request:", workflow)
        self.assertEqual(workflow.count("default: false"), 3)
        self.assertEqual(workflow.count("id-token: write"), 2)
        self.assertIn("name: sdk-pypi", workflow)
        self.assertIn("name: sdk-npm", workflow)
        self.assertIn("uv publish --trusted-publishing always --no-config", workflow)
        self.assertIn("UV_HTTP_RETRIES: '0'", workflow)
        self.assertIn("--fetch-retries=0 --ignore-scripts", workflow)
        self.assertIn("npm stage publish ", workflow)
        self.assertNotIn("npm publish ", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("git push", workflow)
        self.assertNotIn("DISCORD", workflow)
        self.assertGreaterEqual(workflow.count("verify_priority_artifacts.py verify"), 3)


class FirstStableDateTests(unittest.TestCase):
    def test_date_fences_actual_first_registry_writes_not_read_only_builds(self):
        import datetime as dt
        before = dt.datetime(2026, 12, 31, 23, 59, 59, tzinfo=dt.timezone.utc)
        after = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
        for action, flags in (
            ("publish-python", {}), ("stage-npm", {}),
            ("preflight", {"publish_python": True}),
            ("preflight", {"stage_npm": True}),
        ):
            with self.subTest(action=action, flags=flags):
                with self.assertRaises(RuntimeError):
                    guard.require_registry_write_date(action, now=before, **flags)
                guard.require_registry_write_date(action, now=after, **flags)
        for action in ("preflight", "verify-go", "npm-first-check"):
            guard.require_registry_write_date(action, now=before)
        with patch.object(guard, "VERSION", "0.3.0"):
            guard.require_registry_write_date("publish-python", now=before)

    def test_early_exceptions_bind_single_registry_and_never_aggregate_or_wrong_version(self):
        import datetime as dt
        before = dt.datetime(2026, 12, 31, 23, 59, 59, tzinfo=dt.timezone.utc)
        after = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
        for registry, action, flags in (
            ("python", "publish-python", {"publish_python": True}),
            ("npm", "stage-npm", {"stage_npm": True}),
            ("go", "verify-go", {"verify_go": True}),
        ):
            tag = guard.PRIORITY_RELEASE_TAGS[registry]
            guard.require_registry_write_date(action, release_tag=tag, now=before)
            guard.require_registry_write_date("preflight", release_tag=tag, now=before, **flags)
            guard.require_registry_write_date("preflight", release_tag=tag, now=before)
            for other in set(guard.PRIORITY_RELEASE_TAGS) - {registry}:
                wrong = guard.PRIORITY_RELEASE_TAGS[other]
                for now in (before, after):
                    with self.assertRaises(RuntimeError):
                        guard.require_registry_write_date(action, release_tag=wrong, now=now)
            for wrong in (guard.RELEASE_TAG, guard.RUBY_RELEASE_TAG, guard.GO_TAG):
                with self.assertRaises(RuntimeError):
                    guard.require_registry_write_date("preflight", release_tag=wrong, now=before, **flags)
        with self.assertRaises(RuntimeError):
            guard.require_registry_write_date("preflight", release_tag=guard.RELEASE_TAG, now=before)
        with self.assertRaises(RuntimeError):
            guard.require_registry_write_date("preflight", release_tag=guard.PRIORITY_RELEASE_TAGS["python"],
                                              publish_python=True, stage_npm=True, now=before)
        guard.require_registry_write_date("preflight", release_tag=guard.RELEASE_TAG,
                                         publish_python=True, stage_npm=True, now=after)


if __name__ == "__main__":
    unittest.main()
