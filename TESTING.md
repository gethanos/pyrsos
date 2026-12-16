<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Testing Pyrsos

Thank you for testing. The demo is a **simulation**: two Pyrsos gateways run on your
computer and talk through the Pyrsos simulator. Nothing is transmitted, and no radio is
needed. Everything above the radio link is the real software: Pyrsos-IM, the gateway, its
store, API, events and web interface. The demo is what the 0.1.1 release contains.

The sections after it are for `main` on Linux with a real radio: station setup, the PTT test
into a dummy load, the gateway next to the radio, and verifying a radio model.

## Set up

The quickest way is one line, which installs what is missing, clones Pyrsos into `pyrsos` in
your home directory and starts the demo; run it again to update. On Linux or macOS:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
```

On Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1 | iex"
```

Or step by step: you need Python 3.12 or later, [uv](https://docs.astral.sh/uv/) and git. The
demo is checked on Linux and Windows and should run on macOS too.

```bash
git clone https://github.com/gethanos/pyrsos.git && cd pyrsos
uv sync --extra gateway
uv run python -m pyrsos.demo --fresh
```

On Windows, use PowerShell. Install git, from [git-scm.com](https://git-scm.com/downloads/win)
or with `winget install --id Git.Git -e`, and uv:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then open a new PowerShell window, so that both are found, and run the commands one per line;
the `&&` above needs PowerShell 7, and Windows comes with 5.1:

```powershell
git clone https://github.com/gethanos/pyrsos.git
cd pyrsos
uv sync --extra gateway
uv run python -m pyrsos.demo --fresh
```

If no Python 3.12 or later is installed, uv downloads one for the project. The sections on
real radios below are for Linux only for now; Windows follows before the field tests.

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

Station setup is on `main`, not in the 0.1.1 release. It runs in the browser or in a terminal;
both ask the same steps and write the same station file. Its connection test sends only CAT read
commands: none of them keys the radio or changes a setting. Opening the radio's serial port is
another matter, as the next paragraph explains. It needs Hamlib (Arch
`sudo pacman -S hamlib`, Debian and Ubuntu `sudo apt install libhamlib-utils`, Fedora
`sudo dnf install hamlib`).

**Before the test, connect an antenna or a dummy load.** Opening a serial port raises its RTS
and DTR lines until the gateway lowers them, which it does at once; on some stations even that
moment clicks the transmit relay or keys the radio briefly. No software setting can prevent
that. An antenna or a dummy load protects the radio from a key-up into an open socket; it does
not prevent the key-up. Setup asks you to state that one is connected before it opens a port
that can key the radio: with PTT on RTS or DTR, or through an interface or adapter, whose wiring
the gateway cannot see. If your radio uses hardware handshake and its USB identity does not name
it, setup also asks you to state that the cable does not key the radio on RTS. That includes
the Yaesu radios on their own USB, whose bridge chip interfaces use too. If yours keys on RTS,
answer no: the radio would transmit for as long as the port is open, and setup leaves the port
closed.

Close any other program that uses the radio's serial port: the gateway refuses a port another
program holds, and names it, and while the gateway runs no other program can open it.

Connect the radio by USB, or through its interface, switch it on, and from the repository run
`git pull && uv sync --extra gateway`. Then set up in one of two ways.

**In the browser.** Start the gateway with a station file that does not exist yet:

```bash
uv run python -m pyrsos.gateway ~/pyrsos-station.toml
```

Or install, update and start it in one line, from anywhere:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh -s station
```

With no file there, it starts in setup mode: it opens no radio and listens on this machine only.
It prints an address, `http://127.0.0.1:8080/` unless you give `--port`, and a setup code. Open
the address in a browser on the same machine and type the code. From another computer, open an
SSH tunnel first, as the gateway prints (`ssh -L 8080:127.0.0.1:8080 STATION`), and open the same
address there. Choose your radio, if more than one was found, and enter your callsign. For a
radio behind a USB serial adapter or interface cable, type its model under *Which radio?*; for one
not found at all, use *My radio isn't listed*. Where opening the port can key the radio, tick the
statement that an antenna or a dummy load is connected. Press **Set up**: the gateway finds the
CAT rate, takes the PTT method and sound card from the radio's profile and from what it found on
USB, tests the radio, writes the station file and starts from it on the same address, listing
each step; the page then becomes the station's own and opens **Status**, which shows the radio,
its CAT port and rate, the PTT method, the sound card and the tuner, as the gateway runs them;
**Status** beside **Help** opens it again. It has no modem yet, so the page says so and offers no
message to send. The page stays signed in until you close the browser; to sign in again, or
from another browser, make a token as in [the gateway](#the-ptt-test-and-the-gateway-on-your-radio-on-main-linux)
section below. If the radio does not answer, nothing is saved and the page says what
to check. To change what the gateway chose, see the station file or run the PTT test (see
below) first, open **Advanced**.

**Stop and recover.** On the station's page, **Stop** ends any transmission at once and
keeps the station from transmitting. An operator lifts that, and a stuck PTT, in **Status**
with **Recover**, after checking the radio: the gateway releases PTT again and allows
transmitting only once PTT reads back released. If the radio was off or lost meanwhile, wait
for the gateway's "the radio answers again" line first; until then Recover says the radio does
not answer.

**In a terminal**, with no gateway running:

```bash
uv run python -m pyrsos.gateway.setup ~/pyrsos-station.toml
```

Answer its questions; it ends with a connection test and writes the file.

Please report:

- the radio and how it is connected (built-in USB, or which interface), and whether you set up
  in the browser or in a terminal;
- the Hamlib version (`rigctl --version`);
- whether the wizard found the radio, paired the right sound card and suggested the right model,
  and, for a radio with a built-in tuner, whether it asked about the tuner;
- the connection test's result;
- anything in the radio's checklist or the profile's defaults that is wrong for your radio. A
  profile counts as verified once someone has run [Verifying your radio](#verifying-your-radio)
  on it and is named in it.

In a terminal, paste the wizard's whole output in the report; in the browser, the gateway's
output and anything the page said that looked wrong.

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

The first command prints a sign-in token once, with how to use it. The gateway releases PTT and
reads it back at start-up, watches the radio and serves its web interface and API on the address
in the station file (`http://127.0.0.1:8080` unless set); once running, it prints that address,
the SSH tunnel to reach it from another machine, and how to get a token. It has no modem yet, so it sends and receives nothing:
sessions and messages answer `no_modem_configured`. Stop it with Ctrl-C.

If the radio has a built-in tuner that Hamlib can start, the gateway can start it for you. The
wizard asks whether to use it (the default is no) and for the ranges where you allow a tune to
transmit, in kHz, such as `7000-7200, 14000-14350`; the gateway builds in no band plan. You can
also write them in the station file yourself, in Hz:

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

## Verifying your radio

This procedure checks one radio model on real hardware, once, so that operators after you do
not have to: what the radio does when Pyrsos keys it, releases it, loses it and tunes it. Its
results become the radio's record in [docs/radios](docs/radios/README.md), and your callsign goes
into the radio's profile. It takes about an hour. Everything here is on `main`, Linux only.

**What is checked.** The steps record what the radio did; a radio is not failed for what it is.
A radio that stays in transmit after the program dies, with PTT by CAT, is recorded as such: it
tells the next operator to prefer RTS or DTR. What fails is the gateway, and only in these
cases: it transmits without your typed confirmation or tune request, it reports PTT released
while the radio still transmits, it tunes outside the bands you allowed, or it leaves `rigctld`
running after it ends. Report any of those as a bug.

**Before you start.**

- A dummy load on the antenna socket, rated for the radio's tuning power, which may be more than
  its power setting. The radio at its lowest power. Your hand near its power switch.
- Two terminals on the computer next to the radio, both in the repository:
  `git pull && uv sync --extra gateway`.
- A station file from the setup wizard ([Station setup](#station-setup-with-your-radio-on-main-linux)),
  say `~/pyrsos-station.toml`. Keep its output: it is step 1's result.
- For each PTT method your radio and interface offer (`rts`, `dtr`, `cat`), a copy of the file
  with that method, named after it:

  ```bash
  for m in rts dtr cat; do sed "s/^ptt = .*/ptt = \"$m\"/" ~/pyrsos-station.toml > ~/station-$m.toml; done
  grep '^ptt' ~/station-*.toml
  ```

  Steps 2 and 3 run once with each copy whose method your interface offers; below,
  `~/station-METHOD.toml` stands for the copy of the method being tested.

- Note the radio's firmware version, the Hamlib version (`rigctl --version`), the Pyrsos
  version (`git rev-parse --short HEAD`), and how the radio is connected (built-in USB, or which
  interface). `ls -l /dev/serial/by-id/` shows the port.

**1. The wizard.** Whether it found the radio, suggested the right model and sound card, and the
connection test's result.

**2. The PTT test, for each PTT method.** With `METHOD` replaced, for example `~/station-cat.toml`:

```bash
uv run python -m pyrsos.gateway.ptt_test ~/station-METHOD.toml; echo "exit $?"
```

Record whether the radio transmitted for 2 s and returned to receive, and the test's last lines
and exit status ("PTT released and read back released", `exit 0`).

**3. The program killed while the radio transmits, for each PTT method.** In terminal 1, with
`METHOD` replaced as in step 2:

```bash
uv run python -m pyrsos.gateway.ptt_test ~/station-METHOD.toml --seconds 10
```

Once it says "Keyed." and the radio transmits, in terminal 2:

```bash
pgrep -af pyrsos.gateway.ptt_test           # the PID on the python line, not the uv line
kill -9 PID; sleep 1; pgrep -a rigctld
```

Record whether the radio returned to receive at once, or how long it stayed in transmit and what
ended it (its time-out timer, or you switching it off). `pgrep -a rigctld` should print nothing.

**4. The USB connection lost while the radio transmits.** With the PTT method you will use. Find
the USB device the radio's port belongs to: from the port, up the device tree to the first
directory with a USB vendor ID, which is the radio's own USB device or its interface, never the
hub above it. In terminal 2, with your port from `ls -l /dev/serial/by-id/`:

```bash
PORT=/dev/serial/by-id/YOUR-PORT
DEV=$(readlink -f "/sys/class/tty/$(basename "$(readlink -f "$PORT")")/device")
while [ "$DEV" != / ] && [ ! -f "$DEV/idVendor" ]; do DEV=$(dirname "$DEV"); done
echo "$DEV"; cat "$DEV/idVendor" "$DEV/idProduct"
```

The vendor and product should be those of the radio or its interface (`ls -l /dev/serial/by-id/`
names them); if `$DEV` is `/` or they are a hub's, stop and report it. Start the test with
`--seconds 10` in terminal 1, with `~/station-METHOD.toml`, and once it transmits, in terminal 2:

```bash
echo 0 | sudo tee $DEV/authorized
```

Record what the radio did and the test's last lines; then `echo 1 | sudo tee $DEV/authorized`
and check with `ls -l /dev/serial/by-id/` that the port is back. If you can, repeat it by pulling
the cable instead, and record what the radio did when you plugged it back in.

**5. The gateway.** Start it in terminal 1 and add a token, as in the section above. In
terminal 2:

```bash
T=YOUR_TOKEN; H="Authorization: Bearer $T"; U=http://127.0.0.1:8080/api/v1
curl -s -H "$H" $U/radio; echo
echo 0 | sudo tee $DEV/authorized; sleep 3; curl -s -H "$H" $U/radio; echo
echo 1 | sudo tee $DEV/authorized
for i in $(seq 1 20); do sleep 1; echo "$i $(curl -s -H "$H" $U/radio)"; done
```

The radio view should say `"answers":true` and `"transmit":"ok"`, then `"answers":false` and
`radio_fault` without the device, then answer again, with `"transmit":"ok"` only a moment later,
once PTT reads back released. Stop the gateway with Ctrl-C and record its log.

**6. The tuner, if the radio has one.** For this step, allow only the 20 m band in the station
file, so that the first request below falls outside it:

```toml
[tuner]
kind = "builtin"
bands = [[14000000, 14350000]]
```

Start the gateway, and ask for a tune outside that band, on 7.100 MHz, then inside it, on
14.200 MHz:

```bash
tune() { curl -s -H "$H" -H 'Content-Type: application/json' -X POST $U/radio/tune -d "{\"frequency_hz\": $1}"; echo; }
tune 7100000
tune 14200000; sleep 8; curl -s -H "$H" $U/radio; echo
```

The first is refused with `band` and nothing transmits; the second sets the dial to 14.200 MHz and
tunes. Afterwards, list the bands you actually allow. Record
what the radio did and the gateway's log lines for each, then kill the gateway during a tune, as
in step 3, and record whether the radio finished its tune. If the gateway refuses to start because
Hamlib offers no `TUNE` for your radio, record that instead.

**Sending the results.** Open an issue and choose **Radio verification**. Paste each step's output
and say what the radio did; a step you skipped is fine, say so.

## Reporting

Open an issue and choose **Test report** (it worked, or partly) or **Bug report** (something
went wrong). Please include:

- the version: the output of `git rev-parse --short HEAD`;
- your system (`Linux`, `Windows 11`, `macOS 15`…) and Python version (`uv run python -V`);
- the command you started the demo or the gateway with;
- what you did, what you expected, what happened;
- its terminal output, and a screenshot if it helps; with a radio, also the radio, how it is
  connected and the Hamlib version (`rigctl --version`).

Security problems go privately to the maintainer as [SECURITY.md](SECURITY.md) describes, not
in an issue.

## Not yet

Messages over a real radio (the gateway has no modem yet), many stations on one channel, moving
off the calling frequency and any transmission on the air. **Do not transmit with Pyrsos software** until field testing and the
regulatory review are complete.
