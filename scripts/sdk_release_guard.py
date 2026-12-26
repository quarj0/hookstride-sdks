"""Fail-closed owner/registry/environment gates for the priority stable SDK release."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import tempfile
import urllib.error
import urllib.request

REPO = "quarj0/hookstride-sdks"
REPO_URL = "https://github.com/" + REPO
VERSION = "0.2.0"
RELEASE_TAG = "sdk-v" + VERSION
GO_MODULE = "github.com/" + REPO + "/sdk/go"
GO_TAG = "sdk/go/v" + VERSION
GITHUB = "https://api.github.com/repos/" + REPO
ENVIRONMENTS = {"python": "sdk-pypi", "npm": "sdk-npm"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def require(value, message):
    if not value:
        raise RuntimeError(message)


def get_json(url, *, github=False, not_found=False):
    headers = {"Accept": "application/json", "User-Agent": "Hookstride-SDK-release-preflight"}
    if github:
        require(url.startswith(GITHUB + "/"), "Invalid GitHub API destination.")
        headers["Accept"] = "application/vnd.github+json"
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=25) as response:
            require(response.status == 200 and response.geturl() == url, "Unexpected registry/API response.")
            body = response.read(2 * 1024 * 1024 + 1)
            require(len(body) <= 2 * 1024 * 1024, "Oversized registry/API metadata.")
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        if not_found and exc.code == 404:
            return None
        raise RuntimeError(f"Registry/API gate failed (HTTP {exc.code}).") from None


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def owner_context():
    require(os.environ.get("GITHUB_REPOSITORY") == REPO, "Wrong release repository.")
    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch", "Owner dispatch required.")
    require(os.environ.get("GITHUB_REF") == "refs/heads/main", "Release must run on main.")
    require(os.environ.get("GITHUB_ACTOR") == "quarj0" and
            os.environ.get("GITHUB_TRIGGERING_ACTOR") == "quarj0", "Repository owner dispatch required.")
    sha = git("rev-parse", "HEAD")
    require(sha == os.environ.get("GITHUB_SHA"), "Checkout does not match exact dispatch commit.")
    return sha


def validate_release_tag(tag, sha):
    require(tag == RELEASE_TAG, "Expected exact stable SDK release tag.")
    require(git("rev-parse", "--verify", "refs/tags/" + tag + "^{commit}") == sha,
            "Stable release tag must target exact dispatch main commit.")
    subprocess.run(["git", "merge-base", "--is-ancestor", sha, "origin/main"], check=True)
    release = get_json(GITHUB + "/releases/tags/" + tag, github=True)
    require(release.get("tag_name") == tag and release.get("draft") is False and
            release.get("prerelease") is False and release.get("published_at") and
            release.get("author", {}).get("login") == "quarj0",
            "A published stable GitHub release is required.")


def validate_environment_config(data, branches):
    require(any(rule.get("type") == "required_reviewers" and rule.get("reviewers")
                for rule in data.get("protection_rules", [])), "Required native release reviewers are missing.")
    require((data.get("deployment_branch_policy") or {}).get("custom_branch_policies") is True,
            "Release environment must restrict deployment to main.")
    policies = branches.get("branch_policies", [])
    require(len(policies) == 1 and policies[0].get("name") == "main" and
            policies[0].get("type", "branch") == "branch", "Release environment must permit only main.")


def validate_environment_approval(approvals, environment_id, name):
    matching = [
        approval for approval in approvals
        if any(item.get("id") == environment_id and item.get("name") == name
               for item in approval.get("environments", []))
    ]
    require(matching and all(a.get("state") == "approved" for a in matching) and
            any(a.get("user", {}).get("login") for a in matching),
            "No explicit native approval is recorded for the current release environment.")


def check_environment(registry, *, require_approval=False):
    name = ENVIRONMENTS[registry]
    data = get_json(GITHUB + "/environments/" + name, github=True)
    require(data.get("name") == name, "Unexpected release environment.")
    branches = get_json(GITHUB + "/environments/" + name + "/deployment-branch-policies", github=True)
    validate_environment_config(data, branches)
    if require_approval:
        run_id = os.environ.get("GITHUB_RUN_ID", "")
        require(run_id.isdigit() and isinstance(data.get("id"), int), "Missing release approval identity.")
        reviews = get_json(GITHUB + "/actions/runs/" + run_id + "/approvals", github=True)
        validate_environment_approval(reviews, data["id"], name)


def check_python_project(data):
    # A new project is possible using a pending trusted publisher. Never
    # treat HTTP404 as ownership; PyPI still validates the OIDC publisher.
    if data is None:
        return
    info = data.get("info", {})
    require(info.get("name") == "hookstride" and
            (info.get("project_urls") or {}).get("Repository") == REPO_URL,
            "Existing PyPI name is not verified as this SDK repository.")
    require(VERSION not in data.get("releases", {}), "PyPI release version already exists.")


def check_npm_project(data, *, first=False):
    if first:
        require(data is None, "npm name already exists; verify ownership before any action.")
        return
    require(data is not None, "First npm publication requires owner-controlled staged approval.")
    require(data.get("name") == "hookstride" and
            (data.get("repository") or {}).get("url") in (REPO_URL, "git+" + REPO_URL + ".git"),
            "Existing npm name is not verified as this SDK repository.")
    require(VERSION not in data.get("versions", {}), "npm release version already exists.")


def check_registry(registry, *, first=False):
    if registry == "python":
        check_python_project(get_json("https://pypi.org/pypi/hookstride/json", not_found=True))
    elif registry == "npm":
        check_npm_project(get_json("https://registry.npmjs.org/hookstride", not_found=True), first=first)
    else:
        raise RuntimeError("Unknown SDK release registry.")


def verify_go(sha):
    # Creating the module tag publishes Go source. This is deliberately
    # read-only and only verifies a tag that the owner has already created.
    require(git("rev-parse", "--verify", "refs/tags/" + GO_TAG + "^{commit}") == sha,
            "Go release tag is absent or does not point to the exact reviewed commit.")
    root = pathlib.Path(git("rev-parse", "--show-toplevel"))
    env = dict(os.environ, GOPROXY="https://proxy.golang.org", GOSUMDB="sum.golang.org",
               GOPRIVATE="", GONOPROXY="", GONOSUMDB="", GOTOOLCHAIN="local")
    with tempfile.TemporaryDirectory() as tmp:
        data = json.loads(subprocess.check_output(["go", "mod", "download", "-json", GO_MODULE + "@v" + VERSION],
                                                  cwd=tmp, env=env, text=True))
        require(data.get("Path") == GO_MODULE and data.get("Version") == "v" + VERSION and
                data.get("Sum") and data.get("GoModSum") and not data.get("Error"),
                "Go module proxy/checksum validation failed.")
        pkg = pathlib.Path(data["Dir"])
        expected = set(git("ls-files", "sdk/go").splitlines())
        require(expected and all(path.startswith("sdk/go/") for path in expected), "Unexpected SDK source.")
        expected_rel = {path.removeprefix("sdk/go/") for path in expected}
        actual_rel = {path.relative_to(pkg).as_posix() for path in pkg.rglob("*") if path.is_file()}
        require(actual_rel == expected_rel, "Published Go module file inventory mismatch.")
        for name in expected_rel:
            require((pkg / name).read_bytes() == (root / "sdk/go" / name).read_bytes(),
                    "Published Go module source differs from reviewed tag.")
        print("Verified exact public Go module", data["Version"], data["Sum"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["preflight", "publish-python", "stage-npm", "verify-go", "npm-first-check"])
    parser.add_argument("--release-tag", default="")
    parser.add_argument("--publish-python", action="store_true")
    parser.add_argument("--stage-npm", action="store_true")
    parser.add_argument("--verify-go", action="store_true")
    args = parser.parse_args()
    if args.action == "npm-first-check":
        # Read-only namespace check for owner before a separately approved
        # first npm stage; no login, token or registry mutation.
        check_registry("npm", first=True)
        print("npm name is not currently registered; ownership is still unverified.")
        return
    sha = owner_context()
    mutation = args.publish_python or args.stage_npm or args.verify_go or args.action != "preflight"
    if mutation:
        require(os.environ.get("GITHUB_RUN_ATTEMPT") == "1",
                "Use a new owner dispatch for a release, not a reused run approval.")
    if args.release_tag or mutation:
        validate_release_tag(args.release_tag, sha)
    if args.publish_python or args.action == "publish-python":
        check_environment("python", require_approval=args.action == "publish-python")
        check_registry("python")
    if args.stage_npm or args.action == "stage-npm":
        check_environment("npm", require_approval=args.action == "stage-npm")
        check_registry("npm")
    if args.action == "verify-go":
        verify_go(sha)
    print("Release preflight verified for", sha, "action", args.action)


if __name__ == "__main__":
    main()
