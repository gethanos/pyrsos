<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Testing Pyrsos

Thank you for testing. This release is a **simulation**: two Pyrsos gateways run on your
computer and talk through the Pyrsos simulator. Nothing is transmitted, and no radio is
needed. Everything above the radio link is the real software: Pyrsos-IM, the gateway, its
store, API, events and web interface.

## Set up

You need Python 3.12 or later, [uv](https://docs.astral.sh/uv/) and git. The demo is checked
on Linux and Windows and should run on macOS too.

```bash
git clone https://github.com/gethanos/pyrsos.git && cd pyrsos
uv sync --extra gateway
uv run python -m pyrsos.demo --fresh
```

It prints two addresses (DEMO1 and DEMO2) and a sign-in token for each. Open each address in
its own browser tab and sign in. Press **Help** in the interface for what everything means.

## Things to try

Each takes a few minutes. Note what you expected and what happened; both matter.

1. **First contact.** Wait until each station appears under *Stations* (about half a minute).
   Check what it says: heard, no two-way contact yet, an SNR. Press **Connect** on DEMO1, write
   to DEMO2, reply from DEMO2.
2. **A message before a session.** Restart with `--fresh`, write from DEMO1 to DEMO2 before
   connecting. It should say *Queued, waiting for a session*, then go out when you connect.
3. **Close in the middle.** Send a long message (paste a few paragraphs) and press **Close**
   while it is *Sending*. Connect again: it should go through *Waiting to retry* to *Delivered*,
   and arrive once.
4. **A poor band.** Restart with `--loss 0.2`. Send several messages both ways and watch the
   retries. Every message should end *Delivered*, and arrive once.
5. **Restarts.** Stop the demo (Ctrl+C) in the middle of a conversation and start it again
   *without* `--fresh`: the conversation should still be there, and anything unsent should be
   sent once you connect.
6. **A station that is not there.** Under *Call a station*, connect to `Q9ZZ`. It should say
   *Never heard* and *Calling*, and the call should end in a reported failure. Other sessions
   keep working meanwhile, though they may be slower while it calls.
7. **Two tabs, sign out.** Sign out of DEMO1 and write to it from DEMO2. Sign in to DEMO1 again:
   the message should be there.
8. **Text.** Greek, emoji, long lines, empty lines: what you send should arrive exactly.

## Station setup with your radio (on `main`, Linux)

The setup wizard is on `main`, not in the 0.1.1 release. Its connection test sends only read
commands: none keys the radio or changes a setting. It needs Hamlib (Arch
`sudo pacman -S hamlib`, Debian and Ubuntu `sudo apt install libhamlib-utils`, Fedora
`sudo dnf install hamlib`).

**Before the test, connect an antenna or a dummy load.** Opening a serial port raises its RTS
and DTR lines until the gateway lowers them, which it does at once; on some stations even that
moment clicks the transmit relay or keys the radio briefly. No software setting can prevent
that. An antenna
or a dummy load protects the radio from a key-up into an open socket; it does not prevent the
key-up. The wizard asks you to confirm this before it opens the port; without an antenna or a
dummy load, go on only if you accept a short key-up. If your radio uses
hardware handshake and its USB identity does not name it, the wizard also asks whether it is
connected through an interface that keys the transmitter on RTS. That includes the Yaesu radios
on their own USB, whose bridge chip interfaces use too. With such an interface the radio would
transmit for as long as the port is open, so answer no and do not run the test.

Connect the radio by USB, or through its interface, switch it on, and from the repository run:

```bash
git pull && uv sync --extra gateway
uv run python -m pyrsos.gateway.setup ~/pyrsos-station.toml
```

Answer its questions; it ends with a connection test and writes the file. Please report:

- the radio and how it is connected (built-in USB, or which interface);
- the Hamlib version (`rigctl --version`);
- whether the wizard found the radio, paired the right sound card and suggested the right model;
- the connection test's result;
- anything in the radio's checklist or the profile's defaults that is wrong for your radio. A
  profile counts as verified once someone has checked it on real hardware and is named in it.

Paste the wizard's whole output in the report.

## The PTT test and the gateway on your radio (on `main`, Linux)

**The PTT test transmits.** Set the radio to its lowest power, connect a dummy load to its antenna
socket, and enable the radio's transmit time-out timer if it has one. The test asks you to type
that a dummy load is connected, shows the frequency the radio is on, and transmits there only
after you type yes, for 2 seconds unless you give `--seconds` (1 to 10):

```bash
uv run python -m pyrsos.gateway.ptt_test ~/pyrsos-station.toml
```

Watch the radio: it should transmit for the test's seconds and then return to receive, and the
test should end with "PTT released and read back released". The setup wizard offers the same test
when it has written the station file.

How PTT is keyed decides what happens if the program dies while the radio transmits. With PTT on
RTS or DTR the gateway holds the serial port so that the line drops when the program ends,
however it ends. With PTT by CAT nothing on the computer can unkey the radio once the program is
gone: the radio's own time-out timer, or switching it off, is what remains. If your cable keys
the radio on RTS, prefer `ptt = "rts"`.

The gateway itself runs with:

```bash
uv run python -m pyrsos.gateway.tokens ~/pyrsos-station.toml add me operator
uv run python -m pyrsos.gateway ~/pyrsos-station.toml
```

The first command prints a sign-in token once. The gateway releases PTT and reads it back at
start-up, watches the radio and serves its web interface and API on the address in the station
file (`http://127.0.0.1:8080` unless set). It has no modem yet, so it sends and receives nothing:
sessions and messages answer `no_modem_configured`. Stop it with Ctrl-C.

If the radio has a built-in tuner, the gateway can start it for you. Add to the station file the
ranges where you allow a tune to transmit, in Hz; the gateway builds in no band plan:

```toml
[tuner]
kind = "builtin"
bands = [[7000000, 7200000], [14000000, 14350000]]
```

Then, with the gateway running and a dummy load connected, ask for a tune with your token:

```bash
curl -s -X POST -H "Authorization: Bearer YOUR_TOKEN" -H "Content-Type: application/json" \
  -d '{"frequency_hz": 14200000}' http://127.0.0.1:8080/api/v1/radio/tune
```

The radio's own tuner then runs as when you press its TUNE key, transmitting at the power the
radio uses for tuning, which may be more than its power setting. The radio ends its tune; the
gateway does not cut it short. A tune still transmitting after the station file's
`limits.max_key_down_s` (30 s unless set) is reported as failed, and nothing transmits until the
radio reads back released.

Please report the radio, how it is connected, the PTT method, the Hamlib version, the whole
output of the PTT test and what the radio did.

## Reporting

Open an issue and choose **Test report** (it worked, or partly) or **Bug report** (something
went wrong). Please include:

- the version: the output of `git rev-parse --short HEAD`;
- your system (`Linux`, `Windows 11`, `macOS 15`…) and Python version (`uv run python -V`);
- the command you started the demo with;
- what you did, what you expected, what happened;
- the demo's terminal output, and a screenshot if it helps.

Security problems go privately to the maintainer as [SECURITY.md](SECURITY.md) describes, not
in an issue.

## Not part of this release

Real radios and modems, many stations on one channel, moving off the calling frequency and any
transmission on the air. **Do not transmit with Pyrsos software** until field testing and the
regulatory review are complete.
