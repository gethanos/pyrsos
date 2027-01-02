<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Using and testing Pyrsos

Thank you for testing. Pyrsos is experimental: use it on the air for testing only.

- [With a radio, on Windows](#windows)
- [With a radio, on Debian, Ubuntu or Raspberry Pi OS](#debian-ubuntu-or-raspberry-pi-os)
- [With a radio, on macOS](#macos)
- [With a radio, on other Linux](#other-linux)
- [Without a radio](#without-a-radio)
- [First steps](#first-steps) on the page
- [A contact between two stations](#a-contact-between-two-stations)
- [Sending what happened](#sending-what-happened)
- [Commands and details](#commands-and-details), only if you need them
- [Verifying your radio](#verifying-your-radio), for a radio that nobody has tried

## Before you start with a radio

1. **Connect an antenna or a dummy load.** The radio can transmit for a moment when its port is opened.
2. **Set a low power** for the first tests.
3. **Close other programs that use the radio.** Only one at a time can have its port.

## Windows

For 64-bit Windows 10 and 11. The radio or its cable needs its maker's driver, so that a COM port shows in the Device Manager.

1. Download the `.exe` file from the [latest release](https://github.com/gethanos/pyrsos/releases/latest) and run it.
2. If Windows says that it protected your PC, press **More info**, then **Run anyway**. The file is not signed.
3. Start **Pyrsos** from the Start menu. Its page opens in the browser.
4. Choose your radio, enter your callsign and press **Set up**.

While the station runs, there is a **flame beside the clock**. A double click opens the page. A right click has the report, the log and
**Exit**. The station goes on when you close the browser, and may answer calls or send beacons: to end it, choose Exit,
or **Status**, **End Pyrsos** on the page.

**To update,** choose Exit and run the newer `.exe` file. **To remove it,** use Windows' list of installed apps. Your station and your
messages stay in your user folder either way.

Hamlib and Python are included. If other programs brought their own, nothing changes for them.

## Debian, Ubuntu or Raspberry Pi OS

For Debian 12, Ubuntu 24.04, Raspberry Pi OS from 2023, or later, all 64-bit.

1. Download the `.deb` file from the [latest release](https://github.com/gethanos/pyrsos/releases/latest): `amd64` for a PC, `arm64` for a Raspberry Pi.
2. In a terminal, in the folder where the file is:

   ```bash
   sudo apt install ./pyrsos_*.deb
   ```

3. Start **Pyrsos** from the menu of programs. Its page opens in the browser. On a computer without a screen, log in again, type `pyrsos`,
   and use the SSH line that it prints.
4. Choose your radio, enter your callsign and press **Set up**.

The station goes on when you close the browser, and may answer calls or send beacons. To end it: **Status**, **End Pyrsos** on the page, or
Ctrl+C where you typed `pyrsos`.

**To update,** end Pyrsos and install the newer file the same way. **To remove it,** `sudo apt remove pyrsos`. Your station and your messages
stay in your user folder either way.

## macOS

For Macs with Apple chips. **No station has run there with a radio yet.** Before it transmits for the first time, Pyrsos says so and asks
you. Keep the radio's power switch at hand. The radio or its cable may need its maker's driver.

1. Download the `.dmg` file from the [nightly build](https://github.com/gethanos/pyrsos/releases/tag/nightly), open it and drag **Pyrsos** to
   **Applications**.
2. Start **Pyrsos**. macOS says that it could not check it, since it is not signed with a certificate: press **Done**. Open **System Settings**,
   **Privacy & Security**, and near the end press **Open Anyway**. This is needed once for each version.
3. Its page opens in the browser. Choose your radio, enter your callsign and press **Set up**.
4. When macOS asks whether Pyrsos may use the microphone, allow it. For macOS every sound card's input is a microphone, also your radio's.

While the station runs, there is a **flame in the Dock**. A click opens the page. A right click has the report, the log, the demo and **Quit**. The
station goes on when you close the browser, and may answer calls or send beacons: to end it, choose Quit, or **Status**, **End Pyrsos** on
the page. The Mac does not fall asleep by itself meanwhile. If you close its lid, the station ends first, and starts again when the Mac wakes.

**To update,** quit Pyrsos and put the newer app in its place. **To remove it,** move the app to the Trash. Your station and your messages stay
in your user folder either way.

## Other Linux

1. Run this line in a terminal. It installs Pyrsos and starts it. If git or Hamlib is missing, it gets them from your distribution
   (Fedora, Arch, Debian and what builds on them) and asks for your password:

   ```bash
   curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh -s station
   ```

2. Open the address it prints in a browser on the same computer. For a computer without a screen, it prints an SSH line too.
3. Choose your radio, enter your callsign and press **Set up**.

Ctrl+C ends the station. The same line updates Pyrsos and starts it again.

## Without a radio

The demo runs two stations on your computer. Nothing is transmitted.

- **Windows, or Linux with the `.deb` file:** **Pyrsos demo** in the menu.
- **macOS:** right-click the flame, **Demo, without a radio**.
- **Other Linux:**

  ```bash
  curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
  ```

Open both pages, press **Connect** on one and write. Things to try, and to report if they do not work:

1. Write before you connect. The message waits, and goes out when you connect.
2. Press **Close** while a long message is on its way, then connect again. It should arrive once.
3. Stop the demo in the middle and start it again. The conversation should still be there.
4. Call `Q9ZZ`, which does not exist. The call should give up and say so.
5. Untick *Answer calls automatically*, and call that station from the other: accept once, decline once, and once do nothing.

## First steps

1. **Choose a band.** The gateway sets the radio's frequency and mode, and finds the receive level.
2. **Set the transmit level, once:** **Status**, **Check the transmit level**. The radio sends short bursts; type the highest power it shows
   for each. Listen first, since the bursts do not wait for a clear channel. With another power on the radio, do it again.
3. **Call a station:** type its callsign and press **Connect**.
4. **To be seen without a call,** turn on **Let other stations see this one**. The radio then sends a short beacon by itself every 10 to 17
   minutes.

- **Stop** ends a transmission at once. The station then sends nothing until you press **Recover** under **Status**.
- **Pause** keeps the station quiet, for example while you change the antenna.
- **Send anyway** sends one call although the channel seems busy.

### Other devices

To use the page from a phone or another computer at home: **Status**, **Settings**, **Other devices**, turn on **Open to the local network**,
name the device and press **Make a token**. Open the address that the page shows on the device, and type the token there once. If the
address does not open, let TCP port 8080 through the computer's firewall; on Windows, allow Python for private networks when Windows asks.

The connection is not encrypted: use it at home, not on a network you share with strangers.

## A contact between two stations

For two operators who are both at their radios and can reach each other another way, such as by phone. The field
tests are under way, so expect surprises.

**Before,** on both sides:

- the same version, as **Status** shows it;
- the transmit level checked at the power you will use;
- the computer's clock right, since the two records are compared by it;
- a frequency that your licence and the band plan allow for this signal. Listen to it first. **Use the dial's frequency** makes any
  frequency the one Pyrsos works on; the two dials have to agree within 50 Hz.

**The contact.** Note the time in UTC at each step.

1. One station calls and the other accepts.
2. One short message each way. Each should become *Delivered*, and arrive once.
3. A long message, then three short ones in a row.
4. **Close**. Then the other station calls.
5. On 30 m, the same again with the narrow signal.

If a call is not answered, let it end by itself: the record shows whether the other station heard any of it.

## Sending what happened

The station keeps a record of the signals it sent and heard, with times and strength. **The text of messages is never in it;** the
callsigns are. Nothing is sent by itself: you decide.

- **Windows and macOS:** right-click the flame, **Report after a test**.
- **Linux with the `.deb` file:** **Pyrsos, report after a test** in the menu, or `pyrsos report`.
- **Other Linux:** `cd ~/pyrsos && uv run python -m pyrsos.gateway.report ~/pyrsos-station.toml`

It makes one file in your user folder, `pyrsos-report-CALLSIGN-DATE-TIME.zip`. Open an issue on GitHub, choose **Test report**, attach
the file, and add your radio, how it is connected, the power, the antenna and what you saw. If you can, send the files of both stations.

If something is broken, choose **Bug report** and say what you did, what you expected and what happened. Security problems go privately, as
[SECURITY.md](SECURITY.md) describes.

## Commands and details

None of this is needed to use Pyrsos.

**How commands begin.** With the `.deb` file, `pyrsos help` lists them. On other Linux, `uv run python`, in the `pyrsos` folder. On Windows, in PowerShell, `& "$env:LOCALAPPDATA\Programs\Pyrsos\python\python.exe"`
in its place, and `$HOME\pyrsos-station.toml` for the station file. On macOS, in Terminal, `/Applications/Pyrsos.app/Contents/Resources/python/bin/python3 -I -B`.
End Pyrsos first.

| | |
| --- | --- |
| Set up in a terminal, also where the page does not open | `uv run python -m pyrsos.gateway.setup ~/pyrsos-station.toml` |
| Find the transmit level | `uv run python -m pyrsos.gateway.set_levels ~/pyrsos-station.toml` |
| Test PTT for 2 s. **It transmits:** lowest power, dummy load | `uv run python -m pyrsos.gateway.ptt_test ~/pyrsos-station.toml` |
| Start the station on Linux without updating it | `uv run python -m pyrsos.gateway ~/pyrsos-station.toml` |
| The demo on a poor band, with empty stores | `uv run python -m pyrsos.demo --loss 0.2 --fresh` |

**PTT.** If your cable can key the radio, use RTS or DTR, under **Advanced** in setup: the line drops when the program ends, however it ends.
With PTT by CAT, a radio can stay in transmit if the program dies; only its time-out timer or its power switch then ends it.

**Files,** in your user folder: `pyrsos-station.toml` has the settings, `gateway.sqlite3` the messages, `gateway.record.jsonl` the record, up to
25 MB. In the settings, `record = false` under `[log]` turns the record off, and `kind = "none"` under `[tuner]` takes the **Tune** button away.

**The sound card** belongs to Pyrsos on Windows and macOS while the station runs: other programs cannot play through it, and the system's sounds do not go on the air.

**`https`** is optional. Make a certificate, with your computer's address in place of 192.168.1.20:

```bash
cd ~ && openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=pyrsos" \
  -addext "subjectAltName=IP:192.168.1.20" -keyout pyrsos.key -out pyrsos.crt
```

Add `tls_cert = "pyrsos.crt"` and `tls_key = "pyrsos.key"` under `[api]` in the settings and start the station again. Each browser warns once,
since you made the certificate yourself.

### The nightly build

The [release](https://github.com/gethanos/pyrsos/releases/latest) is the version to use. The
[nightly build](https://github.com/gethanos/pyrsos/releases/tag/nightly) has the newest changes, for those who want to try them: the same
files, and the app for macOS, made each night from `main` if its long tests pass. It talks on the air with stations that run the last release. Pyrsos tells you of
new releases only, not of nightly builds.

For who develops: with git and uv, this line in PowerShell installs `main` and starts the station in that window:

```powershell
powershell -ExecutionPolicy ByPass -c "& ([scriptblock]::Create((irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1))) station"
```

## Verifying your radio

This checks one radio model on real hardware, once, so that operators after you do not have to.
The results become the radio's record in [docs/radios](docs/radios/README.md), and your callsign
goes into its profile. It takes about an hour, on Linux.

The steps record what the radio does; a radio does not fail. The gateway fails if it transmits
without your confirmation or tune request, reports PTT released while the radio transmits, tunes
on another frequency than you asked for, or leaves `rigctld` running after it ends. Report any
of those as a bug.

**Before you start.**

- A dummy load rated for the radio's tuning power, the radio at its lowest power, your hand near
  its power switch.
- Two terminals, both in the `pyrsos` directory, after `git pull && uv sync --extra gateway`.
- A station file from setup, and a copy for each PTT
  method your interface offers:

  ```bash
  for m in rts dtr cat; do sed "s/^ptt = .*/ptt = \"$m\"/" ~/pyrsos-station.toml > ~/station-$m.toml; done
  ```

  Below, `~/station-METHOD.toml` is the copy of the method being tested.
- Note the radio's firmware version, `rigctl --version`, `git rev-parse --short HEAD`, and how the
  radio is connected.

**1. Setup.** Whether it found the radio, the right model and sound card, and its result.

**2. The PTT test, for each PTT method.**

```bash
uv run python -m pyrsos.gateway.ptt_test ~/station-METHOD.toml; echo "exit $?"
```

Record whether the radio transmitted for 2 s and returned to receive, and the last lines and exit
status.

**3. Killed while transmitting, for each PTT method.** In terminal 1:

```bash
uv run python -m pyrsos.gateway.ptt_test ~/station-METHOD.toml --seconds 10
```

Once it says "Keyed.", in terminal 2:

```bash
pgrep -af pyrsos.gateway.ptt_test           # the PID on the python line, not the uv line
kill -9 PID; sleep 1; pgrep -a rigctld
```

Record whether the radio returned to receive at once, or what ended its transmission.
`pgrep -a rigctld` should print nothing.

**4. USB lost while transmitting.** Find the radio's own USB device (not the hub above it), with
your port from `ls -l /dev/serial/by-id/`:

```bash
PORT=/dev/serial/by-id/YOUR-PORT
DEV=$(readlink -f "/sys/class/tty/$(basename "$(readlink -f "$PORT")")/device")
while [ "$DEV" != / ] && [ ! -f "$DEV/idVendor" ]; do DEV=$(dirname "$DEV"); done
echo "$DEV"; cat "$DEV/idVendor" "$DEV/idProduct"
```

If the IDs are a hub's, or `$DEV` is `/`, stop and report it. Start the test with `--seconds 10`
in terminal 1, and once it transmits, in terminal 2:

```bash
echo 0 | sudo tee $DEV/authorized
```

Record what the radio did and the test's last lines, then reconnect it and check that the port is
back:

```bash
echo 1 | sudo tee $DEV/authorized; sleep 2; ls -l /dev/serial/by-id/
```

**5. The gateway.** Start the gateway in terminal 1. In terminal 2:

```bash
U=http://127.0.0.1:8080/api/v1; T=$(curl -s -X POST $U/local | cut -d'"' -f4); H="Authorization: Bearer $T"
curl -s -H "$H" $U/radio; echo
echo 0 | sudo tee $DEV/authorized; sleep 3; curl -s -H "$H" $U/radio; echo
echo 1 | sudo tee $DEV/authorized
for i in $(seq 1 20); do sleep 1; echo "$i $(curl -s -H "$H" $U/radio)"; done
```

Expected: `"answers":true`, then `"answers":false` with `radio_fault`, then answering again and
`"transmit":"ok"` once PTT reads back released. Record the gateway's log.

**6. The tuner, if the radio has one.** Start the gateway and ask for a tune, with the radio on another band:

```bash
tune() { curl -s -H "$H" -H 'Content-Type: application/json' -X POST $U/radio/tune -d "{\"frequency_hz\": $1}"; echo; }
tune 14200000; sleep 8; curl -s -H "$H" $U/radio; echo
```

The radio goes to 14.200 MHz and tunes there. Then kill the gateway during a tune, as in step 3, and
record whether the radio finished it.

**Sending the results.** Open an issue, choose **Radio verification**, and paste each step's
output; a skipped step is fine, say so.
