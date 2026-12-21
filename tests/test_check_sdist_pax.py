import gzip
import importlib.util
import io
import tarfile
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "check_sdist_pax",
    Path(__file__).resolve().parents[1] / "scripts" / "check_sdist_pax.py",
)
check_sdist_pax = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_sdist_pax)

POSIX = b"ustar\x0000"
END = b"\0" * 1024


def _hdr(
    name: bytes = b"pkg-1.0/PKG-INFO",
    kind: bytes = b"0",
    size: int | bytes = 0,
    magic: bytes = POSIX,
    **fields: bytes,
) -> bytes:
    """One ustar header block with a correct checksum; ``fields`` overrides
    a numeric field by name (raw bytes, before the checksum)."""
    header = bytearray(512)
    header[0 : len(name)] = name
    header[100:108] = b"0000644\0"
    header[108:116] = header[116:124] = b"0000000\0"
    header[124:136] = (
        size.ljust(12, b"\0") if isinstance(size, bytes) else b"%011o\0" % size
    )
    header[136:148] = b"%011o\0" % 1_700_000_000
    header[156:157] = kind
    header[257:265] = magic
    header[329:337] = header[337:345] = b"0000000\0"
    for field, raw in fields.items():
        start, end = check_sdist_pax.NUMERIC[field]
        header[start:end] = raw.ljust(end - start, b"\0")
    if "chksum" not in fields:
        header[148:156] = b" " * 8
        header[148:156] = b"%06o\0 " % sum(header)
    return bytes(header)


def _body(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 512)


def _pax(kind: bytes = b"x", magic: bytes = POSIX, **records: str) -> bytes:
    payload = b""
    for key, value in records.items():
        text = f" {key}={value}\n".encode()
        length = len(text) + 1
        while len(text) + len(str(length)) != length:
            length = len(text) + len(str(length))
        payload += str(length).encode() + text
    return _hdr(b"PaxHeader", kind, len(payload), magic) + _body(payload)


def _raw_pax(payload: bytes) -> bytes:
    return _hdr(b"PaxHeader", b"x", len(payload)) + _body(payload)


FILE = _hdr(size=4) + _body(b"abcd")
DIR = _hdr(b"pkg-1.0/", b"5")


def _check(tmp_path: Path, raw: bytes) -> int:
    path = tmp_path / "pkg-1.0.tar.gz"
    path.write_bytes(gzip.compress(raw))
    return check_sdist_pax.check(str(path))


@pytest.mark.parametrize(
    ("raw", "pax"),
    [
        (DIR + _pax(path="pkg-1.0/PKG-INFO") + FILE + END, 1),
        (_pax(b"g", comment="global only") + DIR + FILE + END, 1),
        (_pax(b"g", comment="g") + _pax(path="pkg-1.0/a") + FILE + END, 2),
        (_pax(size="4") + _hdr(size=0) + _body(b"abcd") + END, 1),
    ],
    ids=["x-header", "global-header", "global-then-x", "x-size-sizes-member"],
)
def test_a_pax_sdist_passes(tmp_path, raw, pax):
    assert _check(tmp_path, raw) == pax


def test_tarfiles_own_pax_and_gnu_archives(tmp_path):
    def archive(fmt: int) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w", format=fmt) as tar:
            info = tarfile.TarInfo("pkg-1.0/" + "long/" * 30 + "PKG-INFO")
            info.size = 3
            tar.addfile(info, io.BytesIO(b"abc"))
        return buffer.getvalue()

    assert _check(tmp_path, archive(tarfile.PAX_FORMAT)) == 1
    with pytest.raises(ValueError, match=r"b'ustar  \\x00' magic, not pax"):
        _check(tmp_path, archive(tarfile.GNU_FORMAT))


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (_pax(path="p") + _hdr(magic=b"ustar  \0") + END, "magic, not pax"),
        (DIR + FILE + END, "plain ustar, no pax extended header"),
        (_pax(path="p") + _hdr(b"././@LongLink", b"L", 0) + FILE + END, "type 'L'"),
        (_pax(path="p") + _hdr(b"X", b"X", 0) + FILE + END, "type 'X'"),
        (_pax(path="p") + _pax(path="q") + FILE + END, "pax header after an x header"),
        (_pax(b"g", b"ustar  \0", comment="c") + FILE + END, "magic, not pax"),
    ],
    ids=["gnu-magic", "plain-ustar", "gnu-L-in-chain", "solaris-X", "x-x", "gnu-g"],
)
def test_a_non_pax_header_anywhere_is_refused(tmp_path, raw, message):
    with pytest.raises(ValueError, match=message):
        _check(tmp_path, raw)


@pytest.mark.parametrize(
    ("header", "message"),
    [
        (_hdr(size=b"\x80" + b"\0" * 10 + b"\x04"), r"size b'\\x80"),
        (_hdr(b"pkg-1.0/", b"5", size=b"-1000"), "size b'-1000"),
        (_hdr(uid=b"\xff" * 8), "uid"),
        (_hdr(mtime=b"\x001000"), "mtime"),
        (_hdr(chksum=b"000000\0 "), "bad checksum"),
    ],
    ids=["base256-size", "negative-dir-size", "base256-uid", "nul-led-mtime", "chksum"],
)
def test_a_bad_numeric_field_is_refused(tmp_path, header, message):
    with pytest.raises(ValueError, match=message):
        _check(tmp_path, _pax(path="p") + DIR + header + END)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"99 path=p\n", "malformed pax record"),
        (b"4 =\n", "malformed pax record"),
        (b"\0" * 12, "malformed pax record"),
        (b"12 size=abc\n", "pax size b'abc' is not decimal"),
        (b"15 mtime=1.2.3\n", "pax mtime b'1.2.3' is not a time"),
        (b"5   \n6 a=b\n", "malformed pax record"),
    ],
    ids=[
        "overrun",
        "empty-key",
        "nul-payload",
        "size-not-decimal",
        "bad-mtime",
        "no-equals",
    ],
)
def test_a_malformed_pax_payload_is_refused(tmp_path, payload, message):
    with pytest.raises(ValueError, match=message):
        _check(tmp_path, _raw_pax(payload) + FILE + END)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"", "truncated at byte 0"),
        (END, "no members"),
        (
            _pax(path="p") + FILE + _pax(path="q") + END,
            "pax header at byte 2048 has no member",
        ),
        (_pax(path="p") + FILE + END + b"junk", "data after the end of archive"),
        (_pax(path="p") + FILE + b"\0" * 512, "end of archive is 512 zero bytes"),
        (_pax(path="p") + FILE + END + b"\0", "end of archive is 1025 zero bytes"),
        (_pax(path="p") + _hdr(size=4000) + END, "runs past the end"),
        (
            _pax(path="p") + FILE + _pax(b"g", comment="c") + END,
            "byte 2048 has no member",
        ),
        (
            _raw_pax(b"10 path=a\n")[:522] + b"11 uid=abc\n" + b"\0" * 491 + FILE + END,
            "header at byte 0: data in the block padding",
        ),
        (
            _pax(path="p") + _hdr(size=3) + b"abc" + b"x" + b"\0" * 508 + END,
            "header at byte 1024: data in the block padding",
        ),
    ],
    ids=[
        "empty",
        "zero-blocks",
        "dangling-x",
        "junk",
        "short-end",
        "unaligned",
        "cut",
        "dangling-g",
        "smuggled-pax-record",
        "file-padding",
    ],
)
def test_a_malformed_archive_is_refused(tmp_path, raw, message):
    with pytest.raises(ValueError, match=message):
        _check(tmp_path, raw)


def test_what_tarfile_cannot_read_is_refused(tmp_path):
    # A sparse 1.0 member whose map tarfile cannot parse: the walk accepts
    # the headers, tarfile refuses the member.
    sparse = {
        "GNU.sparse.major": "1",
        "GNU.sparse.minor": "0",
        "GNU.sparse.realsize": "4",
    }
    with pytest.raises(ValueError, match="tarfile cannot read it"):
        _check(tmp_path, _pax(**sparse) + FILE + END)


def test_a_missing_or_non_gzip_file_is_refused(tmp_path):
    with pytest.raises(ValueError, match="unreadable: .*No such file"):
        check_sdist_pax.check(str(tmp_path / "dist" / "*.tar.gz"))
    plain = tmp_path / "plain.tar.gz"
    plain.write_bytes(_pax(path="p") + FILE + END)
    with pytest.raises(ValueError, match="unreadable: Not a gzipped file"):
        check_sdist_pax.check(str(plain))


def test_main_refuses_no_sdist(capsys):
    assert check_sdist_pax.main([]) == 2
    assert "no sdist given" in capsys.readouterr().err
