import gzip
import hashlib
import stat
import zipfile
import io
import json
import pathlib
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import render_vcpkg_port as port
import ruby_release_guard as ruby
import verify_php_archives as php


class RubyReleaseGateTests(unittest.TestCase):
    def test_existing_name_not_claimed(self):
        with patch.object(ruby.guard, "get_json", return_value={"name": "hookstride"}):
            with self.assertRaises(RuntimeError):
                ruby.check_new_registry_name()
        with patch.object(ruby.guard, "get_json", return_value=None):
            ruby.check_new_registry_name()

    def test_wrong_validation_job_or_sha_refused(self):
        sha = "a" * 40
        run = {"head_sha": sha, "head_branch": "main", "status": "completed",
               "conclusion": "success", "path": ruby.WORKFLOW, "event": "push",
               "repository": {"full_name": ruby.guard.REPO}, "run_attempt": 2}
        jobs = {"total_count": len(ruby.JOBS), "jobs": [
            {"name": n, "status": "completed", "conclusion": "success"} for n in ruby.JOBS]}
        artifact = {"id": 99, "name": "hookstride-ruby-candidate-1234-2", "expired": False,
                    "size_in_bytes": 126, "digest": "sha256:" + "1"*64,
                    "workflow_run": {"id": 1234, "head_sha": sha}}
        with patch.object(ruby.guard, "get_json", side_effect=[run, jobs, {"artifacts": [artifact], "total_count": 1}]):
            self.assertEqual(ruby.check_validation("1234", sha), 99)
        for bad in [dict(artifact, expired=True), dict(artifact, digest=""), dict(artifact, name="other"),
                    dict(artifact, workflow_run={"id": 1235, "head_sha": sha})]:
            with patch.object(ruby.guard, "get_json", side_effect=[run, jobs, {"artifacts": [bad], "total_count": 1}]):
                with self.assertRaises(RuntimeError):
                    ruby.check_validation("1234", sha)
        with patch.object(ruby.guard, "get_json", side_effect=[run, jobs, {"artifacts": [artifact, artifact], "total_count": 2}]):
            with self.assertRaises(RuntimeError):
                ruby.check_validation("1234", sha)
        with patch.object(ruby.guard, "get_json", return_value=dict(run, head_sha="b"*40)):
            with self.assertRaises(RuntimeError):
                ruby.check_validation("1234", sha)
        with patch.object(ruby.guard, "get_json", side_effect=[run, dict(jobs, total_count=1)]):
            with self.assertRaises(RuntimeError):
                ruby.check_validation("1234", sha)

    def test_common_owner_witness_requires_exact_validation_only_artifact(self):
        sha, digest, receipt_hash = "a"*40, "d"*64, "b"*64
        release = {"tag_name": ruby.guard.RUBY_RELEASE_TAG, "immutable": True, "draft": False,
                   "author": {"login": "quarj0"}, "body": f"Hookstride-Release-Evidence: {sha} 12 {receipt_hash}",
                   "assets": [{"name": "live-acceptance-evidence.json", "state": "uploaded",
                               "digest": "sha256:" + receipt_hash, "size": 200}]}
        run = {"head_sha": sha, "head_branch": "main", "status": "completed", "conclusion": "success",
               "path": ".github/workflows/sdk-release.yml", "event": "workflow_dispatch",
               "actor": {"login": "quarj0"}, "triggering_actor": {"login": "quarj0"},
               "repository": {"full_name": ruby.guard.REPO}, "run_attempt": 1}
        jobs = {"total_count": 4, "jobs": [{"name": "build", "status": "completed", "conclusion": "success"},
                 *({"name": name, "status": "completed", "conclusion": "skipped"}
                   for name in ("publish_python", "stage_npm", "verify_go"))]}
        artifact = {"id": 100, "name": "sdk-release-13-1", "expired": False, "size_in_bytes": 1000,
                    "digest": "sha256:" + "3"*64, "workflow_run": {"id": 13, "head_sha": sha}}
        with patch.object(ruby.guard, "download_evidence_asset", return_value={"owner_validation_run": 13}), \
             patch.object(ruby.guard, "validate_receipt_content", return_value=digest):
            with patch.object(ruby.guard, "get_json", side_effect=[release, run, jobs, {"artifacts": [artifact], "total_count": 1}]):
                self.assertEqual(ruby.check_owner_witness(sha, ruby.guard.RUBY_RELEASE_TAG, digest), ("13", 100))
            with patch.object(ruby.guard, "get_json", side_effect=[release, dict(run, head_sha="c"*40)]):
                with self.assertRaises(RuntimeError):
                    ruby.check_owner_witness(sha, ruby.guard.RUBY_RELEASE_TAG, digest)
            for bad_jobs in (
                {"total_count": 4, "jobs": [jobs["jobs"][0], dict(jobs["jobs"][1], conclusion="success"),
                                            *jobs["jobs"][2:]]},
                {"total_count": 1, "jobs": [jobs["jobs"][0]]},
                {"total_count": 4, "jobs": [*jobs["jobs"][:3], jobs["jobs"][1]]},
            ):
                with patch.object(ruby.guard, "get_json", side_effect=[release, run, bad_jobs]):
                    with self.assertRaises(RuntimeError):
                        ruby.check_owner_witness(sha, ruby.guard.RUBY_RELEASE_TAG, digest)

    def test_ruby_dispatch_still_requires_owner_witness_secondary_artifact_and_native_environment(self):
        sha, wheel_digest, gem_digest = "a"*40, "b"*64, "c"*64
        argv = ["ruby_release_guard.py", "preflight", "--release-tag", ruby.guard.RUBY_RELEASE_TAG,
                "--validation-run", "123", "--digest", gem_digest]
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(ruby.sys, "argv", argv), \
             patch.dict(ruby.os.environ, {"GITHUB_RUN_ATTEMPT": "1", "GITHUB_OUTPUT": tmp + "/output"}, clear=True), \
             patch.object(ruby.guard, "owner_context", return_value=sha), \
             patch.object(ruby.guard, "validate_ruby_release_tag", return_value=wheel_digest) as validate, \
             patch.object(ruby, "check_owner_witness", return_value=("13", 100)) as witness, \
             patch.object(ruby, "check_validation", return_value=99) as validation, \
             patch.object(ruby, "check_environment") as environment, \
             patch.object(ruby, "check_new_registry_name") as registry:
            ruby.main()
            validate.assert_called_once_with(ruby.guard.RUBY_RELEASE_TAG, sha)
            witness.assert_called_once_with(sha, ruby.guard.RUBY_RELEASE_TAG, wheel_digest)
            validation.assert_called_once_with("123", sha)
            environment.assert_called_once_with(False)
            registry.assert_called_once_with()
            self.assertEqual(pathlib.Path(tmp, "output").read_text(),
                             f"artifact_id=99\nowner_run_id=13\nowner_artifact_id=100\nwheel_digest={wheel_digest}\n")
            # Every substantive identity/ownership gate remains mandatory.
            for gate in (validate, witness, validation, environment, registry):
                gate.side_effect = RuntimeError("denied")
                with self.assertRaises(RuntimeError):
                    ruby.main()
                gate.side_effect = None
            with patch.dict(ruby.os.environ, {"GITHUB_RUN_ATTEMPT":"2"}), self.assertRaises(RuntimeError):
                ruby.main()

    def test_reviewed_artifact_bytes_and_manifest_bound_to_owner_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            gem, manifest = directory / "hookstride-0.2.0.gem", directory / "SHA256SUMS"
            data = b"exact approved gem"
            digest = hashlib.sha256(data).hexdigest()
            gem.write_bytes(data)
            manifest.write_text(digest + "  hookstride-0.2.0.gem\n")
            ruby.verify_reviewed_artifact(directory, digest)
            with self.assertRaises(RuntimeError):
                ruby.verify_reviewed_artifact(directory, "2"*64)
            gem.write_bytes(b"tamper")
            with self.assertRaises(RuntimeError):
                ruby.verify_reviewed_artifact(directory, digest)
            gem.write_bytes(data)
            manifest.write_text(digest + "  elsewhere.gem\n")
            with self.assertRaises(RuntimeError):
                ruby.verify_reviewed_artifact(directory, digest)


class PhpZipTests(unittest.TestCase):
    def test_directory_and_mode_validation(self):
        for name, mode in [("other/", stat.S_IFDIR | 0o755),
                           ("src/file.php/empty/", stat.S_IFDIR | 0o755),
                           ("src/FILE.php/", stat.S_IFDIR | 0o755),
                           ("src/NUL.txt", stat.S_IFREG | 0o644),
                           ("src/alias. /", stat.S_IFDIR | 0o755),
                           ("src/evil.php", stat.S_IFIFO | 0o644),
                           ("src/priv.php", stat.S_IFREG | 0o4644)]:
            with self.subTest(name=name):
                raw = io.BytesIO()
                with zipfile.ZipFile(raw, "w") as z:
                    z.writestr("src/file.php", b"source")
                    bad = zipfile.ZipInfo(name)
                    bad.create_system = 3
                    bad.external_attr = mode << 16
                    z.writestr(bad, b"")
                raw.seek(0)
                with self.assertRaises(ValueError):
                    php.read_zip(raw)
        good = io.BytesIO()
        with zipfile.ZipFile(good, "w") as z:
            z.writestr("root/src/", b"")
            z.writestr("root/src/file.php", b"source")
        good.seek(0)
        self.assertEqual(php.read_zip(good, "root/"), {"src/file.php": b"source"})


class PortArchiveTests(unittest.TestCase):
    def test_exact_archive_and_tampered_member(self):
        sha = port.git("rev-parse", "HEAD").decode().strip()
        raw = port.git("archive", "--format=tar", "--prefix=hookstride-sdks-" + sha + "/", sha)
        with tempfile.TemporaryDirectory() as tmp:
            archive = pathlib.Path(tmp) / "sdk.tar.gz"
            archive.write_bytes(gzip.compress(raw))
            self.assertEqual(len(port.validate_archive(sha, archive)), 128)
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as original:
                out = io.BytesIO()
                with tarfile.open(fileobj=out, mode="w") as changed:
                    for member in original:
                        data = original.extractfile(member) if member.isfile() else None
                        if member.name.endswith("/sdk/cpp/LICENSE"):
                            replacement = b"tampered"
                            data = io.BytesIO(replacement)
                            member.size = len(replacement)
                        changed.addfile(member, data)
            archive.write_bytes(gzip.compress(out.getvalue()))
            with self.assertRaises(ValueError):
                port.validate_archive(sha, archive)
            for mode in (0o755, 0o4644, 0o2644, 0o1644):
                with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as original:
                    out = io.BytesIO()
                    with tarfile.open(fileobj=out, mode="w") as changed:
                        for member in original:
                            data = original.extractfile(member) if member.isfile() else None
                            if member.name.endswith("/sdk/cpp/LICENSE"):
                                member.mode = mode
                            changed.addfile(member, data)
                archive.write_bytes(gzip.compress(out.getvalue()))
                with self.assertRaises(ValueError):
                    port.validate_archive(sha, archive)
