import gzip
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
               "repository": {"full_name": ruby.guard.REPO}}
        jobs = {"total_count": len(ruby.JOBS), "jobs": [
            {"name": n, "status": "completed", "conclusion": "success"} for n in ruby.JOBS]}
        with patch.object(ruby.guard, "get_json", side_effect=[run, jobs]):
            ruby.check_validation("1234", sha)
        with patch.object(ruby.guard, "get_json", return_value=dict(run, head_sha="b"*40)):
            with self.assertRaises(RuntimeError):
                ruby.check_validation("1234", sha)
        with patch.object(ruby.guard, "get_json", side_effect=[run, dict(jobs, total_count=1)]):
            with self.assertRaises(RuntimeError):
                ruby.check_validation("1234", sha)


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
