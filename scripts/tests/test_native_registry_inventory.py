"""Hostile archive topology and source-contract regressions."""
import copy
import io
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_native_registry_artifacts as verify


class RegistryInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_zip_rejects_special_mode_ambiguous_and_conflicting_directory(self):
        for extra, mode in [
            ("README/", stat.S_IFDIR | 0o755),
            ("README/empty/", stat.S_IFDIR | 0o755),
            ("foo:bar", stat.S_IFREG | 0o644),
            ("NUL.txt", stat.S_IFREG | 0o644),
            ("README.", stat.S_IFREG | 0o644),
            ("alternate", stat.S_IFLNK | 0o777),
            ("readme", stat.S_IFREG | 0o644),
        ]:
            with self.subTest(extra=extra):
                path = self.root / "test.jar"
                with zipfile.ZipFile(path, "w") as jar:
                    jar.writestr("README", b"hello")
                    info = zipfile.ZipInfo(extra)
                    info.create_system = 3
                    info.external_attr = mode << 16
                    jar.writestr(info, b"" if extra.endswith("/") else b"x")
                with self.assertRaises(ValueError):
                    verify.load_zip(path)

    def test_tar_rejects_empty_directory_sparse_and_physical_limit(self):
        path = self.root / "test.crate"
        with tarfile.open(path, "w:gz") as archive:
            file = tarfile.TarInfo(verify.RUST_NAME + "/README")
            file.size = 1
            archive.addfile(file, io.BytesIO(b"x"))
            directory = tarfile.TarInfo(verify.RUST_NAME + "/README/empty")
            directory.type = tarfile.DIRTYPE
            archive.addfile(directory)
        with self.assertRaises(ValueError):
            verify.load_crate(path)
        with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
            sparse = tarfile.TarInfo(verify.RUST_NAME + "/README")
            sparse.size = 1
            sparse.pax_headers = {"GNU.sparse.map": "0,1", "GNU.sparse.size": "31457280"}
            archive.addfile(sparse, io.BytesIO(b"x"))
        with self.assertRaises(ValueError):
            verify.load_crate(path)
        with patch.object(verify, "MAX_EXPANDED", 128):
            with self.assertRaises(ValueError):
                verify.load_crate(path)

    def test_cargo_normalized_manifest_no_implicit_build_or_dependency_injection(self):
        source = tomllib.loads((verify.ROOT / "sdk/rust/Cargo.toml").read_text())
        manifest = {
            "package": {**source["package"], "build": False, "autobins": False},
            "lib": {"name": "hookstride", "path": "src/lib.rs"},
            "test": [{"name": "receiver", "path": "tests/receiver.rs"}],
            **{section: {key: {"version": value} if isinstance(value, str) else value
                         for key, value in source[section].items()}
               for section in ("dependencies", "dev-dependencies")},
        }
        verify.validate_normalized_cargo(manifest, source)
        for mutate in ("build", "dependency", "publish", "feature", "target"):
            with self.subTest(mutate=mutate):
                candidate = copy.deepcopy(manifest)
                if mutate == "build":
                    candidate["package"]["build"] = "build.rs"
                elif mutate == "dependency":
                    candidate["dependencies"]["hmac"]["version"] = "0.99"
                elif mutate == "publish":
                    candidate["package"]["publish"] = ["other"]
                elif mutate == "feature":
                    candidate["features"] = {"default": ["unexpected"]}
                else:
                    candidate["lib"]["path"] = "unexpected.rs"
                with self.assertRaises(ValueError):
                    verify.validate_normalized_cargo(candidate, source)

    def test_java_exact_runtime_source_and_metadata_no_extra_code(self):
        import shutil
        shutil.copytree(verify.ROOT / "sdk/java", self.root / "sdk/java")
        java_root = self.root / "sdk/java"
        docs = java_root / "target/registry-javadoc"
        html = docs / "com/hookstride/sdk/HookstrideClient.html"
        html.parent.mkdir(parents=True)
        html.write_text("HookstrideClient")
        (docs / "index.html").write_text("index")
        output = self.root / "artifacts"
        output.mkdir()
        (output / f"{verify.JAVA_NAME}.pom").write_bytes((java_root / "pom.xml").read_bytes())
        sources = {
            p.relative_to(java_root / "src/main/java").as_posix(): p.read_bytes()
            for p in (java_root / "src/main/java").rglob("*.java")
        }
        classes = {name.replace(".java", ".class"): b"synthetic" for name in sources}
        classes.update({"com/hookstride/sdk/" + name + ".class": b"nested" for name in (
            "HookstrideClient$BoundedBody", "HookstrideClient$Exchange",
            "HookstrideClient$Response", "HookstrideClient$Submission", "WebhookVerifier$Delivery",
        )})
        metadata = {"META-INF/LICENSE": (java_root / "LICENSE").read_bytes()}
        docs_files = {p.relative_to(docs).as_posix(): p.read_bytes()
                      for p in docs.rglob("*") if p.is_file()}

        def write(suffix, values):
            with zipfile.ZipFile(output / f"{verify.JAVA_NAME}{suffix}", "w") as archive:
                for name, value in values.items():
                    archive.writestr(name, value)

        with patch.object(verify, "ROOT", self.root):
            write(".jar", {**classes, **metadata})
            write("-sources.jar", sources)
            write("-javadoc.jar", docs_files)
            verify.java(output)
            for injected in ("com/hookstride/sdk/Hidden.class", "META-INF/services/injected"):
                write(".jar", {**classes, **metadata, injected: b"bad"})
                with self.assertRaises(ValueError):
                    verify.java(output)
            write(".jar", {**classes, **metadata})
            write("-sources.jar", {**sources, "Hidden.java": b"bad"})
            with self.assertRaises(ValueError):
                verify.java(output)
            write("-sources.jar", sources)
            write("-javadoc.jar", {**docs_files, "extra.js": b"bad"})
            with self.assertRaises(ValueError):
                verify.java(output)


if __name__ == "__main__":
    unittest.main()
