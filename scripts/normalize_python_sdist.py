"""Canonicalize local Python sdist archive metadata without changing member bytes."""

import gzip
import io
import os
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

MAX_MEMBERS = 512
MAX_BYTES = 16 * 1024 * 1024
EXPECTED_ROOT = "hookstride-0.2.0"


def normalize(path: Path, epoch: int) -> None:
    if not 0 <= epoch <= 0xFFFFFFFF:
        raise ValueError("Invalid reproducible source timestamp.")
    members = {}
    total = 0
    with tarfile.open(path, mode="r|gz") as source:
        for member in source:
            name = member.name
            parts = PurePosixPath(name).parts
            if (
                not parts or parts[0] != EXPECTED_ROOT
                or PurePosixPath(name).is_absolute()
                or any(part in {"", ".", ".."} for part in name.split("/"))
                or "\\" in name or name in members
                or len(members) >= MAX_MEMBERS
                or member.type not in {tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE}
                or any(ord(character) < 32 or ord(character) > 126 for character in name)
                or member.size < 0
            ):
                raise ValueError("Unexpected path or archive member in local sdist.")
            total += member.size
            if total > MAX_BYTES or (member.isdir() and member.size):
                raise ValueError("Local sdist exceeds archive bounds.")
            if member.isfile():
                stream = source.extractfile(member)
                if stream is None:
                    raise ValueError("Unreadable local sdist member.")
                content = stream.read(member.size + 1)
                if len(content) != member.size:
                    raise ValueError("Truncated local sdist member.")
                mode = 0o755 if member.mode & 0o111 else 0o644
            else:
                content = None
                mode = 0o755
            members[name] = (content, mode)
    if EXPECTED_ROOT not in members or members[EXPECTED_ROOT][0] is not None:
        raise ValueError("Missing expected sdist root directory.")

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=epoch) as compressed:
                with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as target:
                    for name, (content, mode) in sorted(members.items()):
                        entry = tarfile.TarInfo(name)
                        entry.mtime = epoch
                        entry.uid = entry.gid = 0
                        entry.uname = entry.gname = ""
                        entry.mode = mode
                        if content is None:
                            entry.type = tarfile.DIRTYPE
                            target.addfile(entry)
                        else:
                            entry.size = len(content)
                            target.addfile(entry, io.BytesIO(content))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    normalize(Path(sys.argv[1]), int(os.environ["SOURCE_DATE_EPOCH"]))
