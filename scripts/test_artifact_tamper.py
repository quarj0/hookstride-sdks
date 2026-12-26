"""Exercise the actual built-manifest gate against minimal tampered copies."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

script = Path(__file__).with_name("verify_priority_artifacts.py")
source = Path(sys.argv[1])
commit, digest = sys.argv[2:4]


def assert_rejected(root, commit_arg=commit, digest_arg=digest):
    result = subprocess.run([sys.executable, str(script), "verify", str(root), commit_arg, digest_arg],
                            capture_output=True, text=True)
    assert result.returncode != 0, "Accepted tampered release artifacts"


with tempfile.TemporaryDirectory() as directory:
    copy = Path(directory) / "copy"
    shutil.copytree(source, copy)
    # A different approved manifest digest cannot authorize existing bytes.
    assert_rejected(copy, digest_arg="0"*64)
    assert_rejected(copy, commit_arg="0"*40)
    # Artifact inventory is exact; no extra file can be passed to publication.
    extra = copy / "extra.txt"
    extra.write_text("unexpected")
    assert_rejected(copy)
    extra.unlink()
    # Mutate only the manifest, then only one actual package byte.
    manifest = copy / "SHA256SUMS"
    original = manifest.read_bytes()
    manifest.write_bytes(original.replace(original[:1], b"0" if original[:1] != b"0" else b"1", 1))
    assert_rejected(copy)
    manifest.write_bytes(original)
    wheel = next((copy / "python").glob("*.whl"))
    content = wheel.read_bytes()
    wheel.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    assert_rejected(copy)
print("Artifact tamper rejection verified: wrong digest, source, inventory, manifest and package bytes.")
