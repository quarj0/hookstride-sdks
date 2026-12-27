"""Only owner-controlled exact artifact publication via protected native environment."""
import argparse
import hashlib
import os
import pathlib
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
    attempt = run.get("run_attempt")
    guard.require(type(attempt) is int and attempt > 0, "Exact reviewed attempt is required")
    data = guard.get_json(url + "/artifacts?per_page=100", github=True)
    name = "hookstride-ruby-candidate-" + run_id + "-" + str(attempt)
    artifacts = [a for a in data.get("artifacts", []) if a.get("name") == name]
    guard.require(len(artifacts) == 1, "Exact reviewed validation artifact missing or ambiguous")
    artifact = artifacts[0]
    identity = artifact.get("workflow_run") or {}
    digest = artifact.get("digest", "")
    guard.require(type(artifact.get("id")) is int and artifact["id"] > 0 and
                  artifact.get("expired") is False and type(artifact.get("size_in_bytes")) is int and
                  0 < artifact["size_in_bytes"] <= 3*1024*1024 and
                  identity.get("id") == int(run_id) and identity.get("head_sha") == sha and
                  isinstance(digest, str) and digest.startswith("sha256:") and
                  guard.valid_digest(digest.removeprefix("sha256:")),
                  "Invalid exact reviewed validation artifact identity")
    return artifact["id"]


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
    args = parser.parse_args()
    sha = guard.owner_context()
    guard.require(os.environ.get("GITHUB_RUN_ATTEMPT") == "1", "Fresh owner dispatch required")
    guard.require(guard.valid_digest(args.digest), "Owner-approved exact gem SHA256 required")
    guard.validate_release_tag(args.release_tag, sha)
    artifact_id = check_validation(args.validation_run, sha)
    check_environment(args.operation == "publish")
    check_new_registry_name()
    if args.operation == "publish":
        guard.require(args.reviewed_artifact_dir is not None, "Reviewed validation artifact bytes required")
        verify_reviewed_artifact(args.reviewed_artifact_dir, args.digest)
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
    print("Verified exact owner-controlled RubyGems first-publisher gate at", sha)


if __name__ == "__main__":
    main()
