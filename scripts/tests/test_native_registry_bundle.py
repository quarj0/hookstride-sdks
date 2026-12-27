"""Offline owner-bundle guards; only a disposable synthetic GPG key is used."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prepare_maven_central_bundle import ARTIFACTS, LAYOUT, sign_bundle, verified_files


class OwnerBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.sha = "1" * 40
        for name in ARTIFACTS:
            (self.artifacts / name).write_bytes(("synthetic " + name).encode())
        (self.artifacts / "RELEASE.json").write_text(json.dumps({
            "source_sha": self.sha, "version": "0.2.0", "kind": "java",
        }))
        manifest = "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
            for p in sorted(self.artifacts.iterdir())
        )
        (self.artifacts / "SHA256SUMS").write_text(manifest)
        self.digest = hashlib.sha256(manifest.encode()).hexdigest()

    def test_tamper_wrong_digest_wrong_source_or_extra_path_rejected(self):
        with self.assertRaises(ValueError):
            verified_files(self.artifacts, "0" * 64, self.sha)
        with self.assertRaises(ValueError):
            verified_files(self.artifacts, self.digest, "2" * 40)
        rogue = self.artifacts / "unexpected"
        rogue.write_text("wrong")
        with self.assertRaises(ValueError):
            verified_files(self.artifacts, self.digest, self.sha)
        rogue.unlink()
        target = self.artifacts / sorted(ARTIFACTS)[0]
        target.write_bytes(b"forged")
        with self.assertRaises(ValueError):
            verified_files(self.artifacts, self.digest, self.sha)

    def test_output_existing_or_short_key_refused_before_signing(self):
        contents = verified_files(self.artifacts, self.digest, self.sha)
        output = self.root / "existing"
        output.write_text("unchanged")
        with self.assertRaises(ValueError):
            sign_bundle(contents, "A" * 40, output)
        self.assertEqual(output.read_text(), "unchanged")
        with self.assertRaises(ValueError):
            sign_bundle(contents, "1234ABCD", self.root / "absent")
        self.assertFalse((self.root / "absent").exists())

    @unittest.skipUnless(shutil.which("gpg"), "requires local GPG")
    def test_real_local_signing_bundle_exact_layout_and_checksums(self):
        contents = verified_files(self.artifacts, self.digest, self.sha)
        home = self.root / "synthetic-gpg"
        home.mkdir(mode=0o700)
        with patch.dict(os.environ, {"GNUPGHOME": str(home)}):
            subprocess.run([
                "gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                "--quick-generate-key", "SDK Synthetic <fixture@example.invalid>", "ed25519",
                "sign", "1d",
            ], check=True, capture_output=True)
            keys = subprocess.check_output(["gpg", "--batch", "--with-colons", "--list-keys"],
                                           text=True)
            fingerprint = next(line.split(":")[9] for line in keys.splitlines()
                               if line.startswith("fpr:"))
            bundle = self.root / "verified.zip"
            sign_bundle(contents, fingerprint, bundle)
            with zipfile.ZipFile(bundle) as archive:
                expected = {LAYOUT + name + suffix for name in ARTIFACTS
                            for suffix in ("", ".asc", ".md5", ".sha1", ".sha256", ".sha512")}
                self.assertEqual(set(archive.namelist()), expected)
                for name, value in contents.items():
                    self.assertEqual(archive.read(LAYOUT + name), value)
                    self.assertEqual(archive.read(LAYOUT + name + ".sha256").decode(),
                                     hashlib.sha256(value).hexdigest())
                    self.assertTrue(archive.read(LAYOUT + name + ".asc").startswith(
                        b"-----BEGIN PGP SIGNATURE-----"))
            # Shut down only the synthetic temporary agent; no actual user key.
            subprocess.run(["gpgconf", "--kill", "gpg-agent"], check=False, capture_output=True)


if __name__ == "__main__":
    unittest.main()
