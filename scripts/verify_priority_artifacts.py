"""Validate exact public priority SDK package contents and bind immutable artifact hashes."""
from __future__ import annotations

import email
import gzip
import io
import hashlib
import json
import pathlib
import re
import sys
import stat
import subprocess
import tarfile
import zipfile

VERSION = "0.2.0"
REPO = "https://github.com/quarj0/hookstride-sdks"
FILES = (
    f"python/hookstride-{VERSION}-py3-none-any.whl",
    f"python/hookstride-{VERSION}.tar.gz",
    f"node/hookstride-{VERSION}.tgz",
    "RELEASE.json",
)


def require(check, message):
    if not check:
        raise ValueError(message)


def member_path(name):
    path = pathlib.PurePosixPath(name)
    require(not path.is_absolute() and ".." not in path.parts and "\\" not in name, "Unsafe archive member")
    return name


def inspect_python_metadata(data):
    metadata = email.message_from_bytes(data)
    require(metadata["Name"] == "hookstride" and metadata["Version"] == VERSION, "Python package name/version mismatch")
    require(metadata["Requires-Python"] == ">=3.11", "Unexpected Python compatibility")
    require(not metadata.get_all("Requires-Dist"), "Unexpected Python runtime dependency")
    require(f"Repository, {REPO}" in metadata.get_all("Project-URL", []), "Python repository metadata mismatch")
    require(metadata["License-Expression"] == "MIT", "Python license mismatch")


def exact_source(commit, member, path):
    expected = subprocess.check_output(["git", "show", f"{commit}:{path}"])
    require(member == expected, f"Package bytes differ from reviewed source: {path}")


def inspect_wheel(path, commit):
    with zipfile.ZipFile(path) as wheel:
        require(not any(stat.S_ISLNK(i.external_attr >> 16) for i in wheel.infolist()), "Linked wheel entry")
        names = set(member_path(i.filename) for i in wheel.infolist())
        prefix = f"hookstride-{VERSION.replace('-', '_')}.dist-info/"
        expected = {
            "hookstride/__init__.py", "hookstride/py.typed",
            prefix + "METADATA", prefix + "WHEEL", prefix + "top_level.txt",
            prefix + "RECORD", prefix + "licenses/LICENSE",
        }
        require(names == expected and len(wheel.infolist()) == len(expected), "Unexpected wheel contents")
        inspect_python_metadata(wheel.read(prefix + "METADATA"))
        for item in ("__init__.py", "py.typed"):
            exact_source(commit, wheel.read("hookstride/" + item), "sdk/python/src/hookstride/" + item)
        exact_source(commit, wheel.read(prefix + "licenses/LICENSE"), "sdk/python/LICENSE")


MAX_TAR_BYTES = 20 * 1024 * 1024
MAX_TAR_MEMBERS = 512
MAX_TAR_LOGICAL_BYTES = 16 * 1024 * 1024


def bounded_tar(path):
    # Include extension headers in the decompression bound. The verifier
    # processes immutable local build artifacts, never extracts archives.
    with gzip.open(path, "rb") as stream:
        raw = stream.read(MAX_TAR_BYTES + 1)
    require(len(raw) <= MAX_TAR_BYTES, "Tar artifact exceeds decompressed bound")
    return tarfile.open(fileobj=io.BytesIO(raw), mode="r:")


def tar_files(archive, *, require_dirs=False):
    seen = set()
    folded = set()
    files = set()
    directories = set()
    logical_bytes = 0
    for member in archive:
        name = member_path(member.name)
        require(
            len(seen) < MAX_TAR_MEMBERS and name not in seen and name.casefold() not in folded,
            "Duplicate or excessive archive members",
        )
        require(
            all(part not in {"", ".", ".."} and part.rstrip(" .") == part
                for part in name.split("/"))
            and all(32 <= ord(character) <= 126 for character in name),
            "Unsafe archive member normalization",
        )
        require(member.type in {tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE}
                and member.sparse is None, "Archive has links, sparse or special files")
        require(member.size >= 0, "Archive has invalid logical size")
        logical_bytes += member.size
        require(logical_bytes <= MAX_TAR_LOGICAL_BYTES, "Archive exceeds logical size bound")
        seen.add(name)
        folded.add(name.casefold())
        if member.isfile():
            files.add(name)
        else:
            require(member.size == 0, "Unexpected directory archive data")
            directories.add(name)
    parents = {
        parent.as_posix() for name in files for parent in pathlib.PurePosixPath(name).parents
        if parent.as_posix() != "."
    }
    require(not files & parents and directories <= parents,
            "Archive has a conflicting or unexpected directory")
    if require_dirs:
        require(directories == parents, "Source archive is missing required directories")
    return files


def inspect_sdist(path, commit):
    with bounded_tar(path) as archive:
        names = tar_files(archive, require_dirs=True)
        prefix = f"hookstride-{VERSION}/"
        allowed = {
            "LICENSE", "README.md", "MANIFEST.in", "pyproject.toml", "PKG-INFO", "setup.cfg",
            "src/hookstride/__init__.py", "src/hookstride/py.typed",
            "src/hookstride.egg-info/PKG-INFO", "src/hookstride.egg-info/SOURCES.txt",
            "src/hookstride.egg-info/dependency_links.txt", "src/hookstride.egg-info/top_level.txt",
        }
        require(names <= {prefix + x for x in allowed}, "Unexpected source distribution contents")
        require({prefix + x for x in ("LICENSE", "README.md", "pyproject.toml", "PKG-INFO",
                                      "src/hookstride/__init__.py", "src/hookstride/py.typed")} <= names,
                "Required Python source files missing")
        inspect_python_metadata(archive.extractfile(prefix + "PKG-INFO").read())
        for item in ("LICENSE", "README.md", "MANIFEST.in", "pyproject.toml", "src/hookstride/__init__.py", "src/hookstride/py.typed"):
            exact_source(commit, archive.extractfile(prefix + item).read(), "sdk/python/" + item)


def inspect_npm(path, commit):
    with bounded_tar(path) as archive:
        names = tar_files(archive)
        require(names == {"package/LICENSE", "package/README.md", "package/package.json",
                          "package/index.js", "package/index.d.ts"}, "Unexpected npm archive contents")
        pkg = json.load(archive.extractfile("package/package.json"))
        require(pkg.get("name") == "hookstride" and pkg.get("version") == VERSION, "npm name/version mismatch")
        require(pkg.get("private") is not True and pkg.get("license") == "MIT", "npm publication metadata mismatch")
        require(pkg.get("repository", {}).get("url") == f"git+{REPO}.git", "npm repository mismatch")
        require(pkg.get("publishConfig") == {"access": "public", "registry": "https://registry.npmjs.org/"}, "npm registry mismatch")
        require(pkg.get("exports", {}).get(".") == {"types": "./index.d.ts", "import": "./index.js"},
                "npm JS/TS export metadata mismatch")
        require(not pkg.get("dependencies"), "Unexpected npm runtime dependency")
        for item in ("LICENSE", "README.md", "package.json", "index.js", "index.d.ts"):
            exact_source(commit, archive.extractfile("package/" + item).read(), "sdk/node/" + item)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_artifacts(root, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "Invalid commit identity")
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    require(actual in (set(FILES), set(FILES) | {"SHA256SUMS"}), "Unexpected release files")
    require(not any(p.is_symlink() for p in root.rglob("*")), "Linked artifact")
    metadata = json.loads((root / "RELEASE.json").read_text())
    require(metadata == {"source_commit": commit, "version": VERSION, "repository": REPO},
            "Release artifact source identity mismatch")
    inspect_wheel(root / FILES[0], commit)
    inspect_sdist(root / FILES[1], commit)
    inspect_npm(root / FILES[2], commit)
    return "".join(f"{sha(root / name)}  {name}\n" for name in FILES).encode()


def main():
    mode, root_arg, commit = sys.argv[1:4]
    root = pathlib.Path(root_arg)
    manifest = inspect_artifacts(root, commit)
    manifest_path = root / "SHA256SUMS"
    if mode == "record":
        require(not manifest_path.exists(), "Do not overwrite an existing digest manifest")
        manifest_path.write_bytes(manifest)
    elif mode == "verify":
        expected = sys.argv[4]
        require(re.fullmatch(r"[0-9a-f]{64}", expected) is not None, "Invalid approved manifest digest")
        require(manifest_path.read_bytes() == manifest, "Artifact manifest/file digest mismatch")
        require(sha(manifest_path) == expected, "Approved manifest digest mismatch")
    else:
        raise ValueError("Unsupported mode")
    print(f"Verified {VERSION} priority SDK packages for {commit}")
    print(manifest.decode(), end="")
    print("Manifest SHA256:", sha(manifest_path))


if __name__ == "__main__":
    main()
