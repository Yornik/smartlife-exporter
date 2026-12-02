# smartlife-exporter

Tuya devices exporter to Prometheus. The exporter polls air conditioners on the local network. It serves the state as Prometheus metrics. No cloud service sits in the polling path.

## How it works

- The exporter reads the device list and the local keys from the environment.
- It polls every device on a fixed interval. See "Metrics".
- It serves `/metrics`, `/healthz` and `/readyz` on port 8080.

The exporter uses `tinytuya`. Tuya protocol 3.1 through 3.5 is supported.

A Tuya device holds one local TCP connection. The exporter keeps its socket open between polls. It drops the socket on failure and reconnects on the next poll. A phone app on the same network can take the socket for a short time. The exporter marks the unit down and recovers on the next poll.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `TUYA_DEVICES_JSON` | required | JSON array. One object per device: `name`, `id`, `ip`, `version`. |
| `TUYA_KEYS_JSON` | required | JSON object. Device id to local key. Keep this value secret. |
| `POLL_SECONDS` | `30` | Seconds between polls. |
| `PORT` | `8080` | HTTP port. |
| `STALE_AFTER_SECONDS` | `2 * POLL_SECONDS + 10` | `/readyz` returns 503 when no device answered within this window. |
| `TUYA_DP_JSON` | see below | JSON object. Maps metric names to datapoint ids. |
| `TUYA_MODE_ENUM_JSON` | see below | JSON object. Maps mode numbers to labels. |
| `TUYA_FAN_ENUM_JSON` | see below | JSON object. Maps fan numbers to labels. |

The default datapoint map follows the Tuya `kt` (air conditioner) standard: power `1`, mode `2`, setpoint `3`, fan speed `4`, room temperature `20`. Vendors differ. Check the raw `smartlife_ac_dp` metrics against the vendor app display. Then override the map with `TUYA_DP_JSON` when the ids differ.

Example `TUYA_DEVICES_JSON`:

```json
[
  {"name": "woonkamer", "id": "bf61695c618e7bdf36gwkk", "ip": "192.168.1.106", "version": "3.4"}
]
```

Example `TUYA_KEYS_JSON`:

```json
{"bf61695c618e7bdf36gwkk": "0123456789abcdef"}
```

## Metrics

| Metric | Meaning |
| --- | --- |
| `smartlife_ac_info` | Constant device information. The value is always 1. |
| `smartlife_ac_power` | Main power state. 1 on, 0 off. |
| `smartlife_ac_mode` | Mode per label. The active mode label holds 1. |
| `smartlife_ac_fan_speed` | Fan speed per label. The active label holds 1. |
| `smartlife_ac_setpoint_celsius` | Target temperature. |
| `smartlife_ac_current_temp_celsius` | Room temperature. |
| `smartlife_ac_dp` | Raw datapoint value, exported as received. |
| `smartlife_ac_dp_string` | String datapoint. The seen value holds 1. |
| `smartlife_ac_scrape_success` | 1 when the last poll succeeded. |
| `smartlife_ac_scrape_duration_seconds` | Duration of the last poll. |
| `smartlife_ac_last_success_timestamp_seconds` | Unix time of the last successful poll. |

The Grafana dashboard in `dashboards/` uses these metrics. CI parses every dashboard query with promtool.

## Getting the local keys

The exporter needs the local key of every device. `tinytuya` provides a setup wizard. Run the wizard on a machine in the same network as the devices:

```bash
pip install tinytuya
python -m tinytuya wizard
```

The wizard asks for the Tuya IoT platform access id and secret. It writes `devices.json`. That file contains the local keys. Keep it out of version control. A device gets a new key when it is paired again.

## Running locally

```bash
pip install -r requirements.txt
TUYA_DEVICES_JSON='[...]' TUYA_KEYS_JSON='{...}' PYTHONPATH=src python -m smartlife_exporter
```

## Releases

CI runs lint, tests, dashboard checks, a dependency audit and an image smoke test on every change. Release-please cuts a release from Conventional Commits on main. The release workflow builds the image and pushes it to `ghcr.io/yornik/smartlife-exporter` with the release tag.
