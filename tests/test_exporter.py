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
