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

# Blocks of _tar(PAX_FORMAT, pax): 0 the directory's x header, 1 its record,
# 2 the directory, 3 the file's x header, 4 its record, 5 the file, 6 its body.
FILE_X, FILE_HEADER = 3 * 512, 5 * 512


def _tar(fmt: int, pax: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=fmt) as archive:
        for name in ("pkg-1.0/", "pkg-1.0/PKG-INFO"):
            info = tarfile.TarInfo(name)
            body = b"" if name.endswith("/") else b"Metadata-Version: 2.4\n"
            info.type = tarfile.DIRTYPE if not body else tarfile.REGTYPE
            info.size = len(body)
            info.pax_headers = dict(pax or {})
            archive.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


def _pax() -> bytearray:
    return bytearray(_tar(tarfile.PAX_FORMAT, {"comment": "pax"}))


def _resum(raw: bytearray, at: int) -> bytes:
    """Recompute the header checksum at ``at`` after editing the header."""
    raw[at + 148 : at + 156] = b" " * 8
    raw[at + 148 : at + 156] = b"%06o\0 " % sum(raw[at : at + 512])
    return bytes(raw)


def _check(tmp_path: Path, raw: bytes) -> int:
    path = tmp_path / "pkg-1.0.tar.gz"
    path.write_bytes(gzip.compress(raw))
    return check_sdist_pax.check(str(path))


def test_a_pax_sdist_passes(tmp_path):
    assert _check(tmp_path, bytes(_pax())) == 2


def test_a_gnu_or_plain_ustar_sdist_is_refused(tmp_path):
    with pytest.raises(ValueError, match=r"b'ustar  \\x00' header, not pax"):
        _check(tmp_path, _tar(tarfile.GNU_FORMAT))
    with pytest.raises(ValueError, match="plain ustar, no pax extended header"):
        _check(tmp_path, _tar(tarfile.USTAR_FORMAT))


def test_a_gnu_extension_type_under_posix_magic_is_refused(tmp_path):
    raw = _pax()
    raw[FILE_X + 156] = ord("L")  # GNU long-name record in place of the x header
    with pytest.raises(ValueError, match="header type 'L' is not POSIX"):
        _check(tmp_path, _resum(raw, FILE_X))


def test_an_archive_not_read_to_its_end_is_refused(tmp_path):
    # A bad checksum past the first member: tarfile stops there silently.
    raw = _pax()
    raw[FILE_X + 1] ^= 1
    with pytest.raises(
        ValueError, match=f"not read to its end: invalid at byte {FILE_X}"
    ):
        _check(tmp_path, bytes(raw))
    for tail in (b"junk", b"\0"):
        with pytest.raises(ValueError, match="not read to its end"):
            _check(tmp_path, bytes(_pax()) + tail)


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda raw: raw[: FILE_HEADER + 512 + 4], "unexpected end of data"),
        (lambda raw: b"", "empty file"),
        (lambda raw: raw[:1024] + b"\0" * 1024, "end of file header"),
    ],
    ids=["truncated-member", "empty", "dangling-pax-header"],
)
def test_an_unreadable_archive_is_refused(tmp_path, edit, message):
    with pytest.raises(ValueError, match=f"unreadable: {message}"):
        _check(tmp_path, edit(bytes(_pax())))


def test_a_bad_header_after_a_pax_header_is_refused(tmp_path):
    raw = _pax()
    raw[FILE_HEADER + 1] ^= 1
    with pytest.raises(ValueError, match="unreadable: bad checksum"):
        _check(tmp_path, bytes(raw))


def test_a_malformed_pax_record_is_refused(tmp_path):
    raw = _pax()
    raw[512 : 512 + 3] = b"99 "  # the first record's length overruns
    with pytest.raises(ValueError, match="unreadable: invalid header"):
        _check(tmp_path, bytes(raw))


def test_a_negative_size_is_refused(tmp_path):
    raw = _pax()
    raw[FILE_HEADER + 124 : FILE_HEADER + 136] = b"-1000".ljust(11, b" ") + b"\0"
    with pytest.raises(ValueError, match="unreadable: invalid offset"):
        _check(tmp_path, _resum(raw, FILE_HEADER))


def test_a_missing_or_non_gzip_file_is_refused(tmp_path):
    with pytest.raises(ValueError, match="unreadable: .*No such file"):
        check_sdist_pax.check(str(tmp_path / "dist" / "*.tar.gz"))
    plain = tmp_path / "plain.tar.gz"
    plain.write_bytes(bytes(_pax()))
    with pytest.raises(ValueError, match="unreadable: Not a gzipped file"):
        check_sdist_pax.check(str(plain))


def test_main_refuses_no_sdist(capsys):
    assert check_sdist_pax.main([]) == 2
    assert "no sdist given" in capsys.readouterr().err
