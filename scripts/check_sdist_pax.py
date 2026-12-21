"""Refuse an sdist that is not a pax tar archive (PyPI requires pax).

Usage: ``uv run --no-project python scripts/check_sdist_pax.py dist/*.tar.gz``.
Every header must carry the POSIX ``ustar\\0`` + ``00`` magic (GNU tar writes
``ustar  \\0``) and a valid checksum, and its type must be a POSIX one, never
a GNU extension. At least one pax extended header must be present, each of
its records well formed and each followed by the member it describes (its
``size`` record, if any, sizing that member). Each member must fit in the
archive, and the archive must end in whole zero blocks only.
"""

from __future__ import annotations

import gzip
import re
import sys
import zlib

BLOCK = 512
POSIX_MAGIC = b"ustar\x0000"
PAX_TYPES = frozenset(b"xg")
POSIX_TYPES = frozenset(b"01234567") | PAX_TYPES
OCTAL = re.compile(rb"[0-7]*")
RECORD = re.compile(rb"([1-9][0-9]*) ")


def _octal(field: bytes, what: str) -> int:
    digits = field.strip(b"\0 ")
    if not OCTAL.fullmatch(digits):
        raise ValueError(f"{what} {digits!r}")
    return int(digits or b"0", 8)


def _pax_records(payload: bytes, where: str) -> dict[bytes, bytes]:
    """Parse ``"<length> <key>=<value>\\n"`` records; refuse a malformed one."""
    records: dict[bytes, bytes] = {}
    while payload:
        match = RECORD.match(payload)
        length = int(match.group(1)) if match else 0
        record = payload[:length]
        key, equals, value = record[match.end() if match else 0 : -1].partition(b"=")
        if not match or len(record) < length or record[-1:] != b"\n" or not equals:
            raise ValueError(f"{where}: malformed pax record {payload[:40]!r}")
        records[key] = value
        payload = payload[length:]
    return records


def check(path: str) -> int:
    """Return the number of pax extended headers; raise ValueError."""
    try:
        with gzip.open(path) as archive:
            data = archive.read()
    except (OSError, EOFError, zlib.error) as error:
        raise ValueError(f"{path}: unreadable: {error}") from error
    offset, members, pax = 0, 0, 0
    pending: dict[bytes, bytes] | None = None  # an x header's records
    while True:
        header = data[offset : offset + BLOCK]
        if len(header) < BLOCK:
            raise ValueError(f"{path}: truncated at byte {offset}, no end of archive")
        if not header.strip(b"\0"):
            break
        where = f"{path}: header at byte {offset}"
        if header[257:265] != POSIX_MAGIC:
            raise ValueError(f"{path}: {header[257:265]!r} header, not pax")
        kind = header[156] or ord("0")
        if kind not in POSIX_TYPES:
            raise ValueError(f"{path}: header type {chr(kind)!r} is not POSIX")
        size = _octal(header[124:136], f"{where}: size")
        stored = _octal(header[148:156], f"{where}: checksum")
        if stored != sum(header[:148]) + 8 * ord(" ") + sum(header[156:]):
            raise ValueError(f"{where}: bad checksum")
        if kind in PAX_TYPES:
            if pending is not None:
                raise ValueError(f"{where}: pax header follows a pax header")
            payload = data[offset + BLOCK : offset + BLOCK + size]
            records = _pax_records(payload, where)
            pending = records if kind == ord("x") else None
            pax += 1
        else:
            if pending is not None and b"size" in pending:
                if not pending[b"size"].isdigit():
                    raise ValueError(f"{where}: pax size {pending[b'size']!r}")
                size = int(pending[b"size"])
            pending = None
            members += 1
        end = offset + BLOCK + -(-size // BLOCK) * BLOCK
        if end > len(data):
            raise ValueError(f"{path}: member at byte {offset} runs past the end")
        offset = end
    if pending is not None:
        raise ValueError(f"{path}: a pax header at the end describes no member")
    tail = len(data) - offset
    if data[offset:].strip(b"\0") or tail < 2 * BLOCK or tail % BLOCK:
        raise ValueError(f"{path}: the end of archive is not two or more zero blocks")
    if not members:
        raise ValueError(f"{path}: no members")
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
        print(f"{path}: pax ({records} pax extended headers)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
