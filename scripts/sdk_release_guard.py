"""Fail-closed owner/registry/environment gates for the priority stable SDK release."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from urllib.parse import urlsplit

REPO = "quarj0/hookstride-sdks"
REPO_URL = "https://github.com/" + REPO
VERSION = "0.2.0"
RELEASE_TAG = "sdk-v" + VERSION
# Separately owner-authorized first RubyGems package only. Not a priority release tag.
RUBY_RELEASE_TAG = "ruby-v0.2.0"
PRIORITY_RELEASE_TAGS = {"python": "python-v0.2.0", "npm": "npm-v0.2.0", "go": "go-v0.2.0"}
PRIORITY_RELEASE_MARKERS = {"python": "pypi", "npm": "npm", "go": "go"}
GO_MODULE = "github.com/" + REPO + "/sdk/go"
GO_TAG = "sdk/go/v" + VERSION
GITHUB = "https://api.github.com/repos/" + REPO
ENVIRONMENTS = {"python": "sdk-pypi", "npm": "sdk-npm"}
FIRST_STABLE_RELEASE_DATE = dt.date(2027, 1, 1)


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


def valid_sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None


def live_ref_commit(ref):
    # Fixed refs, live GitHub API; peel annotated tags with a bounded traversal.
    refs = ("heads/main", "tags/" + RELEASE_TAG, "tags/" + GO_TAG, "tags/" + RUBY_RELEASE_TAG,
            *("tags/" + tag for tag in PRIORITY_RELEASE_TAGS.values()))
    require(ref in refs, "Unexpected release ref.")
    value = get_json(GITHUB + "/git/ref/" + ref, github=True)
    require(value.get("ref") == "refs/" + ref, "Remote release ref mismatch.")
    obj = value.get("object", {})
    seen = set()
    for _ in range(8):
        sha = obj.get("sha")
        require(valid_sha(sha) and sha not in seen, "Invalid or cyclic release ref.")
        if obj.get("type") == "commit":
            return sha
        require(obj.get("type") == "tag" and ref.startswith("tags/"), "Non-commit release ref.")
        seen.add(sha)
        tag = get_json(GITHUB + "/git/tags/" + sha, github=True)
        require(tag.get("sha") == sha, "Annotated tag identity mismatch.")
        obj = tag.get("object", {})
    raise RuntimeError("Release tag nesting exceeds limit.")


VALIDATION_JOBS = {"cpp", "go", "java (21)", "java (25)", "node (22)", "node (24)",
                   "php", "python (3.11)", "python (3.14)", "ruby", "rust",
                   "Validate stable priority SDK artifacts (no publication)"}


def download_evidence_asset(asset, digest):
    asset_id = asset.get("id")
    require(type(asset_id) is int and asset_id > 0, "Invalid evidence asset identity.")
    url = GITHUB + "/releases/assets/" + str(asset_id)
    opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "Accept": "application/octet-stream", "User-Agent": "Hookstride-SDK-release-preflight",
    })
    try:
        response = opener.open(request, timeout=20)
    except urllib.error.HTTPError as exc:
        if exc.code != 302:
            raise RuntimeError("Unable to download approved evidence asset.") from None
        redirect = urlsplit(exc.headers.get("Location", ""))
        # GitHub's signed asset URL must never receive the GitHub token.
        require(redirect.scheme == "https" and redirect.netloc == "release-assets.githubusercontent.com"
                and redirect.path.startswith("/github-production-release-asset-") and not redirect.fragment,
                "Untrusted evidence download redirect.")
        try:
            response = opener.open(urllib.request.Request(redirect.geturl(), headers={"Accept": "application/octet-stream"}), timeout=20)
        except urllib.error.URLError:
            raise RuntimeError("Unable to download approved evidence asset.") from None
    except urllib.error.URLError:
        raise RuntimeError("Unable to download approved evidence asset.") from None
    with response as response:
        require(response.status == 200, "Evidence asset download failed.")
        data = response.read(65537)
    require(len(data) == asset["size"] <= 65536 and hashlib.sha256(data).hexdigest() == digest,
            "Evidence asset bytes differ from the immutable approved digest.")
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise RuntimeError("Invalid evidence asset JSON.") from None


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None and value != "0"*64


def valid_timestamp(value):
    try:
        return isinstance(value, str) and len(value) <= 40 and dt.datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def validate_receipt_content(value, sha, run_id):
    fields = {"schema", "sdk_commit", "sdk_version", "sdk_wheel_sha256", "sdk_validation_run",
              "owner_validation_run", "generated_at", "results", "no_automatic_retries", "no_replay",
              "production_api_version", "sdk_default_production_api_version", "production_witness_matches_sdk_default",
              "production_default_invocation"}
    require(type(value) is dict and set(value) == fields, "Unexpected live receipt fields.")
    require(value["schema"] == "hookstride-sdk-live-acceptance-v2" and value["sdk_commit"] == sha and
            value["sdk_version"] == VERSION and valid_digest(value["sdk_wheel_sha256"]) and
            type(value["sdk_validation_run"]) is int and str(value["sdk_validation_run"]) == run_id and
            type(value["owner_validation_run"]) is int and value["owner_validation_run"] > 0 and
            value["production_api_version"] == value["sdk_default_production_api_version"] == "v2" and
            value["production_witness_matches_sdk_default"] is True and value["production_default_invocation"] is True and
            value["no_automatic_retries"] is True and value["no_replay"] is True and valid_timestamp(value["generated_at"]),
            "Receipt must prove the exact v2-default SDK release, not an explicit compatibility witness.")
    origins = {"production": "https://api.hookstride.com", "development": "https://api-dev.hookstride.com"}
    states = {"pending", "delivering", "delivered", "failed"}
    fields = {"environment", "api_origin", "api_version", "initial_http_status", "duplicate_http_status",
              "initial_state", "duplicate_state", "same_event_id", "same_idempotency_key_and_data",
              "event_id_sha256", "https_posts_observed", "tls_protocols", "started_at", "finished_at", "signed_receiver_proof"}
    require(type(value["results"]) is list and len(value["results"]) == 2, "Expected both environment results.")
    seen = set()
    for item in value["results"]:
        require(type(item) is dict and set(item) == fields, "Unexpected acceptance result fields.")
        env = item["environment"]
        require(type(env) is str and env in origins and env not in seen, "Invalid or duplicate environment evidence.")
        seen.add(env)
        require(item["api_origin"] == origins[env] and item["api_version"] == "v2" and
                type(item["initial_http_status"]) is int and item["initial_http_status"] == 201 and
                type(item["duplicate_http_status"]) is int and item["duplicate_http_status"] == 200 and
                type(item["initial_state"]) is str and item["initial_state"] in states and
                type(item["duplicate_state"]) is str and item["duplicate_state"] in states and
                item["same_event_id"] is True and item["same_idempotency_key_and_data"] is True and
                valid_digest(item["event_id_sha256"]) and
                type(item["https_posts_observed"]) is int and item["https_posts_observed"] == 2 and
                type(item["tls_protocols"]) is list and 1 <= len(item["tls_protocols"]) <= 2 and
                all(p in ("TLSv1.2", "TLSv1.3") for p in item["tls_protocols"]) and
                valid_timestamp(item["started_at"]) and valid_timestamp(item["finished_at"]) and
                dt.datetime.fromisoformat(item["started_at"]) <= dt.datetime.fromisoformat(item["finished_at"]),
                "Invalid exact acceptance result.")
        proof = item["signed_receiver_proof"]
        require(proof is None or (type(proof) is dict and
                set(proof) == {"verified", "verified_at", "same_event_and_synthetic_payload"} and
                proof["verified"] is True and valid_timestamp(proof["verified_at"]) and
                proof["same_event_and_synthetic_payload"] is True), "Invalid receiver proof.")
    return value["sdk_wheel_sha256"]


def validate_witness_wheel(artifact_dir, expected_digest):
    wheel = pathlib.Path(artifact_dir) / "python" / f"hookstride-{VERSION}-py3-none-any.whl"
    require(wheel.is_file() and not wheel.is_symlink() and wheel.stat().st_size <= 1024 * 1024,
            "Exact tested wheel is missing or invalid.")
    require(hashlib.sha256(wheel.read_bytes()).hexdigest() == expected_digest,
            "The release wheel differs from the owner-tested immutable wheel.")


def validate_release_evidence(release, sha):
    # Explicit owner attestation is not a substitute for inspecting live evidence.
    # The immutable release body binds the reviewed commit, successful hosted run
    # and sanitized external evidence digest without storing credentials.
    body = release.get("body") or ""
    for field in ("Hookstride-Production-API-Version", "Hookstride-SDK-Default-API-Version"):
        require(re.findall(r"^" + field + r": (.*)$", body, re.MULTILINE) == ["v2"],
                "Owner must attest production and SDK default API v2 for the exact new receipt.")
    records = re.findall(r"^Hookstride-Release-Evidence: ([0-9a-f]{40}) ([0-9]+) ([0-9a-f]{64})$",
                         body, re.MULTILINE)
    require(len(records) == 1 and records[0][0] == sha, "Missing exact owner-approved release evidence.")
    _, run_id, live_receipt_digest = records[0]
    require(live_receipt_digest != "0" * 64, "Invalid live acceptance evidence digest.")
    evidence_assets = [asset for asset in release.get("assets", [])
                       if asset.get("name") == "live-acceptance-evidence.json"]
    require(len(evidence_assets) == 1 and evidence_assets[0].get("state") == "uploaded" and
            evidence_assets[0].get("digest") == "sha256:" + live_receipt_digest and
            isinstance(evidence_assets[0].get("size"), int) and 0 < evidence_assets[0]["size"] <= 65536,
            "Immutable release is missing the exact approved sanitized live evidence asset.")
    receipt = download_evidence_asset(evidence_assets[0], live_receipt_digest)
    wheel_digest = validate_receipt_content(receipt, sha, run_id)
    run = get_json(GITHUB + "/actions/runs/" + run_id, github=True)
    require(run.get("head_sha") == sha and run.get("head_branch") == "main" and
            run.get("path") == ".github/workflows/sdk-validation.yml" and
            run.get("event") in ("push", "workflow_dispatch") and run.get("status") == "completed" and
            run.get("conclusion") == "success" and run.get("repository", {}).get("full_name") == REPO,
            "Evidence does not reference successful exact-main SDK validation.")
    jobs = get_json(GITHUB + "/actions/runs/" + run_id + "/jobs?per_page=100&filter=latest", github=True)
    items = jobs.get("jobs", [])
    require(jobs.get("total_count") == len(items) == len(VALIDATION_JOBS) and
            {item.get("name") for item in items} == VALIDATION_JOBS and
            all(item.get("status") == "completed" and item.get("conclusion") == "success" for item in items),
            "Exact all-language validation jobs are incomplete or unsuccessful.")
    print("Owner-attested live acceptance evidence digest", live_receipt_digest, "validation run", run_id)
    return wheel_digest


def validate_live_v2_health():
    # Fixed public read-only readiness, no credentials, redirects or fallback.
    # Never called by untagged CI builds or the validation-only dispatch.
    for origin in ("https://api.hookstride.com", "https://api-dev.hookstride.com"):
        url = origin + "/api/v2/health/"
        request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Hookstride-SDK-release-preflight", "Cache-Control": "no-cache"})
        try:
            with urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({})).open(request, timeout=15) as response:
                require(response.status == 200 and response.geturl() == url, "Canonical API v2 readiness is not verified.")
                raw = response.read(8193)
                require(len(raw) <= 8192, "Canonical API v2 readiness receipt is invalid.")
                body = json.loads(raw)
                marker = response.headers.get("X-Hookstride-Data-Plane")
                # Phase 1 removes the external implementation header; phase 2
                # removes the runtime field after compatible clients ship.
                # Only fixed canonical TLS origins are contacted in either phase.
                require(body in ({"status": "ok", "runtime": "go", "api_version": "v2"},
                                 {"status": "ok", "api_version": "v2"}) and marker in (None, "go"),
                        "Canonical API v2 readiness receipt is invalid.")
        except (urllib.error.URLError, ValueError, RecursionError):
            raise RuntimeError("Canonical production/development API v2 readiness is not verified.") from None


def validate_release_tag(tag, sha):
    require(tag == RELEASE_TAG, "Expected exact stable SDK release tag.")
    return _validate_immutable_release(tag, sha)


def validate_ruby_release_tag(tag, sha):
    # Dedicated fixed release identity cannot authorize Python/npm/Go or other SDK versions.
    require(VERSION == "0.2.0" and tag == RUBY_RELEASE_TAG,
            "Expected exact Ruby-only 0.2.0 release tag.")
    return _validate_immutable_release(tag, sha, registry="rubygems")


def validate_priority_release_tag(tag, sha, requested):
    if tag == RELEASE_TAG:
        return validate_release_tag(tag, sha)
    registry = priority_release_registry(tag)
    require(registry is not None and (not requested or requested == {registry}),
            "Registry-specific stable tag must authorize exactly its own registry.")
    return _validate_immutable_release(tag, sha, registry=PRIORITY_RELEASE_MARKERS[registry])


def priority_release_registry(tag):
    if VERSION != "0.2.0":
        return None
    return next((registry for registry, value in PRIORITY_RELEASE_TAGS.items() if tag == value), None)


def _validate_immutable_release(tag, sha, *, registry=None):
    require(git("rev-parse", "--verify", "refs/tags/" + tag + "^{commit}") == sha,
            "Stable release tag must target exact dispatch main commit.")
    require(live_ref_commit("tags/" + tag) == sha and live_ref_commit("heads/main") == sha,
            "Live release tag or main no longer matches the reviewed dispatch commit.")
    release = get_json(GITHUB + "/releases/tags/" + tag, github=True)
    require(release.get("tag_name") == tag and release.get("draft") is False and
            release.get("prerelease") is False and release.get("immutable") is True and
            release.get("published_at") and release.get("author", {}).get("login") == "quarj0",
            "A published immutable stable GitHub release is required.")
    if registry is not None:
        require(re.findall(r"^Hookstride-Release-Registry: (.*)$", release.get("body") or "", re.MULTILINE) == [registry],
                "Explicit immutable single-registry release designation required.")
    wheel_digest = validate_release_evidence(release, sha)
    validate_live_v2_health()
    return wheel_digest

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
    require(git("rev-parse", "--verify", "refs/tags/" + GO_TAG + "^{commit}") == sha and
            live_ref_commit("tags/" + GO_TAG) == sha,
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


def requested_registries(action, *, publish_python=False, stage_npm=False, verify_go=False):
    result = set()
    if publish_python or action == "publish-python":
        result.add("python")
    if stage_npm or action == "stage-npm":
        result.add("npm")
    if verify_go or action == "verify-go":
        result.add("go")
    return result


def require_registry_write_date(action, *, publish_python=False, stage_npm=False,
                                verify_go=False, release_tag="", now=None):
    """Before Jan 1, only an explicitly designated first single-registry tag is eligible.

    Scope is validated again against the actual immutable owner release and live evidence.
    Empty validation-only dispatches and untagged public read-only checks remain available.
    Future stable versions are not constrained by this one-time release date.
    """
    requested = requested_registries(action, publish_python=publish_python,
                                     stage_npm=stage_npm, verify_go=verify_go)
    registry = priority_release_registry(release_tag)
    if registry is not None:
        require(not requested or requested == {registry},
                "Registry-specific stable tag must authorize exactly its own registry.")
        return
    write_requested = bool(requested & {"python", "npm"})
    if VERSION == "0.2.0" and (write_requested or release_tag):
        current = dt.datetime.now(dt.timezone.utc) if now is None else now
        require(current.astimezone(dt.timezone.utc).date() >= FIRST_STABLE_RELEASE_DATE,
                "Aggregate SDK release remains unavailable before January 1, 2027 UTC; use a verified single-registry release.")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["preflight", "publish-python", "stage-npm", "verify-go", "npm-first-check"])
    parser.add_argument("--release-tag", default="")
    parser.add_argument("--artifact-dir")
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
    requested = requested_registries(args.action, publish_python=args.publish_python,
                                    stage_npm=args.stage_npm, verify_go=args.verify_go)
    require_registry_write_date(args.action, publish_python=args.publish_python, stage_npm=args.stage_npm,
                                verify_go=args.verify_go, release_tag=args.release_tag)
    sha = owner_context()
    mutation = args.publish_python or args.stage_npm or args.verify_go or args.action != "preflight"
    if mutation:
        require(os.environ.get("GITHUB_RUN_ATTEMPT") == "1",
                "Use a new owner dispatch for a release, not a reused run approval.")
    if args.release_tag or mutation:
        wheel_digest = validate_priority_release_tag(args.release_tag, sha, requested)
        if args.action in ("publish-python", "stage-npm"):
            require(args.artifact_dir, "Verified local artifact directory required.")
        if args.artifact_dir:
            validate_witness_wheel(args.artifact_dir, wheel_digest)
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
