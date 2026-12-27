"""Only owner-controlled exact artifact publication via protected native environment."""
import argparse
import datetime as dt
import hashlib
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import sdk_release_guard as guard


ENVIRONMENT = "sdk-rubygems"
WORKFLOW = ".github/workflows/sdk-secondary-registry-validation.yml"
JOBS = {"PHP Composer archive and installed consumer", "Ruby stable gem and installed consumer",
        "C++ vcpkg port and installed consumer"}


def check_environment(approved):
    base = guard.GITHUB + "/environments/" + ENVIRONMENT
    data = guard.get_json(base, github=True)
    guard.require(data.get("name") == ENVIRONMENT, "Wrong publishing environment")
    guard.validate_environment_config(data, guard.get_json(base + "/deployment-branch-policies", github=True))
    if approved:
        run = os.environ.get("GITHUB_RUN_ID", "")
        guard.require(run.isdigit() and type(data.get("id")) is int, "Missing native approval identity")
        approvals = guard.get_json(guard.GITHUB + "/actions/runs/" + run + "/approvals", github=True)
        guard.validate_environment_approval(approvals, data["id"], ENVIRONMENT)


def check_validation(run_id, sha):
    guard.require(run_id.isdigit() and int(run_id) > 0, "Exact secondary validation run ID required")
    url = guard.GITHUB + "/actions/runs/" + run_id
    run = guard.get_json(url, github=True)
    guard.require(run.get("head_sha") == sha and run.get("head_branch") == "main" and
                  run.get("path") == WORKFLOW and run.get("event") in {"push", "workflow_dispatch"} and
                  run.get("status") == "completed" and run.get("conclusion") == "success" and
                  run.get("repository", {}).get("full_name") == guard.REPO,
                  "Secondary validation is not successful exact-main evidence")
    jobs = guard.get_json(url + "/jobs?per_page=100&filter=latest", github=True)
    items = jobs.get("jobs", [])
    guard.require(jobs.get("total_count") == len(items) == len(JOBS) and
                  {item.get("name") for item in items} == JOBS and
                  all(item.get("status") == "completed" and item.get("conclusion") == "success"
                      for item in items), "Secondary packaging checks incomplete")
    return find_artifact(run, run_id, sha, "hookstride-ruby-candidate", 3*1024*1024)


def find_artifact(run, run_id, sha, prefix, max_size):
    attempt = run.get("run_attempt")
    guard.require(type(attempt) is int and attempt > 0, "Exact reviewed attempt is required")
    url = guard.GITHUB + "/actions/runs/" + run_id
    data = guard.get_json(url + "/artifacts?per_page=100", github=True)
    name = prefix + "-" + run_id + "-" + str(attempt)
    items = data.get("artifacts", [])
    guard.require(data.get("total_count") == len(items) <= 100, "Incomplete native artifact inventory")
    artifacts = [a for a in items if a.get("name") == name]
    guard.require(len(artifacts) == 1, "Exact reviewed validation artifact missing or ambiguous")
    artifact = artifacts[0]
    identity = artifact.get("workflow_run") or {}
    digest = artifact.get("digest", "")
    guard.require(type(artifact.get("id")) is int and artifact["id"] > 0 and
                  artifact.get("expired") is False and type(artifact.get("size_in_bytes")) is int and
                  0 < artifact["size_in_bytes"] <= max_size and
                  identity.get("id") == int(run_id) and identity.get("head_sha") == sha and
                  isinstance(digest, str) and digest.startswith("sha256:") and
                  guard.valid_digest(digest.removeprefix("sha256:")),
                  "Invalid exact reviewed validation artifact identity")
    return artifact["id"]


def check_owner_witness(sha, tag, expected_wheel_digest):
    # Shared guard already fully validates the immutable release/evidence/live
    # acceptance. Re-open only that exact evidence to locate its owner test artifact.
    release = guard.get_json(guard.GITHUB + "/releases/tags/" + tag, github=True)
    guard.require(release.get("tag_name") == tag and release.get("immutable") is True and
                  release.get("draft") is False and release.get("author", {}).get("login") == "quarj0",
                  "Owner-approved immutable release required")
    records = re.findall(r"^Hookstride-Release-Evidence: ([0-9a-f]{40}) ([0-9]+) ([0-9a-f]{64})$",
                         release.get("body") or "", re.MULTILINE)
    guard.require(len(records) == 1 and records[0][0] == sha, "Exact common owner evidence required")
    _, validation_run, receipt_digest = records[0]
    assets = [a for a in release.get("assets", []) if a.get("name") == "live-acceptance-evidence.json"]
    guard.require(len(assets) == 1 and assets[0].get("state") == "uploaded" and
                  assets[0].get("digest") == "sha256:" + receipt_digest and
                  type(assets[0].get("size")) is int and 0 < assets[0]["size"] <= 65536,
                  "Exact owner evidence asset required")
    receipt = guard.download_evidence_asset(assets[0], receipt_digest)
    guard.require(guard.validate_receipt_content(receipt, sha, validation_run) == expected_wheel_digest,
                  "Owner wheel witness changed")
    owner_run_id = str(receipt["owner_validation_run"])
    url = guard.GITHUB + "/actions/runs/" + owner_run_id
    run = guard.get_json(url, github=True)
    guard.require(run.get("head_sha") == sha and run.get("head_branch") == "main" and
                  run.get("path") == ".github/workflows/sdk-release.yml" and run.get("event") == "workflow_dispatch" and
                  run.get("actor", {}).get("login") == "quarj0" and
                  run.get("triggering_actor", {}).get("login") == "quarj0" and
                  run.get("status") == "completed" and run.get("conclusion") == "success" and
                  run.get("repository", {}).get("full_name") == guard.REPO,
                  "Exact owner-dispatched priority validation build required")
    jobs = guard.get_json(url + "/jobs?per_page=100&filter=latest", github=True)
    items = jobs.get("jobs", [])
    build = [item for item in items if item.get("name") == "build"]
    required_jobs = {"build", "publish_python", "stage_npm", "verify_go"}
    guard.require(jobs.get("total_count") == len(items) == len(required_jobs) and
                  {item.get("name") for item in items} == required_jobs and len(build) == 1 and
                  build[0].get("status") == "completed" and build[0].get("conclusion") == "success" and
                  all(item.get("status") == "completed" and item.get("conclusion") == "skipped"
                      for item in items if item is not build[0]),
                  "Owner witness must reference a validation-only build")
    artifact_id = find_artifact(run, owner_run_id, sha, "sdk-release", 16*1024*1024)
    return owner_run_id, artifact_id


def verify_reviewed_artifact(directory, digest):
    guard.require(directory.is_dir() and not directory.is_symlink() and
                  {item.name for item in directory.iterdir()} == {"SHA256SUMS", "hookstride-0.2.0.gem"},
                  "Unexpected reviewed artifact files")
    gem = directory / "hookstride-0.2.0.gem"
    manifest = directory / "SHA256SUMS"
    guard.require(manifest.is_file() and not manifest.is_symlink() and manifest.stat().st_size <= 256 and
                  manifest.read_bytes() == (digest + "  hookstride-0.2.0.gem\n").encode("ascii") and
                  gem.is_file() and not gem.is_symlink() and 0 < gem.stat().st_size <= 2*1024*1024 and
                  hashlib.sha256(gem.read_bytes()).hexdigest() == digest,
                  "Owner-approved digest does not equal native reviewed validation artifact bytes")


def check_new_registry_name():
    data = guard.get_json("https://rubygems.org/api/v1/gems/hookstride.json", not_found=True)
    # First trusted publishing only; existing package must not be overwritten
    # or treated as ours based on matching display metadata.
    guard.require(data is None, "RubyGems name already exists; verify ownership separately")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["preflight", "publish"])
    parser.add_argument("--release-tag", required=True)
    parser.add_argument("--validation-run", required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--artifact", type=pathlib.Path)
    parser.add_argument("--reviewed-artifact-dir", type=pathlib.Path)
    parser.add_argument("--reviewed-artifact-id", type=int)
    parser.add_argument("--owner-artifact-dir", type=pathlib.Path)
    parser.add_argument("--owner-artifact-id", type=int)
    args = parser.parse_args()
    sha = guard.owner_context()
    guard.require(os.environ.get("GITHUB_RUN_ATTEMPT") == "1", "Fresh owner dispatch required")
    guard.require(dt.datetime.now(dt.timezone.utc).date() >= dt.date(2027, 1, 1),
                  "First stable SDK publication is not authorized before January 1, 2027 UTC")
    guard.require(guard.valid_digest(args.digest), "Owner-approved exact gem SHA256 required")
    wheel_digest = guard.validate_release_tag(args.release_tag, sha)
    owner_run_id, owner_artifact_id = check_owner_witness(sha, args.release_tag, wheel_digest)
    artifact_id = check_validation(args.validation_run, sha)
    check_environment(args.operation == "publish")
    check_new_registry_name()
    if args.operation == "publish":
        guard.require(args.reviewed_artifact_dir is not None and args.reviewed_artifact_id == artifact_id,
                      "Reviewed native artifact identity and bytes required")
        verify_reviewed_artifact(args.reviewed_artifact_dir, args.digest)
        guard.require(args.owner_artifact_dir is not None and args.owner_artifact_id == owner_artifact_id,
                      "Exact owner-tested priority artifact identity required")
        guard.validate_witness_wheel(args.owner_artifact_dir, wheel_digest)
        guard.require(args.artifact is not None and args.artifact.name == "hookstride-0.2.0.gem" and
                      args.artifact.is_file() and not args.artifact.is_symlink() and
                      args.artifact.stat().st_size <= 2*1024*1024 and
                      hashlib.sha256(args.artifact.read_bytes()).hexdigest() == args.digest,
                      "Artifact does not equal owner-approved reviewed gem")
        owner = os.environ.get("RUBYGEMS_OWNER_ID", "")
        guard.require(owner.isdigit() and 0 < int(owner) < 2**63, "Pending trusted publisher owner ID required")
    if args.operation == "preflight":
        output = os.environ.get("GITHUB_OUTPUT")
        guard.require(output, "Missing native artifact output binding")
        with open(output, "a", encoding="utf-8") as out:
            out.write(f"artifact_id={artifact_id}\n")
            out.write(f"owner_run_id={owner_run_id}\n")
            out.write(f"owner_artifact_id={owner_artifact_id}\n")
            out.write(f"wheel_digest={wheel_digest}\n")
    print("Verified exact owner-controlled RubyGems first-publisher gate at", sha)


if __name__ == "__main__":
    main()
