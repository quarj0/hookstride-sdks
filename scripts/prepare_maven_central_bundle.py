#!/usr/bin/env python3
"""Prepare a signed offline Central Portal bundle from reviewed Java artifacts."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

BASE = "hookstride-java-0.2.0"
ARTIFACTS = {BASE + x for x in (".pom", ".jar", "-sources.jar", "-javadoc.jar")}
LIMIT = 32 * 1024 * 1024
LAYOUT = "com/hookstride/hookstride-java/0.2.0/"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_bounded(path, limit=LIMIT):
    require(path.is_file() and not path.is_symlink(), f"Not a regular artifact: {path.name}")
    with path.open("rb") as file:
        value = file.read(limit + 1)
    require(len(value) <= limit, f"Artifact too large: {path.name}")
    return value


def verified_files(directory, expected_digest, source_sha):
    require(re.fullmatch(r"[0-9a-f]{64}", expected_digest), "Expected SHA256 required")
    require(re.fullmatch(r"[0-9a-f]{40}", source_sha), "Exact reviewed source SHA required")
    expected = ARTIFACTS | {"RELEASE.json", "SHA256SUMS"}
    require({p.name for p in directory.iterdir()} == expected, "Unexpected artifact set")
    manifest = read_bounded(directory / "SHA256SUMS", 4096)
    require(hashlib.sha256(manifest).hexdigest() == expected_digest, "Manifest digest mismatch")
    contents = {}
    for line in manifest.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9._-]+)", line)
        require(match is not None, "Malformed manifest")
        digest, name = match.groups()
        require(name in expected - {"SHA256SUMS"} and name not in contents, "Unknown or duplicate item")
        content = read_bounded(directory / name)
        require(hashlib.sha256(content).hexdigest() == digest, f"Artifact digest mismatch: {name}")
        contents[name] = content
    require(set(contents) == expected - {"SHA256SUMS"}, "Manifest inventory mismatch")
    require(json.loads(contents["RELEASE.json"]) ==
            {"source_sha": source_sha, "version": "0.2.0", "kind": "java"}, "Source identity mismatch")
    return {name: contents[name] for name in ARTIFACTS}


def validate_primary_signature(status, fingerprint):
    valid = [line.split() for line in status.splitlines()
             if line.startswith("[GNUPG:] VALIDSIG ")]
    require(len(valid) == 1 and len(valid[0]) >= 12 and
            valid[0][2] == valid[0][-1] == fingerprint,
            "Signature is not from the approved primary key fingerprint")


def sign_bundle(contents, fingerprint, output):
    require(re.fullmatch(r"[0-9A-Fa-f]{40}|[0-9A-Fa-f]{64}", fingerprint),
            "Use a full signing-key fingerprint, never an email or short ID")
    require(not output.exists(), "Refuse to replace existing bundle")
    # Keep verified bytes private and immutable during signing; no registry fees,
    # network, or credential exchange. Owner GPG uses its own agent/pinentry.
    fingerprint = fingerprint.upper()
    result = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="hookstride-central-") as temporary:
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in sorted(contents.items()):
                file = Path(temporary) / name
                file.write_bytes(content)
                file.chmod(0o400)
                signature = file.with_suffix(file.suffix + ".asc")
                local_gpg = ["gpg", "--no-options", "--auto-key-locate", "local",
                             "--no-auto-key-retrieve", "--no-auto-key-import", "--disable-dirmngr"]
                # Central requires signatures made by the primary key. The
                # exclamation mark prevents GPG silently selecting a signing
                # subkey; never alter or delete any owner key.
                subprocess.run([*local_gpg, "--local-user", fingerprint + "!", "--armor", "--detach-sign",
                                "--output", str(signature), str(file)], check=True)
                signed = read_bounded(signature, 64 * 1024)
                check = subprocess.run([*local_gpg, "--batch", "--status-fd=1", "--verify",
                                        str(signature), str(file)], check=True, capture_output=True,
                                       text=True)
                validate_primary_signature(check.stdout, fingerprint)
                archive.writestr(LAYOUT + name, content)
                archive.writestr(LAYOUT + name + ".asc", signed)
                # Central requires MD5 and SHA1 transport checksums; SHA256 and
                # SHA512 are included as well. Signatures establish authenticity.
                for algorithm in ("md5", "sha1", "sha256", "sha512"):
                    digest = hashlib.new(algorithm, content, usedforsecurity=False).hexdigest()
                    archive.writestr(LAYOUT + name + "." + algorithm, digest)
    # Exclusive output creation is intentional; no overwrite/retry.
    with output.open("xb") as file:
        file.write(result.getvalue())
    print("Signed bundle SHA256:", hashlib.sha256(result.getvalue()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--manifest-sha", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--signing-fingerprint", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    contents = verified_files(args.directory, args.manifest_sha, args.source_sha)
    sign_bundle(contents, args.signing_fingerprint, args.output)


if __name__ == "__main__":
    main()
