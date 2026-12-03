"""Tests for the exporter. tinytuya is faked; no device is contacted."""

from __future__ import annotations

import json

import pytest
from prometheus_client import CollectorRegistry

from smartlife_exporter.exporter import (
    ConfigError,
    DeviceConfig,
    Metrics,
    Poller,
    load_backoff_cap,
    load_devices,
)

FAKE_DPS = {
    "1": True,  # power on
    "2": 1,  # mode: cool
    "3": 21,  # setpoint 21 C
    "4": 3,  # fan: high
    "20": 19.5,  # room temperature
    "17": "schedule",  # a string datapoint
}


class FakeDevice:
    """Stands in for tinytuya.Device."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.args = args
        self.kwargs = kwargs
        self.closed = False

    def set_socketPersistent(self, value: bool) -> None:
        self.persistent = value

    def status(self) -> dict:
        if self.closed:
            raise RuntimeError("socket closed")
        return {"dps": FAKE_DPS}

    def close(self) -> None:
        self.closed = True


@pytest.fixture()
def registry() -> CollectorRegistry:
    return CollectorRegistry()


@pytest.fixture()
def devices() -> list[DeviceConfig]:
    return [
        DeviceConfig(
            name="woonkamer",
            device_id="bf61695c618e7bdf36gwkk",
            ip="192.168.1.106",
            local_key="0123456789abcdef",
            version="3.4",
        )
    ]


def _poller(registry: CollectorRegistry, devices: list[DeviceConfig]) -> Poller:
    poller = Poller(devices, Metrics(registry))
    poller._client = lambda cfg: FakeDevice(cfg.device_id, cfg.ip)
    return poller


def _value(registry: CollectorRegistry, name: str, labels: dict[str, str]) -> float:
    sample = registry.get_sample_value(name, labels)
    assert sample is not None, f"metric {name} {labels} not found"
    return sample


def test_poll_publishes_mapped_state(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    poller = _poller(registry, devices)
    assert poller.poll_device(devices[0]) is True

    assert _value(registry, "smartlife_ac_power", {"unit": "woonkamer"}) == 1.0
    assert (
        _value(registry, "smartlife_ac_setpoint_celsius", {"unit": "woonkamer"}) == 21.0
    )
    assert (
        _value(registry, "smartlife_ac_current_temp_celsius", {"unit": "woonkamer"})
        == 19.5
    )
    assert (
        _value(registry, "smartlife_ac_mode", {"unit": "woonkamer", "mode": "cool"})
        == 1.0
    )
    assert (
        _value(registry, "smartlife_ac_mode", {"unit": "woonkamer", "mode": "heat"})
        == 0.0
    )
    assert (
        _value(
            registry, "smartlife_ac_fan_speed", {"unit": "woonkamer", "speed": "high"}
        )
        == 1.0
    )
    assert _value(registry, "smartlife_ac_scrape_success", {"unit": "woonkamer"}) == 1.0


def test_poll_exports_raw_datapoints(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    poller = _poller(registry, devices)
    poller.poll_device(devices[0])

    assert _value(registry, "smartlife_ac_dp", {"unit": "woonkamer", "dp": "3"}) == 21.0
    assert (
        _value(registry, "smartlife_ac_dp", {"unit": "woonkamer", "dp": "20"}) == 19.5
    )
    assert (
        _value(
            registry,
            "smartlife_ac_dp_string",
            {"unit": "woonkamer", "dp": "17", "value": "schedule"},
        )
        == 1.0
    )


def test_mode_change_clears_the_old_label(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    poller = _poller(registry, devices)
    poller._publish("woonkamer", dict(FAKE_DPS, **{"2": 2}))
    assert (
        _value(registry, "smartlife_ac_mode", {"unit": "woonkamer", "mode": "cool"})
        == 0.0
    )
    assert (
        _value(registry, "smartlife_ac_mode", {"unit": "woonkamer", "mode": "heat"})
        == 1.0
    )


class DeadDevice(FakeDevice):
    """A unit that never answers."""

    def status(self) -> dict:
        raise OSError("connection refused")


def test_repeated_failures_back_off(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    """A second consecutive failure waits longer than one poll cycle."""
    now = [1000.0]
    poller = Poller(devices, Metrics(registry), clock=lambda: now[0])
    client_calls: list[int] = []

    def fake_client(cfg: DeviceConfig) -> DeadDevice:
        client_calls.append(1)
        return DeadDevice(cfg.device_id, cfg.ip)

    poller._client = fake_client

    poller.poll_all()  # failure 1: normal cadence, next attempt in 30 s
    now[0] += 30
    poller.poll_all()  # failure 2: next attempt in 60 s
    after_two = len(client_calls)

    now[0] += 30
    poller.poll_all()  # 30 s into a 60 s wait: skipped
    assert len(client_calls) == after_two

    now[0] += 30  # 60 s since failure 2
    poller.poll_all()
    assert len(client_calls) == after_two + 1


def test_backoff_stops_growing_at_the_cap(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    """The wait never grows past the cap."""
    now = [1000.0]
    poller = Poller(devices, Metrics(registry), clock=lambda: now[0])
    poller._client = lambda cfg: DeadDevice(cfg.device_id, cfg.ip)

    for _ in range(10):
        poller.poll_all()
        now[0] += 600  # past any wait, so every cycle polls again

    assert (
        _value(registry, "smartlife_ac_poll_backoff_seconds", {"unit": "woonkamer"})
        == 600.0
    )


def test_success_resets_the_backoff(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    """After a success the unit is polled every cycle again."""
    now = [1000.0]
    poller = Poller(devices, Metrics(registry), clock=lambda: now[0])
    poller._client = lambda cfg: DeadDevice(cfg.device_id, cfg.ip)
    poller.poll_all()  # failure 1
    now[0] += 30
    poller.poll_all()  # failure 2, next attempt in 60 s

    poller._client = lambda cfg: FakeDevice(cfg.device_id, cfg.ip)
    now[0] += 60
    poller.poll_all()  # success: clears the failure state

    calls: list[int] = []
    tracked = poller._client

    def counting(cfg: DeviceConfig) -> FakeDevice:
        calls.append(1)
        return tracked(cfg)

    poller._client = counting
    now[0] += 30
    poller.poll_all()  # must poll again at once
    assert len(calls) == 1
    assert (
        _value(registry, "smartlife_ac_poll_backoff_seconds", {"unit": "woonkamer"})
        == 0.0
    )


def test_skipped_cycle_leaves_the_metrics_alone(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    """A cycle inside the backoff wait changes no metric."""
    now = [1000.0]
    poller = Poller(devices, Metrics(registry), poll_seconds=30, clock=lambda: now[0])
    poller._client = lambda cfg: DeadDevice(cfg.device_id, cfg.ip)
    poller.poll_all()  # failure 1

    before = _value(
        registry, "smartlife_ac_scrape_duration_seconds", {"unit": "woonkamer"}
    )
    now[0] += 15  # halfway into the wait
    poller.poll_all()

    after = _value(
        registry, "smartlife_ac_scrape_duration_seconds", {"unit": "woonkamer"}
    )
    assert after == before
    assert _value(registry, "smartlife_ac_scrape_success", {"unit": "woonkamer"}) == 0.0


def test_load_backoff_cap_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUYA_BACKOFF_MAX_SECONDS", "120")
    assert load_backoff_cap() == 120.0


def test_load_backoff_cap_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TUYA_BACKOFF_MAX_SECONDS", raising=False)
    assert load_backoff_cap() == 600.0


def test_poll_failure_marks_unit_down_and_drops_client(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    class DeadDevice(FakeDevice):
        def status(self) -> dict:
            raise OSError("connection refused")

    poller = Poller(devices, Metrics(registry))
    poller._client = lambda cfg: DeadDevice(cfg.device_id, cfg.ip)
    assert poller.poll_device(devices[0]) is False
    assert _value(registry, "smartlife_ac_scrape_success", {"unit": "woonkamer"}) == 0.0
    assert poller.clients == {}


def test_power_off_publishes_zero(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    poller = _poller(registry, devices)
    poller._publish("woonkamer", dict(FAKE_DPS, **{"1": False}))
    assert _value(registry, "smartlife_ac_power", {"unit": "woonkamer"}) == 0.0


def test_error_dict_marks_unit_down(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    """tinytuya reports a dead device as an Error dict, not an exception."""

    class ErrorDevice(FakeDevice):
        def status(self) -> dict:
            return {"Error": "Unable to connect", "Err": 9001}

    poller = Poller(devices, Metrics(registry))
    poller._client = lambda cfg: ErrorDevice(cfg.device_id, cfg.ip)
    assert poller.poll_device(devices[0]) is False
    assert _value(registry, "smartlife_ac_scrape_success", {"unit": "woonkamer"}) == 0.0
    assert poller.clients == {}


def test_load_devices_requires_both_envs(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="TUYA_DEVICES_JSON"):
        load_devices()


def test_load_devices_rejects_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "TUYA_DEVICES_JSON",
        json.dumps([{"name": "w", "id": "abc", "ip": "10.0.0.2"}]),
    )
    monkeypatch.setenv("TUYA_KEYS_JSON", json.dumps({"other": "k"}))
    with pytest.raises(ConfigError, match="no local key"):
        load_devices()


def test_load_devices_parses_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "TUYA_DEVICES_JSON",
        json.dumps(
            [{"name": "woonkamer", "id": "abc", "ip": "10.0.0.2", "version": "3.4"}]
        ),
    )
    monkeypatch.setenv("TUYA_KEYS_JSON", json.dumps({"abc": "0123456789abcdef"}))
    devices = load_devices()
    assert devices[0].name == "woonkamer"
    assert devices[0].local_key == "0123456789abcdef"


def test_load_devices_rejects_bad_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUYA_DEVICES_JSON", "{not json")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_devices()


def test_info_metric_holds_connection_details(
    registry: CollectorRegistry, devices: list[DeviceConfig]
) -> None:
    _poller(registry, devices)
    assert (
        _value(
            registry,
            "smartlife_ac_info",
            {"unit": "woonkamer", "ip": "192.168.1.106", "version": "3.4"},
        )
        == 1.0
    )
