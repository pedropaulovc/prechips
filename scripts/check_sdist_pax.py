"""Refuse an sdist that is not a pax tar archive (PyPI requires pax).

Usage: ``uv run --no-project python scripts/check_sdist_pax.py dist/*.tar.gz``.
Python's ``tarfile`` reads the archive (header checksums, pax records, member
framing) and must reach its end: ``tarfile`` stops silently at an invalid
header past the first, so anything but zero blocks after the last member is
refused. Every header of every member (its pax extended header, if any, and
its own) must carry the POSIX ``ustar\\0`` + ``00`` magic (GNU tar writes
``ustar  \\0``) and a POSIX type, never a GNU extension; at least one member
must carry a pax extended header.
"""

from __future__ import annotations

import gzip
import io
import sys
import tarfile
import zlib

BLOCK = 512
POSIX_MAGIC = b"ustar\x0000"
POSIX_TYPES = frozenset(b"01234567xg")


def check(path: str) -> int:
    """Return the number of members with a pax extended header; raise ValueError."""
    try:
        with gzip.open(path) as archive:
            data = archive.read()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            members = archive.getmembers()
            end = archive.offset
    except (OSError, EOFError, zlib.error, tarfile.TarError) as error:
        raise ValueError(f"{path}: unreadable: {error}") from error
    tail = len(data) - end
    if data[end:].strip(b"\0") or tail < 2 * BLOCK or tail % BLOCK:
        raise ValueError(f"{path}: not read to its end: invalid at byte {end}")
    if not members:
        raise ValueError(f"{path}: no members")
    pax = 0
    for member in members:
        own = member.offset_data - BLOCK
        for at in sorted({member.offset, own}):
            header = data[at : at + BLOCK]
            if header[257:265] != POSIX_MAGIC:
                raise ValueError(f"{path}: {header[257:265]!r} header, not pax")
            if (header[156] or ord("0")) not in POSIX_TYPES:
                raise ValueError(
                    f"{path}: header type {chr(header[156])!r} is not POSIX"
                )
        pax += member.offset != own
    if not pax:
        raise ValueError(f"{path}: plain ustar, no pax extended header")
    return pax


def main(paths: list[str]) -> int:
    if not paths:
        print("check_sdist_pax: no sdist given", file=sys.stderr)
        return 2
    for path in paths:
        try:
            records = check(path)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"{path}: pax ({records} members with pax extended headers)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
