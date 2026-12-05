"""AIMBAT's station and sensor models satisfy pysmo's protocols.

The functions below are checked by mypy, which runs over the tests: an
assignment that does not satisfy the protocol is a type error.
"""

from pysmo import MiniSensor, MiniStation, Sensor, Station
from pysmo.lib.identities import ChannelIdentity, SensorIdentity, StationIdentity
from pysmo.tools.azdist import distance

from aimbat.models import AimbatSeismogram, AimbatSensor, AimbatStation


def _as_station(station: AimbatStation) -> Station:
    return station


def _as_sensor(sensor: AimbatSensor) -> Sensor:
    return sensor


def _borehole() -> MiniSensor:
    station = MiniStation(
        identity=StationIdentity(network_code="IU", station_code="ANMO"),
        latitude=34.9459,
        longitude=-106.4572,
        elevation=1820.0,
    )
    return MiniSensor(
        identity=SensorIdentity(station=station.identity, location_code="00"),
        station=station,
        latitude=34.9460,
        longitude=-106.4573,
        elevation=1675.0,
        depth=145.0,
    )


def test_from_sensor_keeps_both_locations() -> None:
    mini = _borehole()
    sensor = AimbatSensor.from_sensor(mini)
    assert sensor.identity == mini.identity
    assert _as_sensor(sensor).station.identity == mini.station.identity
    assert (sensor.latitude, sensor.elevation, sensor.depth) == (34.9460, 1675.0, 145.0)
    station = _as_station(sensor.station)
    assert (station.latitude, station.elevation) == (34.9459, 1820.0)
    assert distance(sensor, station) > 0


def test_seismogram_channel_and_component() -> None:
    sensor = AimbatSensor.from_sensor(_borehole())
    seismogram = AimbatSeismogram.model_validate(
        {"begin_time": "2020-01-01T00:00:00Z", "delta": 0.1, "channel_code": "BHZ"}
    )
    seismogram.sensor = sensor
    assert seismogram.channel == ChannelIdentity.from_codes("IU", "ANMO", "00", "BHZ")
    assert str(seismogram.channel) == "IU.ANMO.00.BHZ"
    assert seismogram.component == "Z"
    assert seismogram.station is sensor.station
