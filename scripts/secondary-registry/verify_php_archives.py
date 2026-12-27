"""Validate narrow Composer archive and exact public Git distribution; never upload."""
import argparse
import hashlib
import json
import pathlib
import stat
import subprocess
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
PHP_FILES = {
    "composer.json", "LICENSE", "sdk/php/LICENSE", "sdk/php/README.md",
    "sdk/php/src/Client.php", "sdk/php/src/HookstrideException.php",
    "sdk/php/src/Verifier.php",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def source(commit, path):
    return subprocess.check_output(["git", "show", f"{commit}:{path}"], cwd=ROOT)


def validate_metadata(commit):
    metadata = json.loads(source(commit, "composer.json"))
    nested = json.loads(source(commit, "sdk/php/composer.json"))
    check(metadata["name"] == nested["name"] == "hookstride/php", "Wrong Composer package")
    check(metadata["type"] == nested["type"] == "library", "Wrong package type")
    check(metadata["license"] == nested["license"] == "MIT", "Wrong license")
    check(metadata["require"] == nested["require"] == {"php": ">=8.2", "ext-curl": "*"}, "Runtime drift")
    check(metadata["autoload"] == {"psr-4": {"Hookstride\\": "sdk/php/src/"}}, "Wrong root PSR-4")
    check(not set(metadata) & {"version", "scripts", "repositories", "config", "bin", "autoload-dev"},
          "Do not pin package version or execute install hooks")
    check(metadata["support"]["source"] == "https://github.com/quarj0/hookstride-sdks", "Wrong source")
    return metadata


def valid_part(part):
    reserved = {"CON", "PRN", "AUX", "NUL", *("COM"+str(n) for n in range(1, 10)),
                *("LPT"+str(n) for n in range(1, 10))}
    return (part not in {"", ".", ".."} and part.rstrip(" .") == part and
            part.split(".")[0].upper() not in reserved and
            all(32 <= ord(c) <= 126 and c not in '<>:"|?*\\' for c in part))


def read_zip(path, prefix=""):
    with zipfile.ZipFile(path) as archive:
        result, directories, seen = {}, set(), set()
        members = archive.infolist()
        check(len(members) <= 2000 and sum(i.file_size for i in members) <= 32*1024*1024,
              "Archive exceeds bounds")
        for item in members:
            raw = item.filename
            name = raw[:-1] if item.is_dir() else raw
            check(not name.startswith("/") and all(valid_part(part) for part in name.split("/")),
                  "Unsafe archive path")
            check(name.casefold() not in seen, "Duplicate or aliased archive member")
            seen.add(name.casefold())
            mode = item.external_attr >> 16
            expected_type = stat.S_IFDIR if item.is_dir() else stat.S_IFREG
            check(stat.S_IFMT(mode) in {0, expected_type} and not mode & 0o7000,
                  "Archive has linked, special or privileged member")
            # Validate the source root as a directory, including its uniqueness
            # and type, before omitting it from the relative content inventory.
            if prefix and name == prefix.rstrip("/"):
                check(item.is_dir() and not item.file_size, "Invalid archive root")
                continue
            check(name.startswith(prefix), "Unexpected archive root")
            name = name.removeprefix(prefix)
            if item.is_dir():
                check(not item.file_size, "Unexpected directory data")
                directories.add(name)
            else:
                result[name] = archive.read(item)
        parents = {p.as_posix() for name in result for p in pathlib.PurePosixPath(name).parents
                   if p.as_posix() != "."}
        check(directories <= parents and len({n.casefold() for n in parents}) == len(parents) and
              not {n.casefold() for n in result} &
              {n.casefold() for n in parents}, "Unexpected or conflicting directory topology")
        return result


def validate_archives(commit, slim, full):
    metadata = validate_metadata(commit)
    small = read_zip(slim)
    check(set(small) == PHP_FILES, "Unexpected Composer archive files: " + str(set(small) ^ PHP_FILES))
    check(all(data == source(commit, path) for path, data in small.items()), "Composer archive differs from source")
    whole = read_zip(full, "hookstride-sdks/")
    expected = set(subprocess.check_output(["git", "ls-tree", "-r", "--name-only", commit],
                                           cwd=ROOT, text=True).splitlines())
    check(set(whole) == expected and PHP_FILES <= expected, "Public Git distribution inventory mismatch")
    for name, data in whole.items():
        parts = pathlib.PurePosixPath(name).parts
        check(not any(p == ".env" or p.startswith(".env.") or p in
                  {"vendor", "node_modules", "__pycache__", "target", ".git", "credentials"}
                  or p.endswith((".key", ".pem", ".p12", ".pfx", ".gem", ".whl")) for p in parts),
              "Unexpected secret/generated path in public source distribution: " + name)
        check(data == source(commit, name), "Distribution differs from exact source")
    return metadata


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("commit")
    parser.add_argument("slim", type=pathlib.Path)
    parser.add_argument("full", type=pathlib.Path)
    parser.add_argument("consumer", type=pathlib.Path)
    args = parser.parse_args()
    metadata = validate_archives(args.commit, args.slim, args.full)
    # Simulate Packagist's versioned GitHub source distribution, entirely locally.
    for kind, archive in (("slim", args.slim), ("git-dist", args.full)):
        target = args.consumer / kind
        target.mkdir(parents=True)
        package = dict(metadata, version="0.2.0",
                       dist={"type": "zip", "url": archive.resolve().as_uri(),
                             "shasum": hashlib.sha1(archive.read_bytes()).hexdigest()})
        config = {"name": "fixture/consumer", "require": {"hookstride/php": "0.2.0"},
                  "repositories": [{"type": "package", "package": package}, {"packagist.org": False}]}
        (target / "composer.json").write_text(json.dumps(config))
    print("Verified exact PHP-only Composer archive and full immutable Git source distribution.")


if __name__ == "__main__":
    main()
