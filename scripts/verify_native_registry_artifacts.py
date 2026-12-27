#!/usr/bin/env python3
"""Validate registry-form packages against the exact checkout, never upload."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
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
    path = PurePosixPath(name)
    require(not path.is_absolute() and "\\" not in name and not any(
        x in ("", ".", "..") for x in name.rstrip("/").split("/")
    ), f"Unsafe archive path: {name}")
    return str(path)


def load_zip(path):
    require(path.stat().st_size <= MAX_ARTIFACT, "JAR too large")
    with zipfile.ZipFile(path) as archive:
        files = {}
        total = 0
        names = set()
        for info in archive.infolist():
            name = safe_path(info.filename)
            require(name.casefold() not in names, "Duplicate or colliding ZIP member")
            names.add(name.casefold())
            if info.is_dir():
                continue
            total += info.file_size
            require(total <= MAX_EXPANDED and len(files) < 5000, "JAR expanded limit exceeded")
            files[name] = archive.read(info)
    return files


def load_crate(path):
    require(path.stat().st_size <= MAX_ARTIFACT, "Crate too large")
    files = {}
    names = set()
    total = 0
    with tarfile.open(path, mode="r:gz") as archive:
        for item in archive:
            name = safe_path(item.name)
            require(name.casefold() not in names, "Duplicate or colliding crate member")
            names.add(name.casefold())
            require(name.startswith(RUST_NAME + "/") or name == RUST_NAME, "Wrong crate root")
            if item.isdir():
                continue
            require(item.isfile() and item.sparse is None, "Crate must contain regular files")
            total += item.size
            require(0 <= item.size <= MAX_ARTIFACT and total <= MAX_EXPANDED and len(files) < 200,
                    "Crate expanded limit exceeded")
            files[name.removeprefix(RUST_NAME + "/")] = archive.extractfile(item).read()
    return files


def checked_source(path):
    return (ROOT / path).read_bytes()


def rust(path):
    files = load_crate(path / f"{RUST_NAME}.crate")
    manifest = tomllib.loads(files["Cargo.toml"].decode())
    require(manifest["package"]["name"] == "hookstride" and
            manifest["package"]["version"] == VERSION, "Wrong crate identity")
    require(files["Cargo.toml.orig"] == checked_source("sdk/rust/Cargo.toml"),
            "Crate input manifest differs")
    require(files["Cargo.lock"] == (path / "Cargo.lock").read_bytes(), "Crate lock mismatch")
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
    require(vcs["git"]["sha1"] == git_sha(), "Wrong crate source identity")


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
    expected_classes = set()
    for source in (ROOT / "sdk/java/src/main/java").rglob("*.java"):
        name = source.relative_to(ROOT / "sdk/java/src/main/java").as_posix()
        require(sources.get(name) == source.read_bytes(), f"Java source differs: {name}")
        expected_classes.add(name.replace(".java", ".class"))
    require(expected_classes.issubset(compiled), "Java public classes missing")
    require("index.html" in docs and b"HookstrideClient" in docs.get(
        "com/hookstride/sdk/HookstrideClient.html", b""), "Javadoc is missing real public docs")
    require(not any("test" in x.lower() or x.endswith(".java") for x in compiled
                    if not x.startswith("META-INF/")), "Unexpected runtime Java content")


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
