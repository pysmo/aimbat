"""Unit tests for aimbat.utils._sampledata."""

import io
import stat
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from aimbat.utils._sampledata import (
    _DOWNLOAD_TIMEOUT_SECONDS,
    _SAMPLEDATA_SRC,
    _check_safe_to_delete,
    delete_sampledata,
    download_sampledata,
)


class _FakeResponse(io.BytesIO):
    """A `BytesIO` usable as a context manager, standing in for `urlopen`'s response."""

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


def _make_zip_bytes(filenames: list[str]) -> bytes:
    """Return the bytes of a ZIP archive containing empty files with the given names.

    Args:
        filenames (list[str]): List of filenames to include in the ZIP.

    Returns:
        bytes: The bytes of the ZIP archive.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w") as zf:
        for name in filenames:
            zf.writestr(name, b"")
    return buf.getvalue()


@pytest.fixture()
def sampledata_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point settings.sampledata_dir at a temp directory for each test.

    Args:
        tmp_path (Path): Temporary directory path.
        monkeypatch (pytest.MonkeyPatch): Fixture to mock objects/attributes.

    Returns:
        Path: The temporary sample data directory.
    """
    d = tmp_path / "sample-data"
    import aimbat

    monkeypatch.setattr(aimbat.settings, "sampledata_dir", d)
    return d


class TestCheckSafeToDelete:
    """Tests for the `_check_safe_to_delete` guard."""

    def test_rejects_filesystem_root(self) -> None:
        """Verifies the filesystem root itself is rejected."""
        with pytest.raises(ValueError, match="does not look like"):
            _check_safe_to_delete(Path(Path.home().anchor))

    def test_rejects_own_home_directory(self) -> None:
        """Verifies the current user's home directory is rejected."""
        with pytest.raises(ValueError, match="does not look like"):
            _check_safe_to_delete(Path.home())

    def test_rejects_sibling_home_directory(self) -> None:
        """Verifies another user's home directory (a sibling of ours) is rejected.

        Regression test: a fixed path-depth check alone lets a 3-component
        path like `/home/someone-else` through, since it isn't the *current*
        user's home directory. Any direct child of the home root must be
        rejected regardless of whose name it is.
        """
        sibling = Path.home().parent / "someone-else"
        with pytest.raises(ValueError, match="does not look like"):
            _check_safe_to_delete(sibling)

    def test_rejects_shallow_path(self) -> None:
        """Verifies a suspiciously shallow path (e.g. `/tmp`) is rejected."""
        with pytest.raises(ValueError, match="does not look like"):
            _check_safe_to_delete(Path(Path.home().anchor) / "tmp")

    def test_accepts_ordinary_nested_path(self, tmp_path: Path) -> None:
        """Verifies a normal, deeply-nested sample data path is accepted."""
        _check_safe_to_delete(tmp_path / "sample-data")


class TestDeleteSampledata:
    """Tests for the delete_sampledata function."""

    def test_removes_directory(self, sampledata_dir: Path) -> None:
        """Verifies that the sample data directory is removed.

        Args:
            sampledata_dir (Path): The sample data directory.
        """
        sampledata_dir.mkdir()
        (sampledata_dir / "file.txt").write_text("x")
        delete_sampledata()
        assert not sampledata_dir.exists()

    def test_raises_if_dir_missing(self, sampledata_dir: Path) -> None:
        """Verifies that FileNotFoundError is raised if the directory is missing.

        Args:
            sampledata_dir (Path): The sample data directory.
        """
        assert not sampledata_dir.exists()
        with pytest.raises(FileNotFoundError):
            delete_sampledata()


class TestDownloadSampledata:
    """Tests for the download_sampledata function."""

    def _mock_urlopen(self, filenames: list[str]) -> MagicMock:
        """Return a context-manager mock that yields ZIP bytes for urlopen.

        Wraps the bytes in a real `BytesIO` (rather than a bare `.read()`
        stub) so `shutil.copyfileobj`'s chunked `read(size)` calls behave
        like a real response stream and hit EOF correctly.

        Args:
            filenames (list[str]): List of filenames for the mock ZIP.

        Returns:
            MagicMock: A mock object behaving like urlopen's return value.
        """
        mock_resp = _FakeResponse(_make_zip_bytes(filenames))
        mock_urlopen = MagicMock(return_value=mock_resp)
        return mock_urlopen

    def test_extracts_files(self, sampledata_dir: Path) -> None:
        """Verifies that files are extracted to the sample data directory.

        Args:
            sampledata_dir (Path): The sample data directory.
        """
        mock_urlopen = self._mock_urlopen(["data/file1.sac", "data/file2.sac"])
        with patch("aimbat.utils._sampledata.urlopen", mock_urlopen):
            download_sampledata()
        assert sampledata_dir.exists()

    def test_raises_if_dir_non_empty(self, sampledata_dir: Path) -> None:
        """Verifies that FileExistsError is raised if the directory is not empty.

        Args:
            sampledata_dir (Path): The sample data directory.
        """
        sampledata_dir.mkdir()
        (sampledata_dir / "existing.txt").write_text("x")
        mock_urlopen = self._mock_urlopen(["data/file.sac"])
        with (
            patch("aimbat.utils._sampledata.urlopen", mock_urlopen),
            pytest.raises(FileExistsError),
        ):
            download_sampledata()
        mock_urlopen.assert_not_called()

    def test_force_overwrites_existing(self, sampledata_dir: Path) -> None:
        """Verifies that existing files are overwritten when force=True.

        Args:
            sampledata_dir (Path): The sample data directory.
        """
        sampledata_dir.mkdir()
        (sampledata_dir / "old.txt").write_text("old")
        mock_urlopen = self._mock_urlopen(["data/new.sac"])
        with patch("aimbat.utils._sampledata.urlopen", mock_urlopen):
            download_sampledata(force=True)
        assert not (sampledata_dir / "old.txt").exists()

    def test_empty_dir_not_blocked(self, sampledata_dir: Path) -> None:
        """Verifies that an existing empty directory does not block download.

        Args:
            sampledata_dir (Path): The sample data directory.
        """
        sampledata_dir.mkdir()
        mock_urlopen = self._mock_urlopen(["data/file.sac"])
        with patch("aimbat.utils._sampledata.urlopen", mock_urlopen):
            download_sampledata()
        mock_urlopen.assert_called_once()

    def test_skips_symlink_entries(self, sampledata_dir: Path) -> None:
        """Verifies a symlink entry in the archive is skipped, not materialised.

        Regression test: a zip entry with a symlink `external_attr` must not
        be extracted as a symlink on disk, even though a regular file with
        the same name elsewhere in the archive still is.
        """
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w") as zf:
            zf.writestr("data/file.sac", b"")
            link_info = zipfile.ZipInfo("data/evil-link")
            link_info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(link_info, "/etc/passwd")
        mock_resp = _FakeResponse(buf.getvalue())
        mock_urlopen = MagicMock(return_value=mock_resp)

        with patch("aimbat.utils._sampledata.urlopen", mock_urlopen):
            download_sampledata()

        assert (sampledata_dir / "data" / "file.sac").exists()
        assert not (sampledata_dir / "data" / "evil-link").exists()

    def test_urlopen_called_with_src(self, sampledata_dir: Path) -> None:
        """Verifies that urlopen is called with the sample data source URL and a timeout.

        Args:
            sampledata_dir (Path): The sample data directory.
        """
        mock_urlopen = self._mock_urlopen(["data/file.sac"])
        with patch("aimbat.utils._sampledata.urlopen", mock_urlopen):
            download_sampledata()
        mock_urlopen.assert_called_once_with(
            _SAMPLEDATA_SRC, timeout=_DOWNLOAD_TIMEOUT_SECONDS
        )
