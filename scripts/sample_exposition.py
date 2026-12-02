"""Print a sample /metrics page for promtool check metrics.

No device is contacted: the gauges are filled from a canned datapoint
set, the way a healthy unit reports. promtool check metrics then
validates every name, suffix and label against the Prometheus rules.
"""

from __future__ import annotations

import sys

from prometheus_client import CollectorRegistry, generate_latest

sys.path.insert(0, "src")

from smartlife_exporter.exporter import DeviceConfig, Metrics, Poller

FAKE_DPS = {
    "1": True,
    "2": 1,
    "3": 21,
    "4": 3,
    "17": "schedule",
    "20": 19.5,
}


def main() -> int:
    registry = CollectorRegistry()
    poller = Poller(
        [
            DeviceConfig(
                name="woonkamer",
                device_id="sample",
                ip="192.0.2.10",
                local_key="0123456789abcdef",
                version="3.4",
            )
        ],
        Metrics(registry),
    )
    poller._publish("woonkamer", FAKE_DPS)
    sys.stdout.buffer.write(generate_latest(registry))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
