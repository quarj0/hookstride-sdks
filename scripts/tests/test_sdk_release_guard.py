import importlib.util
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

    @patch.object(guard.urllib.request, "build_opener")
    def test_live_v2_health_requires_canonical_go_marker_and_exact_v2_receipt(self, opener):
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

    @patch.object(guard, "get_json")
    def test_evidence_pins_exact_main_success_and_all_jobs(self, get_json):
        sha = "a"*40
        release = {"body": f"Hookstride-Production-API-Version: v2\nHookstride-SDK-Default-API-Version: v2\nHookstride-Release-Evidence: {sha} 123 {'b'*64}",
                   "assets": [{"name": "live-acceptance-evidence.json", "state": "uploaded", "digest": "sha256:" + "b"*64, "size": 500}]}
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


if __name__ == "__main__":
    unittest.main()
