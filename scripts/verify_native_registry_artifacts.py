#!/usr/bin/env python3
"""Validate registry-form packages against the exact checkout, never upload."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import stat
import unicodedata
import subprocess
import tarfile
import tomllib
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.2.0"
RUST_NAME = f"hookstride-{VERSION}"
JAVA_NAME = f"hookstride-java-{VERSION}"
MAX_ARTIFACT = 32 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_path(name):
    require(isinstance(name, str) and name and "\\" not in name and
            not any(ord(c) < 32 or ord(c) == 127 for c in name),
            "Unsafe archive path")
    require(unicodedata.normalize("NFC", name) == name, "Noncanonical archive name")
    path = PurePosixPath(name)
    parts = name.rstrip("/").split("/")
    reserved = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", re.I)
    require(not path.is_absolute() and not any(
        x in ("", ".", "..") or x.endswith((" ", ".")) or ":" in x or
        reserved.fullmatch(x) for x in parts
    ), f"Unsafe archive path: {name}")
    return str(path)


def validate_topology(files, directories):
    all_paths = set(files) | directories
    ancestors = {str(parent) for name in files for parent in PurePosixPath(name).parents
                 if str(parent) != "."}
    require(not (set(files) & ancestors), "A file is an ancestor of another file")
    require(directories.issubset(ancestors), "Unexpected empty or conflicting directory")
    canonical = {}
    for name in all_paths | ancestors:
        folded = name.casefold()
        require(folded not in canonical or canonical[folded] == name, "Case-colliding ancestor")
        canonical[folded] = name
    require(not directories.intersection(files), "File/directory collision")


def load_zip(path):
    require(path.stat().st_size <= MAX_ARTIFACT, "JAR too large")
    with zipfile.ZipFile(path) as archive:
        files, directories, names = {}, set(), set()
        total = 0
        require(len(archive.infolist()) <= 5000, "JAR member count exceeded")
        for info in archive.infolist():
            name = safe_path(info.orig_filename)
            require(name.casefold() not in names, "Duplicate or colliding ZIP member")
            names.add(name.casefold())
            mode = info.external_attr >> 16
            kind = stat.S_IFMT(mode)
            require(not (mode & 0o7000) and not (info.flag_bits & 1), "Unsafe ZIP mode/encryption")
            total += info.file_size
            require(0 <= info.file_size <= MAX_ARTIFACT and total <= MAX_EXPANDED,
                    "JAR expanded limit exceeded")
            if info.is_dir():
                require(kind in (0, stat.S_IFDIR) and info.file_size == 0, "Invalid ZIP directory")
                directories.add(name)
                continue
            require(kind in (0, stat.S_IFREG), "JAR must contain regular files")
            files[name] = archive.read(info)
    validate_topology(files, directories)
    return files


def load_crate(path):
    require(path.stat().st_size <= MAX_ARTIFACT, "Crate too large")
    # Bound physical decompression before tarfile can parse PAX/GNU metadata.
    with gzip.open(path, "rb") as compressed:
        raw = compressed.read(MAX_EXPANDED + 1)
    require(len(raw) <= MAX_EXPANDED, "Crate expanded archive limit exceeded")
    files, directories, names = {}, set(), set()
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for count, item in enumerate(archive, 1):
            require(count <= 200, "Crate member count exceeded")
            name = safe_path(item.name)
            require(name.casefold() not in names, "Duplicate or colliding crate member")
            names.add(name.casefold())
            require(name.startswith(RUST_NAME + "/") or name == RUST_NAME, "Wrong crate root")
            require(item.sparse is None and not (item.mode & 0o7000), "Unsafe crate member mode")
            if item.isdir():
                require(item.size == 0, "Invalid crate directory")
                directories.add(name)
                continue
            require(item.isfile() and name != RUST_NAME, "Crate must contain regular files")
            total += item.size
            require(0 <= item.size <= MAX_ARTIFACT and total <= MAX_EXPANDED,
                    "Crate expanded limit exceeded")
            files[name] = archive.extractfile(item).read()
    validate_topology(files, directories)
    return {name.removeprefix(RUST_NAME + "/"): value for name, value in files.items()}


def checked_source(path):
    return (ROOT / path).read_bytes()


def validate_normalized_cargo(manifest, original):
    require(set(manifest) == {"package", "lib", "test", "dependencies", "dev-dependencies"},
            "Unexpected normalized Cargo sections")
    source_package = original["package"]
    package = dict(manifest["package"])
    for field in ("build", "autolib", "autobins", "autoexamples", "autotests", "autobenches"):
        require(package.pop(field, False) is False, "Unexpected Cargo automatic target/build")
    require(package == source_package, "Normalized Cargo package metadata differs")
    require(manifest["lib"] == {"name": "hookstride", "path": "src/lib.rs"},
            "Unexpected Cargo library target")
    require(manifest["test"] == [{"name": "receiver", "path": "tests/receiver.rs"}],
            "Unexpected Cargo test target")
    for section in ("dependencies", "dev-dependencies"):
        normalized = {key: {"version": value} if isinstance(value, str) else value
                      for key, value in original[section].items()}
        require(manifest[section] == normalized, "Normalized Cargo dependency metadata differs")


def rust(path):
    files = load_crate(path / f"{RUST_NAME}.crate")
    manifest = tomllib.loads(files["Cargo.toml"].decode())
    original = tomllib.loads(checked_source("sdk/rust/Cargo.toml").decode())
    validate_normalized_cargo(manifest, original)
    require(files["Cargo.toml.orig"] == checked_source("sdk/rust/Cargo.toml"),
            "Crate input manifest differs")
    require(files["Cargo.lock"] == (path / "Cargo.lock").read_bytes()
            == checked_source("sdk/rust/Cargo.lock"), "Crate lock mismatch")
    expected = {"Cargo.toml", "Cargo.toml.orig", "Cargo.lock", ".cargo_vcs_info.json",
                "README.md", "LICENSE"}
    for name in ("README.md", "LICENSE"):
        require(files[name] == checked_source(f"sdk/rust/{name}"), f"Rust {name} differs")
    for prefix in ("src", "tests"):
        for source in (ROOT / "sdk/rust" / prefix).rglob("*.rs"):
            name = source.relative_to(ROOT / "sdk/rust").as_posix()
            expected.add(name)
            require(files.get(name) == source.read_bytes(), f"Rust source differs: {name}")
    require(set(files) == expected, f"Unexpected crate inventory: {sorted(set(files) - expected)}")
    vcs = json.loads(files[".cargo_vcs_info.json"])
    require(vcs["git"]["sha1"] == git_sha() and vcs.get("path_in_vcs") == "sdk/rust"
            and set(vcs) == {"git", "path_in_vcs"}
            and set(vcs["git"]).issubset({"sha1", "dirty"})
            and vcs["git"].get("dirty", False) is False, "Wrong crate source identity")


def java(path):
    pom = path / f"{JAVA_NAME}.pom"
    require(pom.read_bytes() == checked_source("sdk/java/pom.xml"), "POM differs")
    ns = {"m": "http://maven.apache.org/POM/4.0.0"}
    project = ET.parse(pom).getroot()
    for tag, value in (("groupId", "com.hookstride"), ("artifactId", "hookstride-java"),
                       ("version", VERSION)):
        require(project.findtext(f"m:{tag}", namespaces=ns) == value, f"Wrong Maven {tag}")
    for tag in ("developers", "scm", "licenses"):
        require(project.find(f"m:{tag}", ns) is not None, f"Missing Maven {tag}")
    compiled = load_zip(path / f"{JAVA_NAME}.jar")
    sources = load_zip(path / f"{JAVA_NAME}-sources.jar")
    docs = load_zip(path / f"{JAVA_NAME}-javadoc.jar")
    require(compiled.get("META-INF/LICENSE") == checked_source("sdk/java/LICENSE"),
            "Missing exact Java LICENSE")
    expected_classes, expected_sources = set(), set()
    for source in (ROOT / "sdk/java/src/main/java").rglob("*.java"):
        name = source.relative_to(ROOT / "sdk/java/src/main/java").as_posix()
        require(sources.get(name) == source.read_bytes(), f"Java source differs: {name}")
        expected_sources.add(name)
        expected_classes.add(name.replace(".java", ".class"))
    package_prefix = "com/hookstride/sdk/"
    expected_classes.update(package_prefix + name + ".class" for name in (
        "HookstrideClient$BoundedBody", "HookstrideClient$Exchange",
        "HookstrideClient$Response", "HookstrideClient$Submission", "WebhookVerifier$Delivery",
    ))
    metadata_prefix = "META-INF/maven/com.hookstride/hookstride-java/"
    allowed_metadata = {
        "META-INF/MANIFEST.MF", "META-INF/LICENSE",
        metadata_prefix + "pom.xml", metadata_prefix + "pom.properties",
    }
    require(set(compiled) - allowed_metadata == expected_classes, "Unexpected compiled JAR inventory")
    require(set(sources) - allowed_metadata == expected_sources, "Unexpected source JAR inventory")
    for archive in (compiled, sources, docs):
        if "META-INF/LICENSE" in archive:
            require(archive["META-INF/LICENSE"] == checked_source("sdk/java/LICENSE"), "License differs")
        if metadata_prefix + "pom.xml" in archive:
            require(archive[metadata_prefix + "pom.xml"] == pom.read_bytes(), "Embedded POM differs")
        if metadata_prefix + "pom.properties" in archive:
            properties = dict(line.split("=", 1) for line in archive[
                metadata_prefix + "pom.properties"].decode().splitlines()
                if line and not line.startswith("#"))
            require(properties == {"groupId": "com.hookstride", "artifactId": "hookstride-java",
                                   "version": VERSION}, "Embedded Maven coordinates differ")
        require(not any(name.startswith("META-INF/") and name not in allowed_metadata
                        for name in archive), "Unexpected executable or unknown Maven metadata")
        manifest = archive.get("META-INF/MANIFEST.MF", b"").decode().splitlines()
        keys = [line.split(":", 1)[0] for line in manifest if line]
        require(len(keys) == len(set(keys)) and set(keys).issubset({
            "Manifest-Version", "Created-By", "Build-Jdk-Spec", "Java-Version", "Specification-Title",
            "Specification-Version", "Implementation-Title", "Implementation-Version",
        }), "Unexpected JAR manifest directive")
    require("index.html" in docs and b"HookstrideClient" in docs.get(
        "com/hookstride/sdk/HookstrideClient.html", b""), "Javadoc is missing real public docs")
    configured = ROOT / "sdk/java/target/registry-javadoc"
    roots = [directory for directory in (configured, configured / "apidocs")
             if (directory / "index.html").is_file()]
    require(len(roots) == 1, "Generated Javadoc location missing or ambiguous")
    generated = roots[0]
    expected_docs = {p.relative_to(generated).as_posix(): p.read_bytes()
                     for p in generated.rglob("*") if p.is_file()}
    require(bool(expected_docs) and {k: v for k, v in docs.items()
            if k not in allowed_metadata} == expected_docs, "Javadoc generated inventory differs")


def git_sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["rust", "java"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    expected = ({f"{RUST_NAME}.crate", "Cargo.lock"} if args.kind == "rust" else
                {f"{JAVA_NAME}{suffix}" for suffix in (".pom", ".jar", "-sources.jar", "-javadoc.jar")})
    require({p.name for p in args.directory.iterdir()} == expected, "Unexpected artifact inventory")
    require(all(p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_ARTIFACT
                for p in args.directory.iterdir()), "Unsafe artifact input")
    (rust if args.kind == "rust" else java)(args.directory)
    release = {"source_sha": git_sha(), "version": VERSION, "kind": args.kind}
    (args.directory / "RELEASE.json").write_text(json.dumps(release, sort_keys=True) + "\n")
    names = sorted(expected | {"RELEASE.json"})
    manifest = "".join(
        f"{hashlib.sha256((args.directory / name).read_bytes()).hexdigest()}  {name}\n"
        for name in names
    )
    (args.directory / "SHA256SUMS").write_text(manifest)
    print("Manifest SHA256:", hashlib.sha256(manifest.encode()).hexdigest())


if __name__ == "__main__":
    main()
