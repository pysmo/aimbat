"""Unit tests for aimbat.io._sac."""

from pathlib import Path

import numpy as np
import pytest
from pandas import Timedelta, Timestamp

from pysmo.classes import SAC

from aimbat.io import DataType, SeismogramReadContext
from aimbat.io.sac import (
    create_event_from_sacfile,
    create_seismogram_from_sacfile,
    create_sensor_from_sacfile,
    read_seismogram_data_from_sacfile,
    write_seismogram_data_to_sacfile,
)


def _sac_context(path: Path) -> SeismogramReadContext:
    return SeismogramReadContext(str(path), DataType.SAC)


# ===================================================================
# read / write seismogram data
# ===================================================================


class TestReadSeismogramData:
    """Tests for reading seismogram data from SAC files."""

    def test_returns_ndarray(self, sac_file_good: Path) -> None:
        """Verifies that reading data returns a numpy ndarray.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        data = read_seismogram_data_from_sacfile(_sac_context(sac_file_good))
        assert isinstance(data, np.ndarray)

    def test_matches_pysmo_data(self, sac_file_good: Path) -> None:
        """Verifies that the read data match data read by pysmo.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        expected = SAC.from_file(sac_file_good).seismogram.data
        data = read_seismogram_data_from_sacfile(_sac_context(sac_file_good))
        np.testing.assert_array_equal(data, expected)

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Verifies that reading from a non-existent file raises FileNotFoundError.

        Args:
            tmp_path (Path): Temporary directory path.
        """
        with pytest.raises(FileNotFoundError):
            read_seismogram_data_from_sacfile(_sac_context(tmp_path / "missing.sac"))


class TestWriteSeismogramData:
    """Tests for writing seismogram data to SAC files."""

    def test_overwrites_data_on_disk(self, sac_file_good: Path) -> None:
        """Verifies that writing data updates the file on disk.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        original = read_seismogram_data_from_sacfile(_sac_context(sac_file_good))
        new_data = np.ones_like(original) * 42.0

        write_seismogram_data_to_sacfile(sac_file_good, new_data)

        reread = read_seismogram_data_from_sacfile(_sac_context(sac_file_good))
        np.testing.assert_array_equal(reread, new_data)

    def test_preserves_length(self, sac_file_good: Path) -> None:
        """Verifies that writing data preserves the number of points.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        original = read_seismogram_data_from_sacfile(_sac_context(sac_file_good))
        write_seismogram_data_to_sacfile(sac_file_good, np.zeros_like(original))
        reread = read_seismogram_data_from_sacfile(_sac_context(sac_file_good))
        assert len(reread) == len(original)

    def test_round_trip(self, sac_file_good: Path) -> None:
        """Write then read should return the same array.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        data = np.linspace(-1.0, 1.0, 100)
        # First overwrite with our data, then verify the round-trip.
        write_seismogram_data_to_sacfile(sac_file_good, data)
        result = read_seismogram_data_from_sacfile(_sac_context(sac_file_good))
        np.testing.assert_allclose(result, data)


# ===================================================================
# create_sensor_from_sacfile
# ===================================================================


class TestCreateSensor:
    """Tests for creating AimbatSensor objects, with their stations, from SAC files."""

    def test_fields_match_sac(self, sac_file_good: Path) -> None:
        """Verifies that sensor and station fields match the SAC header values.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        sac = SAC.from_file(sac_file_good)
        sensor = create_sensor_from_sacfile(sac_file_good)

        assert sensor.identity == sac.sensor.identity
        assert sensor.station.identity == sac.station.identity
        assert sensor.latitude == sac.sensor.latitude
        assert sensor.longitude == sac.sensor.longitude
        assert sensor.elevation == sac.sensor.elevation
        assert sensor.depth == sac.sensor.depth
        assert sensor.station.latitude == sac.station.latitude
        assert sensor.station.longitude == sac.station.longitude
        assert sensor.station.elevation == sac.station.elevation

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Verifies that creating a sensor from a non-existent file raises FileNotFoundError.

        Args:
            tmp_path (Path): Temporary directory path.
        """
        with pytest.raises(FileNotFoundError):
            create_sensor_from_sacfile(tmp_path / "missing.sac")


# ===================================================================
# create_event_from_sacfile
# ===================================================================


class TestCreateEvent:
    """Tests for creating AimbatEvent objects from SAC files."""

    def test_fields_match_sac(self, sac_file_good: Path) -> None:
        """Verifies that event fields match the SAC header values.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        sac = SAC.from_file(sac_file_good)
        event = create_event_from_sacfile(sac_file_good)

        assert isinstance(event.time, Timestamp)
        assert event.time == sac.event.time
        assert event.latitude == sac.event.latitude
        assert event.longitude == sac.event.longitude
        assert event.depth == sac.event.depth

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Verifies that creating an event from a non-existent file raises FileNotFoundError.

        Args:
            tmp_path (Path): Temporary directory path.
        """
        with pytest.raises(FileNotFoundError):
            create_event_from_sacfile(tmp_path / "missing.sac")


# ===================================================================
# create_seismogram_from_sacfile
# ===================================================================


class TestCreateSeismogram:
    """Tests for creating AimbatSeismogram objects from SAC files."""

    def test_fields_match_sac(self, sac_file_good: Path) -> None:
        """Verifies that seismogram fields match the SAC header values.

        Args:
            sac_file_good (Path): Path to a valid SAC file.
        """
        sac = SAC.from_file(sac_file_good)
        seis = create_seismogram_from_sacfile(sac_file_good)

        assert isinstance(seis.begin_time, Timestamp)
        assert seis.begin_time == sac.seismogram.begin_time
        assert isinstance(seis.delta, Timedelta)
        assert seis.delta == sac.seismogram.delta
        assert seis.channel_code == sac.channel.channel_code

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Verifies that creating a seismogram from a non-existent file raises FileNotFoundError.

        Args:
            tmp_path (Path): Temporary directory path.
        """
        with pytest.raises(FileNotFoundError):
            create_seismogram_from_sacfile(tmp_path / "missing.sac")
