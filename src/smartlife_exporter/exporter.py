"""Poll Tuya air conditioners on the LAN and export their state.

The exporter reads the device list and the local keys from the
environment, polls each device on a fixed interval, and serves the
collected state on /metrics. See README.md for the configuration.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import tinytuya
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Gauge,
    generate_latest,
)

LOG = logging.getLogger("smartlife_exporter")

# Tuya "kt" (air conditioner) datapoints, per the Tuya standard
# instruction set. TUYA_DP_JSON can override the ids per product.
DEFAULT_DP_MAP = {
    "power": 1,
    "mode": 2,
    "setpoint": 3,
    "fan_speed": 4,
    "current_temp": 20,
}
# Numeric enum to label. Vendors map the numbers differently, so the
# raw datapoints are exported as well and these maps can be replaced
# with TUYA_MODE_ENUM_JSON and TUYA_FAN_ENUM_JSON.
DEFAULT_MODE_ENUM = {"0": "auto", "1": "cool", "2": "heat", "3": "fan", "4": "dry"}
DEFAULT_FAN_ENUM = {"0": "auto", "1": "low", "2": "medium", "3": "high"}


class ConfigError(Exception):
    """Raised when the environment does not describe a usable exporter."""


@dataclass(frozen=True)
class DeviceConfig:
    """One air conditioner to poll."""

    name: str
    device_id: str
    ip: str
    local_key: str
    version: str


def _load_env_json(name: str) -> Any:
    raw = os.environ.get(name, "")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        msg = f"{name} is not valid JSON: {exc}"
        raise ConfigError(msg) from exc


def load_devices() -> list[DeviceConfig]:
    """Build the device list from TUYA_DEVICES_JSON and TUYA_KEYS_JSON."""
    devices = _load_env_json("TUYA_DEVICES_JSON")
    keys = _load_env_json("TUYA_KEYS_JSON")
    if not isinstance(devices, list) or not devices:
        msg = "TUYA_DEVICES_JSON must be a non-empty JSON array"
        raise ConfigError(msg)
    if not isinstance(keys, dict):
        msg = "TUYA_KEYS_JSON must be a JSON object keyed by device id"
        raise ConfigError(msg)

    out: list[DeviceConfig] = []
    for entry in devices:
        for field in ("name", "id", "ip"):
            if field not in entry:
                msg = f"device entry {entry!r} misses field {field!r}"
                raise ConfigError(msg)
        device_id = entry["id"]
        key = keys.get(device_id)
        if not isinstance(key, str) or not key:
            msg = f"no local key for device {device_id}"
            raise ConfigError(msg)
        out.append(
            DeviceConfig(
                name=str(entry["name"]),
                device_id=str(device_id),
                ip=str(entry["ip"]),
                local_key=key,
                version=str(entry.get("version", "3.4")),
            )
        )
    return out


class Metrics:
    """Every gauge this exporter serves."""

    def __init__(self, registry: CollectorRegistry) -> None:
        def gauge(name: str, doc: str, labels: list[str]) -> Gauge:
            return Gauge(name, doc, labels, registry=registry)

        self.info = gauge(
            "smartlife_ac_info",
            "Constant device information (value is always 1).",
            ["unit", "ip", "version"],
        )
        self.power = gauge(
            "smartlife_ac_power", "Main power state: 1 on, 0 off.", ["unit"]
        )
        self.setpoint = gauge(
            "smartlife_ac_setpoint_celsius", "Target temperature.", ["unit"]
        )
        self.current_temp = gauge(
            "smartlife_ac_current_temp_celsius", "Room temperature.", ["unit"]
        )
        self.mode = gauge(
            "smartlife_ac_mode",
            "Active mode; the gauge for the active mode label is 1.",
            ["unit", "mode"],
        )
        self.fan_speed = gauge(
            "smartlife_ac_fan_speed",
            "Active fan speed; the gauge for the active label is 1.",
            ["unit", "speed"],
        )
        self.dp = gauge(
            "smartlife_ac_dp",
            "Raw datapoint value, exported as received.",
            ["unit", "dp"],
        )
        self.dp_string = gauge(
            "smartlife_ac_dp_string",
            "String datapoint value; the gauge for the seen value is 1.",
            ["unit", "dp", "value"],
        )
        self.scrape_success = gauge(
            "smartlife_ac_scrape_success",
            "1 when the last poll of the unit succeeded.",
            ["unit"],
        )
        self.scrape_duration = gauge(
            "smartlife_ac_scrape_duration_seconds",
            "Duration of the last poll.",
            ["unit"],
        )
        self.backoff = gauge(
            "smartlife_ac_poll_backoff_seconds",
            "Wait before the next poll attempt after consecutive failures.",
            ["unit"],
        )
        self.last_success = gauge(
            "smartlife_ac_last_success_timestamp_seconds",
            "Unix time of the last successful poll.",
            ["unit"],
        )


class Poller:
    """Polls every device on an interval, in one background thread."""

    def __init__(
        self,
        devices: list[DeviceConfig],
        metrics: Metrics,
        poll_seconds: float = 30.0,
        dp_map: dict[str, int] | None = None,
        mode_enum: dict[str, str] | None = None,
        fan_enum: dict[str, str] | None = None,
        backoff_cap_seconds: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.devices = devices
        self.metrics = metrics
        self.poll_seconds = poll_seconds
        self.dp_map = dict(dp_map or DEFAULT_DP_MAP)
        self.mode_enum = dict(mode_enum or DEFAULT_MODE_ENUM)
        self.fan_enum = dict(fan_enum or DEFAULT_FAN_ENUM)
        self.backoff_cap_seconds = backoff_cap_seconds
        self.clock = clock
        # Per unit: consecutive failures and the time before which the
        # unit is not polled again. A Tuya 3.4 module that refuses new
        # local sessions recovers only when the connection attempts
        # stop, so the wait grows on every further failure.
        self._failures: dict[str, int] = {}
        self._next_attempt: dict[str, float] = {}
        # device_id -> open tinytuya device. A Tuya unit accepts one
        # local TCP connection, so the socket is kept open between
        # polls and dropped only on failure.
        self.clients: dict[str, tinytuya.Device] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        for cfg in devices:
            self.metrics.info.labels(unit=cfg.name, ip=cfg.ip, version=cfg.version).set(
                1
            )
            self.metrics.scrape_success.labels(unit=cfg.name).set(0)

    # -- poll ------------------------------------------------------------

    def _client(self, cfg: DeviceConfig) -> tinytuya.Device:
        client = self.clients.get(cfg.device_id)
        if client is None:
            client = tinytuya.Device(
                cfg.device_id, cfg.ip, cfg.local_key, version=float(cfg.version)
            )
            client.set_socketPersistent(True)
            self.clients[cfg.device_id] = client
        return client

    def _drop_client(self, cfg: DeviceConfig) -> None:
        client = self.clients.pop(cfg.device_id, None)
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - best effort on a dead socket
                LOG.debug("closing a dead socket for %s failed", cfg.name)

    def poll_device(self, cfg: DeviceConfig) -> bool:
        """Poll one unit. Return True on success."""
        started = time.monotonic()
        try:
            status = self._client(cfg).status()
            # tinytuya reports a failed poll as a dict with an "Error"
            # key instead of raising, so the dict is checked here.
            if not isinstance(status, dict) or "dps" not in status or "Error" in status:
                reason = status.get("Error") if isinstance(status, dict) else status
                raise OSError(reason)
        except Exception as exc:  # noqa: BLE001 - a poll must never kill the loop
            LOG.warning("poll of %s failed: %s", cfg.name, exc)
            self._drop_client(cfg)
            self.metrics.scrape_success.labels(unit=cfg.name).set(0)
            self._record_failure(cfg)
            return False
        finally:
            elapsed = time.monotonic() - started
            self.metrics.scrape_duration.labels(unit=cfg.name).set(elapsed)

        dps = status["dps"]
        self._publish(cfg.name, dps)
        self.metrics.scrape_success.labels(unit=cfg.name).set(1)
        self.metrics.last_success.labels(unit=cfg.name).set(time.time())
        self._record_success(cfg)
        return True

    def _record_failure(self, cfg: DeviceConfig) -> None:
        """Count the failure and set the wait before the next attempt.

        The first failure keeps the normal cadence: one failed poll is a
        transient, for example the phone app holding the local socket.
        Every further consecutive failure doubles the wait, up to the
        cap, so a wedged module gets quiet time to recover.
        """
        failures = self._failures.get(cfg.device_id, 0) + 1
        self._failures[cfg.device_id] = failures
        delay = min(
            self.poll_seconds * 2 ** (failures - 1), self.backoff_cap_seconds
        )
        self._next_attempt[cfg.device_id] = self.clock() + delay
        self.metrics.backoff.labels(unit=cfg.name).set(delay)

    def _record_success(self, cfg: DeviceConfig) -> None:
        """Clear the failure state, so the next cycle polls at once."""
        self._failures.pop(cfg.device_id, None)
        self._next_attempt.pop(cfg.device_id, None)
        self.metrics.backoff.labels(unit=cfg.name).set(0)

    def _publish(self, unit: str, dps: dict[str, Any]) -> None:
        for raw_dp, value in dps.items():
            dp = str(raw_dp)
            if isinstance(value, bool):
                self.metrics.dp.labels(unit=unit, dp=dp).set(1 if value else 0)
            elif isinstance(value, (int, float)):
                self.metrics.dp.labels(unit=unit, dp=dp).set(float(value))
            elif isinstance(value, str):
                self.metrics.dp_string.labels(unit=unit, dp=dp, value=value).set(1)

        power_dp = str(self.dp_map["power"])
        if power_dp in dps:
            self.metrics.power.labels(unit=unit).set(
                1 if dps[power_dp] in (True, 1, "1", "true") else 0
            )
        setpoint_dp = str(self.dp_map["setpoint"])
        if isinstance(dps.get(setpoint_dp), (int, float)):
            self.metrics.setpoint.labels(unit=unit).set(float(dps[setpoint_dp]))
        temp_dp = str(self.dp_map["current_temp"])
        if isinstance(dps.get(temp_dp), (int, float)):
            self.metrics.current_temp.labels(unit=unit).set(float(dps[temp_dp]))
        self._publish_enum(
            self.metrics.mode,
            "mode",
            unit,
            dps.get(str(self.dp_map["mode"])),
            self.mode_enum,
        )
        self._publish_enum(
            self.metrics.fan_speed,
            "speed",
            unit,
            dps.get(str(self.dp_map["fan_speed"])),
            self.fan_enum,
        )

    def _publish_enum(
        self, gauge: Gauge, label_name: str, unit: str, value: Any, enum: dict[str, str]
    ) -> None:
        if value is None:
            return
        label = enum.get(str(value), str(value))
        # Set every candidate, so a mode change never leaves a stale 1.
        for candidate in sorted(set(enum.values()) | {label}):
            gauge.labels(**{label_name: candidate, "unit": unit}).set(
                1 if candidate == label else 0
            )

    # -- loop ------------------------------------------------------------

    def poll_all(self) -> None:
        """One pass over every device, skipping units in backoff."""
        now = self.clock()
        for cfg in self.devices:
            if now < self._next_attempt.get(cfg.device_id, 0.0):
                continue
            self.poll_device(cfg)

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="tuya-poller", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        self.poll_all()
        while not self._stop.wait(self.poll_seconds):
            try:
                self.poll_all()
            except Exception as exc:  # noqa: BLE001 - the loop must survive
                LOG.error("poll pass raised: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.poll_seconds)
        for cfg in self.devices:
            self._drop_client(cfg)


class _Handler(BaseHTTPRequestHandler):
    """Serves /metrics, /healthz and /readyz."""

    registry: CollectorRegistry
    poller: Poller
    stale_after: float

    def do_GET(self) -> None:
        if self.path == "/metrics":
            body = generate_latest(self.registry)
            self.send_response(200)
            self.send_header("Content-Type", CONTENT_TYPE_LATEST)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/healthz":
            self._text(200, "ok")
        elif self.path == "/readyz":
            fresh = any(
                self.poller.metrics.last_success.labels(unit=cfg.name)._value.get() > 0
                and time.time()
                - self.poller.metrics.last_success.labels(unit=cfg.name)._value.get()
                <= self.stale_after
                for cfg in self.poller.devices
            )
            if fresh:
                self._text(200, "ok")
            else:
                self._text(503, "no device answered recently")
        else:
            self._text(404, "not found")

    def _text(self, code: int, text: str) -> None:
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        LOG.debug(format, *args)


def load_backoff_cap() -> float:
    """Read the longest wait between poll attempts of one unit."""
    return float(os.environ.get("TUYA_BACKOFF_MAX_SECONDS", "600"))


def load_overrides() -> tuple[
    dict[str, int] | None, dict[str, str] | None, dict[str, str] | None
]:
    """Read the optional DP and enum overrides from the environment."""
    dp_map = _load_env_json("TUYA_DP_JSON")
    mode_enum = _load_env_json("TUYA_MODE_ENUM_JSON")
    fan_enum = _load_env_json("TUYA_FAN_ENUM_JSON")
    if dp_map is not None and not isinstance(dp_map, dict):
        msg = "TUYA_DP_JSON must be a JSON object"
        raise ConfigError(msg)
    if mode_enum is not None and not isinstance(mode_enum, dict):
        msg = "TUYA_MODE_ENUM_JSON must be a JSON object"
        raise ConfigError(msg)
    if fan_enum is not None and not isinstance(fan_enum, dict):
        msg = "TUYA_FAN_ENUM_JSON must be a JSON object"
        raise ConfigError(msg)
    return dp_map, mode_enum, fan_enum


def serve(
    registry: CollectorRegistry,
    poller: Poller,
    stale_after: float,
    port: int,
) -> None:
    """Serve metrics until the process is stopped."""
    handler = type(
        "BoundHandler",
        (_Handler,),
        {"registry": registry, "poller": poller, "stale_after": stale_after},
    )
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    LOG.info("serving /metrics on port %s", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        poller.stop()


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    poll_seconds = float(os.environ.get("POLL_SECONDS", "30"))
    port = int(os.environ.get("PORT", "8080"))
    stale_after = float(os.environ.get("STALE_AFTER_SECONDS", 2 * poll_seconds + 10))

    devices = load_devices()
    dp_map, mode_enum, fan_enum = load_overrides()
    registry = CollectorRegistry()
    metrics = Metrics(registry)
    poller = Poller(
        devices,
        metrics,
        poll_seconds=poll_seconds,
        dp_map=dp_map,
        mode_enum=mode_enum,
        fan_enum=fan_enum,
        backoff_cap_seconds=load_backoff_cap(),
    )
    # The first poll runs inside the thread: the port binds at once,
    # even when every device is slow or unreachable.
    poller.start()
    serve(registry, poller, stale_after, port)


if __name__ == "__main__":
    main()
