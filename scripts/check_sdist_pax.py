"""Refuse an sdist that is not a pax tar archive (PyPI requires pax).

Usage: ``uv run --no-project python scripts/check_sdist_pax.py dist/*.tar.gz``.
Every header must carry the POSIX ``ustar\\0`` + ``00`` magic (GNU tar writes
``ustar  \\0``), and its type must be a POSIX one, never a GNU extension. At
least one pax extended header record must be present. Each member must fit in
the archive, the archive must end in whole zero blocks only, and Python's
``tarfile`` must read it (header checksums and pax records).
"""

from __future__ import annotations

import gzip
import re
import sys
import tarfile
import zlib

BLOCK = 512
POSIX_MAGIC = b"ustar\x0000"
PAX_TYPES = frozenset(b"xg")
POSIX_TYPES = frozenset(b"01234567") | PAX_TYPES


def check(path: str) -> int:
    """Return the number of pax extended header records; raise ValueError."""
    try:
        with gzip.open(path) as archive:
            data = archive.read()
    except (OSError, EOFError, zlib.error) as error:
        raise ValueError(f"{path}: unreadable: {error}") from error
    offset, members, pax = 0, 0, 0
    while True:
        header = data[offset : offset + BLOCK]
        if len(header) < BLOCK:
            raise ValueError(f"{path}: truncated at byte {offset}, no end of archive")
        if not header.strip(b"\0"):
            break
        if header[257:265] != POSIX_MAGIC:
            raise ValueError(f"{path}: {header[257:265]!r} header, not pax")
        kind = header[156] or ord("0")
        if kind not in POSIX_TYPES:
            raise ValueError(f"{path}: header type {chr(kind)!r} is not POSIX")
        field = header[124:136].strip(b"\0 ")
        if not re.fullmatch(rb"[0-7]*", field):
            raise ValueError(f"{path}: header at byte {offset}: size {field!r}")
        end = offset + BLOCK + -(-int(field or b"0", 8) // BLOCK) * BLOCK
        if end > len(data):
            raise ValueError(f"{path}: member at byte {offset} runs past the end")
        offset = end
        if kind in PAX_TYPES:
            pax += 1
        else:
            members += 1
    tail = len(data) - offset
    if data[offset:].strip(b"\0") or tail < 2 * BLOCK or tail % BLOCK:
        raise ValueError(f"{path}: the end of archive is not two or more zero blocks")
    if not members:
        raise ValueError(f"{path}: no members")
    if not pax:
        raise ValueError(f"{path}: plain ustar, no pax extended header")
    try:
        with tarfile.open(path, "r:gz") as archive:
            archive.getmembers()
    except tarfile.TarError as error:
        raise ValueError(f"{path}: unreadable: {error}") from error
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
        print(f"{path}: pax ({records} extended header records)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
