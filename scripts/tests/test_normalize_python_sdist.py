import gzip
import importlib.util
import io
import tarfile
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "normalize_python_sdist", Path(__file__).parents[1] / "normalize_python_sdist.py"
)
NORMALIZE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(NORMALIZE)
ROOT = NORMALIZE.EXPECTED_ROOT
VERIFY_SPEC = importlib.util.spec_from_file_location(
    "verify_priority_artifacts", Path(__file__).parents[1] / "verify_priority_artifacts.py"
)
VERIFY = importlib.util.module_from_spec(VERIFY_SPEC)
VERIFY_SPEC.loader.exec_module(VERIFY)


def archive(path, timestamp, changed_order=False, invalid=None):
    with path.open("wb") as output:
        with gzip.GzipFile(filename=path.name, mode="wb", fileobj=output, mtime=timestamp) as gz:
            with tarfile.open(fileobj=gz, mode="w") as tar:
                entries = [(ROOT, None), (ROOT + "/README.md", b"fixture"), (ROOT + "/x.py", b"x=1")]
                if changed_order:
                    entries.reverse()
                for name, data in entries:
                    member = tarfile.TarInfo(name)
                    member.mtime = timestamp + 0.25
                    member.uid = timestamp
                    member.gid = 7
                    member.uname = "fixture"
                    member.gname = "fixture"
                    member.mode = 0o755 if data is None else 0o644
                    if data is None:
                        member.type = tarfile.DIRTYPE
                        tar.addfile(member)
                    else:
                        member.size = len(data)
                        tar.addfile(member, io.BytesIO(data))
                if invalid:
                    member = tarfile.TarInfo(invalid[0])
                    member.type = invalid[1]
                    member.linkname = "outside"
                    tar.addfile(member)


class DeterministicSDist(unittest.TestCase):
    def test_equal_content_different_archive_metadata_canonicalizes_to_identical_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory) / "a.tar.gz", Path(directory) / "b.tar.gz"
            archive(a, 123)
            archive(b, 456, changed_order=True)
            self.assertNotEqual(a.read_bytes(), b.read_bytes())
            NORMALIZE.normalize(a, 789)
            NORMALIZE.normalize(b, 789)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            with tarfile.open(a) as result:
                self.assertEqual(result.extractfile(ROOT + "/README.md").read(), b"fixture")
                self.assertEqual(result.extractfile(ROOT + "/x.py").read(), b"x=1")
                self.assertTrue(all(m.mtime == 789 and m.uid == m.gid == 0 for m in result))

    def test_unsafe_or_duplicate_members_leave_original_unchanged(self):
        for invalid in (
            (ROOT + "/link", tarfile.SYMTYPE),
            ("../outside", tarfile.REGTYPE),
            (ROOT + "/README.md", tarfile.REGTYPE),
            (ROOT + "/README.md/empty", tarfile.DIRTYPE),
            (ROOT + "/unexpected-empty", tarfile.DIRTYPE),
            (ROOT + "/readme.md", tarfile.REGTYPE),
            (ROOT + "/other.", tarfile.REGTYPE),
        ):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as directory:
                p = Path(directory) / "bad.tar.gz"
                archive(p, 123, invalid=invalid)
                before = p.read_bytes()
                with self.assertRaises(ValueError):
                    NORMALIZE.normalize(p, 789)
                self.assertEqual(p.read_bytes(), before)
                with self.assertRaises(ValueError), VERIFY.bounded_tar(p) as source:
                    VERIFY.tar_files(source, require_dirs=True)

    def test_sparse_pax_logical_expansion_rejected_before_extracting(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "sparse.tar.gz"
            with tarfile.open(p, "w:gz", format=tarfile.PAX_FORMAT) as archive:
                root = tarfile.TarInfo(ROOT)
                root.type = tarfile.DIRTYPE
                archive.addfile(root)
                member = tarfile.TarInfo(ROOT + "/README.md")
                member.size = 1
                member.pax_headers = {
                    "GNU.sparse.map": "0,1",
                    "GNU.sparse.size": str(30 * 1024 * 1024),
                }
                archive.addfile(member, io.BytesIO(b"x"))
            before = p.read_bytes()
            with VERIFY.bounded_tar(p) as source:
                parsed = source.getmember(ROOT + "/README.md")
                self.assertIsNotNone(parsed.sparse)
                self.assertEqual(parsed.size, 30 * 1024 * 1024)
            with self.assertRaises(ValueError):
                NORMALIZE.normalize(p, 1)
            self.assertEqual(p.read_bytes(), before)
            with self.assertRaises(ValueError), VERIFY.bounded_tar(p) as source:
                VERIFY.tar_files(source, require_dirs=True)

    def test_whole_decompressed_stream_bound_includes_extended_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "excessive.tar.gz"
            with gzip.open(p, "wb") as stream:
                stream.write(b"0" * (NORMALIZE.MAX_ARCHIVE_BYTES + 1))
            before = p.read_bytes()
            with self.assertRaises(ValueError):
                NORMALIZE.normalize(p, 1)
            self.assertEqual(p.read_bytes(), before)
            with self.assertRaises(ValueError):
                VERIFY.bounded_tar(p)
