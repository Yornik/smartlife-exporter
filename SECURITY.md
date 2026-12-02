# Security policy

There are two kinds of security problem you can find. They go to
different places.

- **This project**: the exporter code, its CI, or the container image.
  Report it to this repository, privately. See
  [Reporting a vulnerability in this project](#reporting-a-vulnerability-in-this-project).
- **Tuya or the devices**: the Tuya cloud, the vendor apps, or an air
  conditioner. Report it to the vendor, not to this repository. See
  [Vulnerabilities in Tuya or the devices](#vulnerabilities-in-tuya-or-the-devices).

This is an independent, unofficial free-time project. It is not made,
endorsed, or supported by Tuya Inc. or Olimpia Splendid S.p.A. It
cannot fix, and does not speak for, anything on the vendor side.

## Reporting a vulnerability in this project

**Do not open a public issue.** Report it privately through GitHub:
**Security → Report a vulnerability** on this repository
([direct link](https://github.com/Yornik/smartlife-exporter/security/advisories/new)).

Please include:

- the affected file, version, or image tag;
- how to reproduce it, without any real credential;
- what an attacker could do with it.

**Do not include real local keys or account credentials**, not even
your own. Redact them as `<redacted>`.

The author maintains this project in his spare time, so handling is best effort:

- **Acknowledgement:** within 7 days.
- **Fix:** shipped as a new release, as soon as one is ready.
- **Disclosure:** coordinated with you, and a GitHub security advisory
  credits you, unless you prefer to stay anonymous.

## Vulnerabilities in Tuya or the devices

Tuya Inc. runs the cloud and the vendor app platforms. Olimpia
Splendid S.p.A. builds the air conditioners. Report their problems
through the security contact that the vendor publishes on its website.
This repository cannot forward or triage such reports.

## What the exporter holds

- The local key of a device is a credential. It travels only through
  the environment and the LAN connection to the device. The exporter
  does not log it.
- The exporter reads device state. It does not send commands to the
  device. CI runs the image against a dead device address before a
  release, so a broken failure path surfaces in a check run.
- The scrape endpoint publishes unit names and state. Keep it behind
  your own network boundary when those names are private to you.
