"""Hardening and mutation-grade boundary tests for src/security.py."""

from __future__ import annotations

import io
import os
import stat
import zipfile
from pathlib import Path

import pytest

import security
from security import (
    ArchiveLimitError,
    PathTraversalError,
    SecurityError,
    ZipSlipError,
    _is_symlink_or_junction,
    _is_windows_reserved_name,
    is_symlink_or_junction,
    resolve_within_root,
    safe_extract_zip,
    validate_safe_filename,
    validate_safe_identifier,
)


# ---------------------------------------------------------------------------
# _is_symlink_or_junction / is_symlink_or_junction
# ---------------------------------------------------------------------------


def test_is_symlink_or_junction_exports_and_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "is_symlink_or_junction" in security.__all__
    assert "_is_symlink_or_junction" in security.__all__

    regular = tmp_path / "regular.txt"
    regular.write_text("ok", encoding="utf-8")
    assert is_symlink_or_junction(regular) is False
    assert _is_symlink_or_junction(str(regular)) is False
    assert is_symlink_or_junction(tmp_path / "missing") is False

    # Symlink branch
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == regular)
    assert is_symlink_or_junction(regular) is True
    assert _is_symlink_or_junction(regular) is True

    # Junction branch when is_symlink is False
    monkeypatch.setattr(Path, "is_symlink", lambda self: False)
    monkeypatch.setattr(os.path, "isjunction", lambda p: Path(p) == regular, raising=False)
    assert is_symlink_or_junction(regular) is True
    assert is_symlink_or_junction(tmp_path) is False

    # Junction raises OSError -> False
    def _boom(_p: object) -> bool:
        raise OSError("denied")

    monkeypatch.setattr(os.path, "isjunction", _boom, raising=False)
    assert is_symlink_or_junction(regular) is False

    # os.path.isjunction absent -> False
    monkeypatch.setattr(os.path, "isjunction", None, raising=False)
    assert is_symlink_or_junction(regular) is False


# ---------------------------------------------------------------------------
# Windows reserved names, superscript digits, trailing dots/spaces, '.' segs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reserved",
    [
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        "CLOCK$",
        *(f"COM{i}" for i in range(0, 10)),
        *(f"LPT{i}" for i in range(0, 10)),
        "NUL.txt",
        "nul.tar.gz",
        "COM\u00b9",
        "COM\u00b9.log",
        "COM\u00b2.txt",
        "COM\u00b3",
        "LPT\u00b9.dat",
        "LPT\u00b2",
        "lpt\u00b3.log",
        "conin$.txt",
        "conout$.log",
        "clock$.bin",
        "CON .txt",
        "NUL:stream",
        "NUL.txt:ads",
        "CON..",
    ],
)
def test_is_windows_reserved_name_detects_all_variants(reserved: str) -> None:
    assert _is_windows_reserved_name(reserved) is True


@pytest.mark.parametrize("safe_name", ["CONSOLE", "COM10", "LPT10", "foo.NUL", "CLOCK", "normal.txt", ""])
def test_is_windows_reserved_name_allows_safe_names(safe_name: str) -> None:
    assert _is_windows_reserved_name(safe_name) is False


@pytest.mark.parametrize(
    "bad_part",
    [
        "NUL.txt",
        "COM\u00b9.log",
        "COM\u00b2.txt",
        "COM\u00b3.cfg",
        "LPT0.log",
        "COM0.log",
        "CONIN$",
        "CONOUT$",
        "CLOCK$",
        "sub/PRN.txt",
        "sub\\COM\u00b9.log",
        ".",
        "..",
        "a/./b",
        "a\\.\\b",
        "a/../b",
        "foo.",
        "foo ",
        "sub/foo.",
        "sub/foo ",
        "",
        "   ",
        "a\x00b",
        "a\x1fb",
        "a\x7fb",
        "/abs/path",
        "\\unc\\path",
        "C:rel",
        "file:ads",
    ],
)
def test_resolve_within_root_and_zip_reject_reserved_dots_and_trailing(tmp_path: Path, bad_part: str) -> None:
    with pytest.raises(PathTraversalError):
        resolve_within_root(tmp_path, bad_part)

    if "\x00" not in bad_part:
        archive = tmp_path / "bad.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(bad_part, b"x")
        with pytest.raises(ZipSlipError):
            safe_extract_zip(archive, tmp_path / "out")


@pytest.mark.parametrize(
    "bad_name",
    [
        "NUL.txt",
        "COM\u00b9.log",
        "COM\u00b2",
        "COM\u00b3",
        "COM0",
        "LPT0",
        "CONIN$",
        "CONOUT$",
        "CLOCK$",
        ".",
        "..",
        "foo.",
        "foo ",
        "",
        "a\x00b",
        "a\x1fb",
        "a\x7fb",
        "a/b",
        "a\\b",
        "a:b",
    ],
)
def test_validate_identifier_and_filename_reject_hardened_cases(bad_name: str) -> None:
    with pytest.raises(SecurityError):
        validate_safe_identifier(bad_name)
    with pytest.raises(SecurityError):
        validate_safe_filename(bad_name)


def test_validate_identifier_and_filename_exact_boundaries() -> None:
    # Identifier: 1..64 chars
    assert validate_safe_identifier("a") == "a"
    assert validate_safe_identifier("a" * 64) == "a" * 64
    with pytest.raises(SecurityError):
        validate_safe_identifier("a" * 65)
    with pytest.raises(SecurityError):
        validate_safe_identifier(123)  # type: ignore[arg-type]
    with pytest.raises(SecurityError):
        validate_safe_identifier("a..b")

    # Filename: 1..128 chars, extension normalization
    assert validate_safe_filename("a") == "a"
    assert validate_safe_filename("a" * 128) == "a" * 128
    with pytest.raises(SecurityError):
        validate_safe_filename("a" * 129)
    with pytest.raises(SecurityError):
        validate_safe_filename(123)  # type: ignore[arg-type]
    assert validate_safe_filename("Mod.JAR", allowed_extensions=["jar"]) == "Mod.JAR"
    assert validate_safe_filename("Mod.jar", allowed_extensions=[".JAR"]) == "Mod.jar"
    with pytest.raises(SecurityError):
        validate_safe_filename("Mod.exe", allowed_extensions=[".jar"])
    with pytest.raises(SecurityError):
        validate_safe_filename("Mod.jar", allowed_extensions=[])
    with pytest.raises(SecurityError):
        validate_safe_filename("Mod.jar", allowed_extensions=["   "])
    with pytest.raises(SecurityError):
        validate_safe_filename("Mod.jar", allowed_extensions=[123])  # type: ignore[list-item]


# ---------------------------------------------------------------------------
# resolve_within_root: symlink/junction segments and input validation
# ---------------------------------------------------------------------------


def test_resolve_within_root_rejects_symlink_or_junction_segments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    leaf = sub / "file.txt"
    leaf.write_text("hi", encoding="utf-8")

    # Valid without symlinks
    assert resolve_within_root(tmp_path, "sub", "file.txt") == leaf.resolve()
    assert resolve_within_root(str(tmp_path), Path("sub/new.txt")) == (sub / "new.txt").resolve()

    real_check = security._is_symlink_or_junction

    # Intermediate segment is symlink/junction
    monkeypatch.setattr(
        security,
        "_is_symlink_or_junction",
        lambda p: True if Path(p) == sub.resolve() else real_check(p),
    )
    with pytest.raises(PathTraversalError, match="symlink"):
        resolve_within_root(tmp_path, "sub", "file.txt")
    with pytest.raises(PathTraversalError, match="symlink"):
        resolve_within_root(tmp_path, "sub", "uncreated.txt")

    # Leaf segment is symlink/junction
    monkeypatch.setattr(
        security,
        "_is_symlink_or_junction",
        lambda p: True if Path(p) == leaf.resolve() else real_check(p),
    )
    with pytest.raises(PathTraversalError, match="symlink"):
        resolve_within_root(tmp_path, "sub", "file.txt")


def test_resolve_within_root_invalid_arguments(tmp_path: Path) -> None:
    with pytest.raises(PathTraversalError):
        resolve_within_root(123, "a.txt")  # type: ignore[arg-type]
    with pytest.raises(PathTraversalError):
        resolve_within_root(b"/tmp", "a.txt")  # type: ignore[arg-type]
    with pytest.raises(PathTraversalError):
        resolve_within_root("", "a.txt")
    with pytest.raises(PathTraversalError):
        resolve_within_root(f"{tmp_path}\x01", "a.txt")
    with pytest.raises(PathTraversalError):
        resolve_within_root(tmp_path)
    with pytest.raises(PathTraversalError):
        resolve_within_root(tmp_path, 123)  # type: ignore[arg-type]
    with pytest.raises(PathTraversalError):
        resolve_within_root(tmp_path, b"a.txt")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# safe_extract_zip: uncreated dest_dir under symlink parent & member types
# ---------------------------------------------------------------------------


def test_safe_extract_zip_rejects_uncreated_dest_dir_under_symlink_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "ok.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("hello.txt", b"hello")

    symlink_parent = tmp_path / "link_parent"
    symlink_parent.mkdir()
    uncreated_dest = symlink_parent / "nested" / "dest"

    real_check = security._is_symlink_or_junction
    monkeypatch.setattr(
        security,
        "_is_symlink_or_junction",
        lambda p: True if Path(p) == symlink_parent else real_check(p),
    )

    with pytest.raises(ZipSlipError, match="symlink or junction"):
        safe_extract_zip(archive, uncreated_dest)
    # Must fail BEFORE creating dest_dir
    assert not uncreated_dest.exists()
    assert not (symlink_parent / "nested").exists()


def test_safe_extract_zip_rejects_symlink_dest_dir_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "ok.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("hello.txt", b"hello")

    dest = tmp_path / "dest_link"
    dest.mkdir()
    real_check = security._is_symlink_or_junction
    monkeypatch.setattr(
        security,
        "_is_symlink_or_junction",
        lambda p: True if Path(p) == dest else real_check(p),
    )
    with pytest.raises(ZipSlipError, match="symlink or junction"):
        safe_extract_zip(archive, dest)


def test_safe_extract_zip_dir_entries_and_invalid_archive(tmp_path: Path) -> None:
    archive = tmp_path / "dirs.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        dir_info = zipfile.ZipInfo("folder/")
        dir_info.external_attr = (stat.S_IFDIR | 0o755) << 16
        zf.writestr(dir_info, b"")
        file_info = zipfile.ZipInfo("folder/item.txt")
        file_info.external_attr = (stat.S_IFREG | 0o644) << 16
        zf.writestr(file_info, b"data")

    dest = tmp_path / "out"
    extracted = safe_extract_zip(archive, dest)
    assert extracted == [(dest / "folder" / "item.txt").resolve()]
    assert (dest / "folder").is_dir()

    bad_zip = tmp_path / "not_a_zip.zip"
    bad_zip.write_bytes(b"not a zip")
    with pytest.raises(SecurityError, match="Invalid or unreadable"):
        safe_extract_zip(bad_zip, tmp_path / "out_bad")


def test_safe_extract_zip_rejects_symlink_reparse_and_special_members(tmp_path: Path) -> None:
    cases = [
        ("sym.txt", (stat.S_IFLNK | 0o777) << 16, "POSIX symlink"),
        ("fifo", (stat.S_IFIFO | 0o600) << 16, "special file"),
        ("win_reparse", 0x0400, "Windows symlink"),
    ]
    for idx, (name, ext_attr, pattern) in enumerate(cases):
        zpath = tmp_path / f"m_{idx}.zip"
        info = zipfile.ZipInfo(name)
        info.external_attr = ext_attr
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr(info, b"x")
        with pytest.raises(ZipSlipError, match=pattern):
            safe_extract_zip(zpath, tmp_path / f"out_{idx}")


# ---------------------------------------------------------------------------
# safe_extract_zip: exact numerical boundaries (mutation-grade)
# ---------------------------------------------------------------------------


def test_safe_extract_zip_limit_argument_validation(tmp_path: Path) -> None:
    archive = tmp_path / "empty.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.txt", b"")

    for bad_kwargs in (
        {"max_files": 0},
        {"max_files": -1},
        {"max_files": True},
        {"max_files": 1.5},
        {"max_total_bytes": -1},
        {"max_total_bytes": True},
        {"max_total_bytes": 1.5},
        {"max_single_file_bytes": -1},
        {"max_single_file_bytes": True},
        {"max_single_file_bytes": 1.5},
        {"max_ratio": 0},
        {"max_ratio": 0.0},
        {"max_ratio": -1.0},
        {"max_ratio": float("nan")},
        {"max_ratio": float("inf")},
        {"max_ratio": float("-inf")},
        {"max_ratio": True},
        {"max_ratio": "10"},
    ):
        with pytest.raises(ArchiveLimitError):
            safe_extract_zip(archive, tmp_path / "out", **bad_kwargs)  # type: ignore[arg-type]


def test_safe_extract_zip_exact_max_files_boundary(tmp_path: Path) -> None:
    archive = tmp_path / "two.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.txt", b"1")
        zf.writestr("b.txt", b"2")

    # Exact boundary: 2 == max_files passes
    extracted = safe_extract_zip(archive, tmp_path / "ok", max_files=2)
    assert len(extracted) == 2

    # One over boundary: 2 > 1 fails
    with pytest.raises(ArchiveLimitError, match="max_files"):
        safe_extract_zip(archive, tmp_path / "fail", max_files=1)


def test_safe_extract_zip_exact_single_and_total_byte_boundaries(tmp_path: Path) -> None:
    # Empty file allowed when limits are 0
    z_zero = tmp_path / "zero.zip"
    with zipfile.ZipFile(z_zero, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("empty.txt", b"")
    extracted_zero = safe_extract_zip(
        z_zero, tmp_path / "out_zero", max_single_file_bytes=0, max_total_bytes=0
    )
    assert len(extracted_zero) == 1
    assert extracted_zero[0].read_bytes() == b""

    # Exact single file size boundary (10 bytes)
    z_single = tmp_path / "single.zip"
    with zipfile.ZipFile(z_single, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("ten.bin", b"x" * 10)
    extracted_10 = safe_extract_zip(
        z_single, tmp_path / "out_10", max_single_file_bytes=10, max_total_bytes=10
    )
    assert extracted_10[0].read_bytes() == b"x" * 10
    with pytest.raises(ArchiveLimitError, match="declared size"):
        safe_extract_zip(z_single, tmp_path / "out_9", max_single_file_bytes=9, max_total_bytes=100)

    # Exact total bytes boundary across 2 files (6 + 4 == 10)
    z_total = tmp_path / "total.zip"
    with zipfile.ZipFile(z_total, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("a.bin", b"a" * 6)
        zf.writestr("b.bin", b"b" * 4)
    extracted_tot = safe_extract_zip(
        z_total, tmp_path / "out_tot_10", max_single_file_bytes=6, max_total_bytes=10
    )
    assert len(extracted_tot) == 2
    with pytest.raises(ArchiveLimitError, match="declared total size"):
        safe_extract_zip(z_total, tmp_path / "out_tot_9", max_single_file_bytes=6, max_total_bytes=9)


def test_safe_extract_zip_exact_max_ratio_and_zero_compress_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    z_ratio = tmp_path / "ratio.zip"
    with zipfile.ZipFile(z_ratio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("rep.bin", b"A" * 1000)

    with zipfile.ZipFile(z_ratio, "r") as zf:
        info = zf.infolist()[0]
        exact_ratio = info.file_size / info.compress_size

    # Exact ratio boundary succeeds
    extracted = safe_extract_zip(z_ratio, tmp_path / "out_exact", max_ratio=exact_ratio)
    assert len(extracted) == 1

    # Slightly below exact ratio fails
    with pytest.raises(ArchiveLimitError, match="max_ratio"):
        safe_extract_zip(z_ratio, tmp_path / "out_tight", max_ratio=exact_ratio - 1e-6)

    # compress_size == 0 with file_size > 0 must raise ArchiveLimitError
    class _FakeZipFile:
        def __init__(self, infos: list[zipfile.ZipInfo], streams: dict[str, bytes]) -> None:
            self._infos = infos
            self._streams = streams

        def __enter__(self) -> "_FakeZipFile":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def infolist(self) -> list[zipfile.ZipInfo]:
            return self._infos

        def open(self, info: zipfile.ZipInfo, mode: str = "r") -> io.BytesIO:
            return io.BytesIO(self._streams[info.filename])

    bad_zero_comp = zipfile.ZipInfo("zero_comp.bin")
    bad_zero_comp.file_size = 10
    bad_zero_comp.compress_size = 0
    monkeypatch.setattr(zipfile, "ZipFile", lambda *_a, **_kw: _FakeZipFile([bad_zero_comp], {"zero_comp.bin": b"x" * 10}))
    with pytest.raises(ArchiveLimitError, match="zero compressed size"):
        safe_extract_zip(z_ratio, tmp_path / "out_zero_comp")

    # Negative file_size or compress_size must raise ArchiveLimitError
    neg_info = zipfile.ZipInfo("neg.bin")
    neg_info.file_size = -1
    neg_info.compress_size = 1
    monkeypatch.setattr(zipfile, "ZipFile", lambda *_a, **_kw: _FakeZipFile([neg_info], {"neg.bin": b""}))
    with pytest.raises(ArchiveLimitError, match="negative size"):
        safe_extract_zip(z_ratio, tmp_path / "out_neg_file")

    neg_comp = zipfile.ZipInfo("negc.bin")
    neg_comp.file_size = 1
    neg_comp.compress_size = -1
    monkeypatch.setattr(zipfile, "ZipFile", lambda *_a, **_kw: _FakeZipFile([neg_comp], {"negc.bin": b"a"}))
    with pytest.raises(ArchiveLimitError, match="negative size"):
        safe_extract_zip(z_ratio, tmp_path / "out_neg_comp")

    # Streamed expansion beyond declared file_size unlinks partial file
    spoof = zipfile.ZipInfo("spoof.bin")
    spoof.file_size = 4
    spoof.compress_size = 4
    monkeypatch.setattr(zipfile, "ZipFile", lambda *_a, **_kw: _FakeZipFile([spoof], {"spoof.bin": b"A" * 16}))
    out_spoof = tmp_path / "out_spoof"
    with pytest.raises(ArchiveLimitError, match="expanded beyond declared size"):
        safe_extract_zip(z_ratio, out_spoof)
    assert not (out_spoof / "spoof.bin").exists()


# ---------------------------------------------------------------------------
# Additional boundary & error-message assertions for mutation coverage
# ---------------------------------------------------------------------------


def test_space_not_treated_as_control_char_and_nonexistent_root_allowed(tmp_path: Path) -> None:
    assert security._contains_control_chars(" ") is False
    assert security._contains_control_chars("\x1f") is True
    assert security._contains_control_chars("\x7f") is True

    # Non-existent base_dir and interior spaces must resolve cleanly (strict=False, ord(' ') == 32)
    missing_root = tmp_path / "not created yet"
    resolved = resolve_within_root(missing_root, "my folder", "my file.txt")
    assert resolved == (missing_root / "my folder" / "my file.txt").resolve(strict=False)


def test_empty_and_control_char_error_messages_are_specific(tmp_path: Path) -> None:
    with pytest.raises(PathTraversalError, match="must not be empty"):
        resolve_within_root(tmp_path, "   ")
    with pytest.raises(PathTraversalError, match="must not be empty"):
        resolve_within_root(tmp_path, "")

    for bad in ("", "a\x00b", "a\x1fb"):
        with pytest.raises(SecurityError, match="non-empty and contain no control characters"):
            validate_safe_identifier(bad)
        with pytest.raises(SecurityError, match="non-empty and contain no control characters"):
            validate_safe_filename(bad)


def test_safe_extract_zip_max_files_equal_one_succeeds(tmp_path: Path) -> None:
    archive = tmp_path / "one.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("only.txt", b"ok")
    extracted = safe_extract_zip(archive, tmp_path / "out_one", max_files=1)
    assert len(extracted) == 1
    assert extracted[0].read_bytes() == b"ok"
