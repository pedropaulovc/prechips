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


def _sdist(tmp_path: Path, raw: bytes) -> str:
    path = tmp_path / "pkg-1.0.tar.gz"
    path.write_bytes(gzip.compress(raw))
    return str(path)


def test_a_pax_sdist_passes(tmp_path):
    raw = _tar(tarfile.PAX_FORMAT, {"path": "pkg-1.0/PKG-INFO"})
    assert check_sdist_pax.check(_sdist(tmp_path, raw)) == 2


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (_tar(tarfile.GNU_FORMAT), r"b'ustar  \\x00' header, not pax"),
        (_tar(tarfile.USTAR_FORMAT), "plain ustar, no pax extended header"),
        (b"", "truncated at byte 0"),
        (b"\0" * 1024, "no members"),
        (b"\0" * 1025, "end of archive is not two or more zero"),
    ],
    ids=["gnu", "plain-ustar", "empty", "zero-blocks-only", "unaligned-tail"],
)
def test_a_non_pax_or_malformed_sdist_is_refused(tmp_path, raw, message):
    with pytest.raises(ValueError, match=message):
        check_sdist_pax.check(_sdist(tmp_path, raw))


def test_a_truncated_member_or_end_is_refused(tmp_path):
    raw = _tar(tarfile.PAX_FORMAT, {"path": "pkg-1.0/PKG-INFO"})
    end = len(raw.rstrip(b"\0"))
    with pytest.raises(ValueError, match="runs past the end|truncated"):
        check_sdist_pax.check(_sdist(tmp_path, raw[: end - 4]))
    (tmp_path / "tail").mkdir()
    with pytest.raises(ValueError, match="end of archive is not two or more zero"):
        check_sdist_pax.check(_sdist(tmp_path / "tail", raw + b"junk"))


def test_a_gnu_extension_type_under_posix_magic_is_refused(tmp_path):
    raw = bytearray(_tar(tarfile.PAX_FORMAT, {"path": "pkg-1.0/PKG-INFO"}))
    raw[156] = ord("L")  # GNU long-name record type on the first header
    with pytest.raises(ValueError, match="header type 'L' is not POSIX"):
        check_sdist_pax.check(_sdist(tmp_path, bytes(raw)))


def test_a_bad_checksum_after_the_first_header_is_refused(tmp_path):
    raw = bytearray(_tar(tarfile.PAX_FORMAT, {"path": "pkg-1.0/PKG-INFO"}))
    # x + record, the directory, x + record: the file's header is block 5.
    assert raw[5 * 512 : 5 * 512 + 16].startswith(b"pkg-1.0/PKG-INFO")
    raw[5 * 512 + 1] ^= 1
    with pytest.raises(ValueError, match="bad checksum"):
        check_sdist_pax.check(_sdist(tmp_path, bytes(raw)))


def test_a_malformed_or_dangling_pax_header_is_refused(tmp_path):
    raw = bytearray(_tar(tarfile.PAX_FORMAT, {"path": "pkg-1.0/"}))
    raw[512 : 512 + 3] = b"99 "  # the first record's length overruns
    with pytest.raises(ValueError, match="malformed pax record"):
        check_sdist_pax.check(_sdist(tmp_path, bytes(raw)))
    (tmp_path / "dangling").mkdir()
    good = _tar(tarfile.PAX_FORMAT, {"path": "pkg-1.0/"})
    pax_only = good[:1024] + b"\0" * 1024  # the first x header and its record
    with pytest.raises(ValueError, match="describes no member"):
        check_sdist_pax.check(_sdist(tmp_path / "dangling", pax_only))


def test_main_refuses_no_sdist(capsys):
    assert check_sdist_pax.main([]) == 2
    assert "no sdist given" in capsys.readouterr().err


def test_a_signed_or_non_octal_size_is_refused(tmp_path):
    raw = bytearray(_tar(tarfile.PAX_FORMAT, {"path": "pkg-1.0/PKG-INFO"}))
    raw[124:136] = b"-1000".ljust(11, b" ") + b"\0"
    with pytest.raises(ValueError, match="size b'-1000'"):
        check_sdist_pax.check(_sdist(tmp_path, bytes(raw)))


def test_a_missing_or_non_gzip_file_is_refused(tmp_path):
    with pytest.raises(ValueError, match="unreadable"):
        check_sdist_pax.check(str(tmp_path / "dist" / "*.tar.gz"))
    plain = tmp_path / "plain.tar.gz"
    plain.write_bytes(_tar(tarfile.PAX_FORMAT, {"path": "x"}))
    with pytest.raises(ValueError, match="unreadable"):
        check_sdist_pax.check(str(plain))
