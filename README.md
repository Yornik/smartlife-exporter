# smartlife-exporter

`smartlife-exporter` polls Tuya air conditioners on the local network. It serves the state as Prometheus metrics. No cloud service sits in the polling path.

[![CI](https://github.com/Yornik/smartlife-exporter/actions/workflows/ci.yaml/badge.svg)](https://github.com/Yornik/smartlife-exporter/actions/workflows/ci.yaml)
[![Release](https://img.shields.io/github/v/release/Yornik/smartlife-exporter?sort=semver&display_name=tag)](https://github.com/Yornik/smartlife-exporter/releases)
[![License: MIT](https://img.shields.io/github/license/Yornik/smartlife-exporter)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Image](https://img.shields.io/badge/image-ghcr.io%2Fyornik%2Fsmartlife--exporter-2496ED?logo=docker)](https://github.com/Yornik/smartlife-exporter/pkgs/container/smartlife-exporter)
[![Renovate](https://img.shields.io/badge/renovate-enabled-1A8FEE?logo=renovatebot)](.github/renovate.json)

> [!WARNING]
> **The local key of a device is a credential.** Anyone with the key and
> access to the network reads the device state and sends commands to the
> device. Keep the keys in an encrypted secret. Do not put them in git,
> logs, or screenshots. Pairing a device again gives it a new key.

> [!IMPORTANT]
> **Unofficial project.** This is a personal free-time project. It is not
> made, endorsed, sponsored, or supported by Tuya Inc. or Olimpia
> Splendid S.p.A. The author owns the devices he runs this exporter
> against. See [Disclaimer & trademarks](#disclaimer--trademarks).

## How it works

- The exporter reads the device list and the local keys from the environment.
- It polls every device on a fixed interval. See "Metrics".
- It serves `/metrics`, `/healthz` and `/readyz` on port 8080.

The exporter uses `tinytuya`. It supports Tuya protocol 3.1 through 3.5.

A Tuya device holds one local TCP connection. The exporter keeps its socket open between polls. It drops the socket on failure and reconnects on the next poll. A phone app on the same network can take the socket for a short time. The exporter then marks the unit down and recovers on the next poll.

Consecutive failures of one unit stretch the poll wait: 30, 60, 120 seconds, and so on up to `TUYA_BACKOFF_MAX_SECONDS`. A Tuya 3.4 module can refuse every new local session after a network hiccup. It recovers on its own only when the connection attempts stop. The long wait gives it that quiet time. A successful poll resets the wait at once.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `TUYA_DEVICES_JSON` | required | JSON array. One object per device: `name`, `id`, `ip`, `version`. |
| `TUYA_KEYS_JSON` | required | JSON object. Device id to local key. Keep this value secret. |
| `POLL_SECONDS` | `30` | Seconds between polls. |
| `TUYA_BACKOFF_MAX_SECONDS` | `600` | Longest wait between poll attempts of one unit after consecutive failures. |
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
| `smartlife_ac_dp` | Raw datapoint value, as received. |
| `smartlife_ac_dp_string` | String datapoint. The seen value holds 1. |
| `smartlife_ac_scrape_success` | 1 when the last poll succeeded. |
| `smartlife_ac_scrape_duration_seconds` | Duration of the last poll. |
| `smartlife_ac_poll_backoff_seconds` | Wait before the next poll attempt after consecutive failures. 0 when healthy. |
| `smartlife_ac_last_success_timestamp_seconds` | Unix time of the last successful poll. |

The Grafana dashboard in `dashboards/` uses these metrics. CI parses every dashboard query with promtool. A combined dashboard, **Home Climate**, also shows the airco next to the IKEA DIRIGERA air quality: see [Yornik/dirigera-grafana-dashboard](https://github.com/Yornik/dirigera-grafana-dashboard).

## Dashboard

**Air conditioners**, UID `smartlife-ac`, from `dashboards/smartlife.json`:

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/dashboard-light.png">
  <img alt="The Air conditioners dashboard, rendered with composed test data" src="docs/dashboard-dark.png" width="800">
</picture>

The screenshot shows 2 units in heat season: mode, power, the sensed temperature and the setpoint, the poll health, and the raw datapoints. The test data composes an offline Bedroom unit. The Scrape tile then shows 1 unit down.

## Getting the local keys

The exporter needs the local key of every device. `tinytuya` provides a setup wizard. Run the wizard on a machine in the same network as the devices:

```bash
pip install tinytuya
python -m tinytuya wizard
```

The wizard asks for the Tuya IoT platform access id and secret. It writes `devices.json`. That file contains the local keys. Keep it out of version control. Pairing a device again gives it a new key.

## Running locally

```bash
pip install -r requirements.txt
TUYA_DEVICES_JSON='[...]' TUYA_KEYS_JSON='{...}' PYTHONPATH=src python -m smartlife_exporter
```

## Releases

CI runs lint, tests, dashboard checks, a dependency audit and an image smoke test on every change. Release-please cuts a release from Conventional Commits on main. The release workflow builds the image and pushes it to `ghcr.io/yornik/smartlife-exporter` with the release tag.

## Disclaimer & trademarks

This is an independent, personal project. The author builds it in his own time, on his own equipment.

- Tuya, Smart Life and Tuya Smart are trademarks of Tuya Inc.
- Olimpia Splendid, OS Home and the product names on
  [olimpiasplendid.it](https://www.olimpiasplendid.it/) are trademarks of
  Olimpia Splendid S.p.A.
- This project is not affiliated with, associated with, endorsed by or
  sponsored by these companies. The author speaks only for himself.

This project talks to devices with the Tuya local protocol. Tuya can change the protocol or the cloud behavior at any time. Such a change can break this exporter without notice. The MIT license applies. You use this project at your own risk.
