"""Refuse an sdist that is not a pax tar archive (PyPI requires pax).

Usage: ``uv run --no-project python scripts/check_sdist_pax.py dist/*.tar.gz``.

Every header block in the archive is walked in order, extended headers
included. Each one must have:

- the POSIX ``ustar\\0`` + ``00`` magic (GNU tar writes ``ustar  \\0``);
- a POSIX type (``0``-``7``, or ``x``/``g`` for pax), never a GNU or vendor
  extension;
- numeric fields of octal digits only (no GNU base-256, no sign);
- a checksum that matches.

Data blocks follow only regular files (``0``, ``7``) and pax headers. A pax
header's payload is exactly its size, made of well-formed
``<length> <key>=<value>\\n`` records. Its numeric records are decimal, and
its ``size`` record sizes the member that follows. An ``x`` header must be
followed by a member. There must be at least one member and one pax header,
and the archive must end in whole zero blocks (two or more). Last, Python's
``tarfile`` must read the same members.
"""

from __future__ import annotations

import gzip
import io
import re
import sys
import tarfile
import zlib

BLOCK = 512
POSIX_MAGIC = b"ustar\x0000"
PAX_TYPES = frozenset(b"xg")
DATA_TYPES = frozenset(b"07") | PAX_TYPES
POSIX_TYPES = frozenset(b"01234567") | PAX_TYPES
# (start, end) of each ustar numeric field: mode, uid, gid, size, mtime,
# chksum, devmajor, devminor.
NUMERIC = {
    "mode": (100, 108),
    "uid": (108, 116),
    "gid": (116, 124),
    "size": (124, 136),
    "mtime": (136, 148),
    "chksum": (148, 156),
    "devmajor": (329, 337),
    "devminor": (337, 345),
}
OCTAL = re.compile(rb" *([0-7]*)[ \0]*")
RECORD = re.compile(rb"([1-9][0-9]*) ([^=\0]+)=")
PAX_DECIMAL = {b"size", b"uid", b"gid"}
PAX_TIME = {b"mtime", b"atime", b"ctime"}
DECIMAL = re.compile(rb"[0-9]+")
TIME = re.compile(rb"-?[0-9]+(\.[0-9]+)?")


def _numbers(header: bytes, where: str) -> dict[str, int]:
    numbers = {}
    for name, (start, end) in NUMERIC.items():
        match = OCTAL.fullmatch(header[start:end])
        if match is None:
            raise ValueError(f"{where}: {name} {header[start:end]!r} is not octal")
        numbers[name] = int(match.group(1) or b"0", 8)
    return numbers


def _pax_records(payload: bytes, where: str) -> dict[bytes, bytes]:
    """Parse the records of a pax payload; refuse a malformed one."""
    records: dict[bytes, bytes] = {}
    pos = 0
    while pos < len(payload):
        match = RECORD.match(payload, pos)
        end = pos + int(match.group(1)) if match else pos
        if not match or end > len(payload) or payload[end - 1 : end] != b"\n":
            raise ValueError(
                f"{where}: malformed pax record {payload[pos : pos + 40]!r}"
            )
        key, value = match.group(2), payload[match.end() : end - 1]
        if key in PAX_DECIMAL and not DECIMAL.fullmatch(value):
            raise ValueError(f"{where}: pax {key.decode()} {value!r} is not decimal")
        if key in PAX_TIME and not TIME.fullmatch(value):
            raise ValueError(f"{where}: pax {key.decode()} {value!r} is not a time")
        records[key] = value
        pos = end
    return records


def _walk(data: bytes, path: str) -> tuple[int, int]:
    """Walk every header; return (members, pax headers)."""
    offset, members, pax = 0, 0, 0
    pending: dict[bytes, bytes] | None = None  # the x header's records
    pending_at = 0
    while True:
        header = data[offset : offset + BLOCK]
        if len(header) < BLOCK:
            raise ValueError(f"{path}: truncated at byte {offset}, no end of archive")
        if not header.strip(b"\0"):
            break
        where = f"{path}: header at byte {offset}"
        if header[257:265] != POSIX_MAGIC:
            raise ValueError(f"{where}: {header[257:265]!r} magic, not pax")
        kind = header[156] or ord("0")
        if kind not in POSIX_TYPES:
            raise ValueError(f"{where}: type {chr(kind)!r} is not POSIX")
        numbers = _numbers(header, where)
        if numbers["chksum"] != sum(header[:148]) + 8 * ord(" ") + sum(header[156:]):
            raise ValueError(f"{where}: bad checksum")
        size = numbers["size"] if kind in DATA_TYPES else 0
        if kind in PAX_TYPES:
            if pending is not None:
                raise ValueError(f"{where}: pax header after an x header")
            if offset + BLOCK + size > len(data):
                raise ValueError(f"{where}: runs past the end")
            records = _pax_records(data[offset + BLOCK : offset + BLOCK + size], where)
            pending = records if kind == ord("x") else None
            pending_at = offset
            pax += 1
        else:
            if pending is not None and b"size" in pending and kind in DATA_TYPES:
                size = int(pending[b"size"])
            pending = None
            members += 1
        end = offset + BLOCK + -(-size // BLOCK) * BLOCK
        if end > len(data):
            raise ValueError(f"{where}: runs past the end")
        offset = end
    if pending is not None:
        raise ValueError(f"{path}: the x header at byte {pending_at} has no member")
    tail = len(data) - offset
    if data[offset:].strip(b"\0"):
        raise ValueError(f"{path}: data after the end of archive at byte {offset}")
    if tail < 2 * BLOCK or tail % BLOCK:
        raise ValueError(
            f"{path}: end of archive is {tail} zero bytes, not whole blocks"
        )
    return members, pax


def check(path: str) -> int:
    """Return the number of pax headers; raise ValueError."""
    try:
        with gzip.open(path) as archive:
            data = archive.read()
    except (OSError, EOFError, zlib.error) as error:
        raise ValueError(f"{path}: unreadable: {error}") from error
    members, pax = _walk(data, path)
    if not members:
        raise ValueError(f"{path}: no members")
    if not pax:
        raise ValueError(f"{path}: plain ustar, no pax extended header")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            read = len(archive.getmembers())
    except (tarfile.TarError, ValueError) as error:
        raise ValueError(f"{path}: tarfile cannot read it: {error}") from error
    if read != members:
        raise ValueError(f"{path}: tarfile reads {read} members, the walk {members}")
    return pax


def main(paths: list[str]) -> int:
    if not paths:
        print("check_sdist_pax: no sdist given", file=sys.stderr)
        return 2
    for path in paths:
        try:
            pax = check(path)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"{path}: pax ({pax} pax headers)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
