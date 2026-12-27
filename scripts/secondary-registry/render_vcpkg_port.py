"""Render a vcpkg submission candidate from a byte-verified GitHub archive.

No GitHub writes, registry changes, or downloads happen here. The caller must
supply the archive from the official commit-specific archive URL.
"""
import argparse
import hashlib
import io
import json
import pathlib
import re
import subprocess
import tarfile
import gzip

ROOT = pathlib.Path(__file__).resolve().parents[2]
PORT = {
    "name": "hookstride",
    "version": "0.2.0",
    "description": "C++20 client and webhook signature verifier for Hookstride",
    "homepage": "https://github.com/quarj0/hookstride-sdks/tree/main/sdk/cpp",
    "license": "MIT",
    "dependencies": [
        {"name": "curl", "default-features": False, "features": ["openssl", "ssl"]},
        "openssl", "nlohmann-json",
        {"name": "vcpkg-cmake", "host": True},
        {"name": "vcpkg-cmake-config", "host": True},
    ],
}
TEMPLATE = """vcpkg_from_github(
    OUT_SOURCE_PATH SOURCE_PATH
    REPO quarj0/hookstride-sdks
    REF @COMMIT@
    SHA512 @SHA512@
)
vcpkg_cmake_configure(
    SOURCE_PATH "${SOURCE_PATH}/sdk/cpp"
    OPTIONS -DHOOKSTRIDE_BUILD_TESTS=OFF
)
vcpkg_cmake_install()
vcpkg_cmake_config_fixup(PACKAGE_NAME hookstride CONFIG_PATH lib/cmake/hookstride)
vcpkg_copy_pdbs()
file(REMOVE_RECURSE "${CURRENT_PACKAGES_DIR}/debug/include" "${CURRENT_PACKAGES_DIR}/debug/share")
vcpkg_install_copyright(FILE_LIST "${SOURCE_PATH}/sdk/cpp/LICENSE")
"""


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def require(value, message):
    if not value:
        raise ValueError(message)


def validate_archive(commit, archive):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "An exact commit is required")
    require(git("rev-parse", commit + "^{commit}").decode().strip() == commit, "Unknown commit")
    require(git("diff", "--name-only", commit, "HEAD", "--", "sdk/cpp") == b"",
            "Archive C++ source is not identical to current reviewed SDK")
    require(archive.stat().st_size <= 16*1024*1024, "Oversized source archive")
    data = archive.read_bytes()
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as zipped:
        raw = zipped.read(32*1024*1024 + 1)
    require(len(raw) <= 32*1024*1024, "Oversized decompressed archive")
    files = {}
    seen = set()
    directories = set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as source:
        for item in source:
            parts = item.name.split("/")
            require(parts[0] == "hookstride-sdks-" + commit and
                    all(part not in {"", ".", ".."} and part.rstrip(" .") == part for part in parts)
                    and "\\" not in item.name and item.name.casefold() not in seen,
                    "Unsafe archive member")
            seen.add(item.name.casefold())
            require(len(seen) <= 3000 and item.sparse is None and
                    item.type in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE) and
                    0 <= item.size <= 16*1024*1024 and (not item.isdir() or item.size == 0),
                    "Unexpected archive member type/size")
            if item.isdir():
                directories.add("/".join(parts[1:]))
            if item.isfile():
                name = "/".join(parts[1:])
                stream = source.extractfile(item)
                require(stream is not None, "Unreadable member")
                body = stream.read(item.size + 1)
                require(len(body) == item.size, "Truncated member")
                files[name] = body
    parents = {"", *(p.as_posix() for name in files for p in pathlib.PurePosixPath(name).parents if p.as_posix() != ".")}
    require(not set(files) & parents and directories <= parents, "Conflicting or unexpected archive directory")
    # Compare the entire public Git archive, not just the C++ subset; no untracked/source substitutions.
    expected = set(git("ls-tree", "-r", "--name-only", commit).decode().splitlines())
    require(set(files) == expected and all(files[name] == git("show", f"{commit}:{name}") for name in expected),
            "archive bytes differ from exact reviewed Git commit")
    require("sdk/cpp/CMakeLists.txt" in files and b"project(hookstride VERSION 0.2.0" in files["sdk/cpp/CMakeLists.txt"],
            "CMake package version mismatch")
    return hashlib.sha512(data).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("commit")
    parser.add_argument("archive", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    args = parser.parse_args()
    digest = validate_archive(args.commit, args.archive)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "vcpkg.json").write_text(json.dumps(PORT, indent=2) + "\n")
    (args.output / "portfile.cmake").write_text(TEMPLATE.replace("@COMMIT@", args.commit).replace("@SHA512@", digest))
    print("Verified and rendered exact vcpkg source SHA512", digest)


if __name__ == "__main__":
    main()
