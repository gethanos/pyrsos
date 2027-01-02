<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
<!-- Links are absolute: this text is also the description on GitHub (decision 0167). -->
Made from `main` after its long tests passed. It has the newest changes, for those who want to try them.
**The version to use is the [latest release](https://github.com/gethanos/pyrsos/releases/latest).**

- `Pyrsos-Setup-….exe` for Windows, `pyrsos_…_amd64.deb` for Debian or Ubuntu on a PC, `pyrsos_…_arm64.deb` for Raspberry Pi OS,
  `Pyrsos-….dmg` for Macs with Apple chips, where no station has run with a radio yet. The name has the commit it was made from.
- It talks on the air with stations that run the last release.
- Installing it over a release keeps your station and your messages. The way back is not always open: a newer build can change how messages
  are stored, and a release then refuses them. To be able to go back, copy `pyrsos-station.toml` and `gateway.sqlite3` from your user folder first.
- The files are not signed. On the air, use it for testing only.

[How to install and use it](https://github.com/gethanos/pyrsos/blob/main/TESTING.md). If something is broken, open a
[bug report](https://github.com/gethanos/pyrsos/issues) and give the version that **Status** shows.
