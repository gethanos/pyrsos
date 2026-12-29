<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Testing Pyrsos

Thank you for testing. The demo is a **simulation**: two Pyrsos gateways run on your computer and
talk through the Pyrsos simulator. Nothing is transmitted and no radio is needed. The sections
after it are for a real radio, on Linux.

## Set up

One line installs what is missing, clones Pyrsos into `pyrsos` in your home directory and starts
the demo; run it again to update. On Linux or macOS:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh
```

On Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1 | iex"
```

Or by hand, with git and [uv](https://docs.astral.sh/uv/) installed (on Windows, one command per
line):

```bash
git clone https://github.com/gethanos/pyrsos.git && cd pyrsos
uv sync --extra gateway
uv run python -m pyrsos.demo --fresh
```

It prints two addresses (DEMO1 and DEMO2). Open each one in its own browser tab. **Help** in the
interface explains everything on the page.
The page is in English and in Greek: it follows your browser, and the list at its top changes it.

## Things to try

Note what you expected and what happened; both matter.

1. **First contact.** Wait until each station appears under *Stations* (about half a minute).
   It should say heard, no two-way contact yet, with an SNR. Press **Connect** on DEMO1, write
   to DEMO2, reply from DEMO2.
2. **A message before a session.** Restart with `--fresh` and write from DEMO1 to DEMO2 before
   connecting. It should say *Queued, waiting for a session*, then go out when you connect.
3. **Close in the middle.** Send a long message and press **Close** while it is *Sending*.
   Connect again: it should go through *Waiting to retry* to *Delivered*, and arrive once.
4. **A poor band.** Restart with `--loss 0.2` and send several messages both ways. Every message
   should end *Delivered*, and arrive once.
5. **Restarts.** Stop the demo (Ctrl+C) mid-conversation and start it again *without* `--fresh`:
   the conversation should still be there, and anything unsent should go once you connect.
6. **A station that is not there.** Under *Call a station*, connect to `Q9ZZ`. It should say
   *Never heard* and *Calling*, and end in a reported failure, while other sessions keep
   working.
7. **The page closed.** Close DEMO1's tab and write to it from DEMO2. Open its address again: the
   message should be there.
8. **Text.** Greek, emoji, long lines, empty lines: what you send should arrive exactly.
9. **Answering.** On DEMO2, untick *Answer calls automatically*, close the session and connect from
   DEMO1 again. DEMO2 should say *DEMO1 is calling*. Accept once, decline once, and once do nothing
   for a minute: that call should then be under *Missed calls*.

## Station setup with your radio (Linux)

You need Hamlib: Arch `sudo pacman -S hamlib`, Debian and Ubuntu
`sudo apt install libhamlib-utils`, Fedora `sudo dnf install hamlib`.

**Connect an antenna or a dummy load first.** Opening a serial port raises its RTS and DTR lines
for a moment, before the gateway lowers them; on some stations that moment is enough to key the
radio, and no setting can prevent it. So setup asks you to confirm the load before it opens a port
that can key the radio: one with PTT on RTS or DTR, or one behind an interface or adapter, since
the gateway cannot see how those are wired. For a radio with hardware handshake that its USB
identity does not name, including Yaesu radios on their own USB, setup also asks you to confirm
that the cable does not key the radio on RTS. If it does, answer no: the radio would transmit for
as long as the port is open, and setup leaves the port closed.

Close any other program that uses the radio's serial port, connect the radio and switch it on.
Then start setup:

```bash
curl -LsSf https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.sh | sh -s station
```

With no file there, it starts in setup mode and prints an address and a setup code. Open the
address in a browser and type the code. Choose your radio and enter your callsign; for a radio
behind a USB serial adapter or interface cable, type its model under *Which radio?*, and for one
not found at all, use *My radio isn't listed*. Press **Set up**. The gateway tests the radio,
writes the station file (`~/pyrsos-station.toml`) and starts the station; **Status** shows what
it uses. If the radio does not answer, nothing is saved and the page says what to check. If you
later plug the radio's sound card into another USB port, **Status** shows it there: press **Use it**.

Without a browser, the terminal wizard does the same:
`uv run python -m pyrsos.gateway.setup ~/pyrsos-station.toml`, from the `pyrsos` directory.

**Stop** on the station's page ends any transmission at once and keeps the station from
transmitting until an operator presses **Recover** in **Status**, after checking the radio. Status
opens by itself for the operator who pressed Stop. If the
radio was off or lost meanwhile, wait for the gateway's "the radio answers again" line first;
until then Recover says the radio does not answer.

Please report the radio, how it is connected, the Hamlib version (`rigctl --version`), whether
setup found the radio and the right sound card, and anything that looked wrong, with the
gateway's output.

## Station setup with your radio (Windows)

New. One station has run on it so far, with a Xiegu G90 ([results](docs/radios/xiegu-g90.md)). Make the first tests at low power
into a dummy load. You need Windows 10 or 11 on a 64-bit PC, and the driver of your cable or radio, so that
its COM port shows in the Device Manager.

What [Linux](#station-setup-with-your-radio-linux) says about the load, the RTS and DTR lines and other programs on the radio's
port holds here too. Connect the radio, switch it on, and type in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "& ([scriptblock]::Create((irm https://raw.githubusercontent.com/gethanos/pyrsos/main/tools/try.ps1))) station"
```

It installs git and uv if they are missing, Pyrsos into the folder `pyrsos` of your user folder, and Hamlib 4.7.1 for Pyrsos
alone. Then it starts setup in the browser, as on Linux. The station file is `pyrsos-station.toml` in your user folder. The same
line updates Pyrsos and starts the station later.

- **The sound card belongs to Pyrsos** while the gateway runs: other programs cannot play on it or record from it, and Windows'
  sounds do not go on the air.
- **To stop,** press Ctrl+C in its window, or close the window, which then stays for two or three seconds. A transmission is ended
  first.
- **Other devices:** when you open the gateway to the local network, Windows asks whether to let Python through its firewall.
  Allow it for private networks.
- **The clock,** before a contact: `w32tm /query /status` tells when Windows last set it.

The commands in the rest of this document that start with `uv run` work in PowerShell from the `pyrsos` folder, with
`$HOME\pyrsos-station.toml` in place of `~/pyrsos-station.toml`.

## The PTT test and the gateway on your radio

**The PTT test transmits.** Set the radio to its lowest power, connect a dummy load, and enable
its transmit time-out timer if it has one. From the `pyrsos` directory:

```bash
uv run python -m pyrsos.gateway.ptt_test ~/pyrsos-station.toml
```

It asks you to confirm the dummy load and transmits for 2 seconds on the frequency shown. It
should end with "PTT released and read back released".

If the program dies while the radio transmits: with PTT on RTS or DTR, the line drops when the
program ends, however it ends, and the radio returns to receive. With PTT by CAT, nothing on the
computer can unkey the radio once the program is gone; only its time-out timer or its power switch
ends it. If your cable keys the radio on RTS, choose **RTS** as the PTT
method in setup, under **Advanced**.

To run the gateway again later (it runs until Ctrl-C):

```bash
uv run python -m pyrsos.gateway ~/pyrsos-station.toml
```

It prints what to open and how. On that computer, or through an SSH tunnel to it, the page needs no sign-in.

**Status**, **Check for a newer version** says whether there is a newer release, and how to update. The gateway also looks
by itself, once a day while the page is open, until you turn that off there. It sends nothing about your station.

### Other devices

On the gateway's computer open **Status**, **Advanced**, **Other devices** and turn on **Open to the local network**. The
page shows an address such as `http://192.168.1.20:8080/`: open it on the phone or the other computer. Then name the device,
press **Make a token** and type or paste the token there once. You can revoke it in the same place. If the address does not
answer, let TCP port 8080 through the computer's firewall.

This is not encrypted, so do it at home and not on a network you share with strangers. Without a certificate the gateway
refuses every address that is not on a local network.

A certificate is optional. To use `https`, make one, with your computer's address in place of 192.168.1.20:

```bash
cd ~ && openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=pyrsos" \
  -addext "subjectAltName=IP:192.168.1.20" -keyout pyrsos.key -out pyrsos.crt
```

Add `tls_cert = "pyrsos.crt"` and `tls_key = "pyrsos.key"` under `[api]` in the station file and start the gateway again. Its
addresses, also on its own computer, then begin with `https`, and each browser warns once, since you made the certificate
yourself.

**Modem.** It is experimental. It has keyed one radio, the Xiegu G90
([results](docs/radios/xiegu-g90.md)), and has not yet carried a message between two radios.
Setup turns it on when the radio's sound card is connected. The modem library comes with Pyrsos for 64-bit
Linux, on x86-64 and ARM; on another computer, build it as [native/modem](native/modem/README.md) says. On
the page, choose a **band**: the radio goes to its calling frequency, in the data mode, and the gateway
finds the receive level. When a station calls yours, the page asks you to accept or decline, or answers
by itself if you tick *Answer calls automatically*.
The transmit level starts very low. **Status**, then **Check the transmit level**, finds the right one
for your radio, cable and sound card with some short bursts, into an antenna or a dummy load. Type in the
highest power your radio shows for each. Listen
first, since the bursts do not wait for a clear channel. The level belongs to the power the radio is set
to: with another power, check it again. Without a browser, with the gateway stopped:

```bash
uv run python -m pyrsos.gateway.set_levels ~/pyrsos-station.toml
```

**Built-in tuner.** If Hamlib can start the radio's own tuner, the page has a **Tune** button beside the
band. `kind = "none"` under `[tuner]` in the station file takes it away. Without a browser, with the gateway
running and an antenna or a dummy load connected:

```bash
U=http://127.0.0.1:8080/api/v1; T=$(curl -s -X POST $U/local | cut -d'"' -f4)
curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
  -d '{"frequency_hz": 14200000}' $U/radio/tune
```

The radio tunes as with its TUNE key, at its tuning power, which may be more than its power
setting.

## A contact between two stations

For two operators who are both at their radios and can reach each other another way, such as by phone. No message has
passed between two real radios yet, so expect surprises, and write them down.

**Before.** Both stations:

- install the same version: run the one line of [Station setup](#station-setup-with-your-radio-linux) again, and compare
  `git -C ~/pyrsos rev-parse --short HEAD`;
- set the power you will use, then **Status**, **Check the transmit level**;
- have the computer's clock right: the two records are compared by it. `timedatectl` should say
  `System clock synchronized: yes`;
- choose a frequency that your licence and the band plan allow for this signal, and listen to it first. **Use the dial's
  frequency** makes any frequency the one Pyrsos works on. Both dials have to agree within 50 Hz;
- **to be seen without a call,** on the version of `main`: turn on **Let other stations see this one**, under the stations. The
  first beacon goes out within a few minutes, the next ones 10 to 17 minutes apart. The page says when. The other
  station should list yours under **Stations**, with the signal-to-noise ratio. The radio transmits by itself while this is on.

**The contact.** Note the time in UTC at each step, and what each page says.

1. One station calls: **Connect**, with the other's callsign. The other accepts.
2. One short message each way. Each should become *Delivered*, and arrive once.
3. A long message, then three short ones in a row.
4. **Close**. Then the other station calls.
5. On 30 m, the same again with the narrow signal.

If a call is not answered, let it end by itself: the record shows whether the other station heard any of it.

## Sending what happened

The gateway keeps a record beside the station's store: every burst it sent, every frame it heard with its mode and
signal-to-noise ratio, each event and each line of its log, up to 25 MB. **The text of messages is not in it,** yours or anyone's:
of a message it says only when it went, in how many parts, how large they were and what became of them. After a test, on each
station's computer:

```bash
cd ~/pyrsos && uv run python -m pyrsos.gateway.report ~/pyrsos-station.toml
```

It packs the record, the log if you keep one, the station file and the versions into one file beside the station file, and prints
its name: `pyrsos-report-CALLSIGN-DATE-TIME.zip`. The gateway may go on running. No text of a message, no token and no key is in it. The callsigns that
were heard are. To bring it from a
Raspberry Pi to the computer you are at:

```bash
scp USER@ADDRESS:pyrsos-report-*.zip .
```

Send the files of both stations together, with a few lines about each: the radio and how it is connected, the power, the antenna,
where the station was, and the times you noted. To look into a record yourself, with the newest lines last:

```bash
tail -n 40 ~/gateway.record.jsonl                      # everything
grep '"kind": "heard"' ~/gateway.record.jsonl | tail   # what was heard
```

`record = false` under `[log]` in the station file turns the record off.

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
- A station file from [setup](#station-setup-with-your-radio-linux), and a copy for each PTT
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

## Reporting

Open an issue and choose **Test report** or **Bug report**, with:

- the version (`git rev-parse --short HEAD`), your system and Python version (`uv run python -V`);
- the command you started with;
- what you did, what you expected, what happened, and the terminal output;
- with a radio: the radio, how it is connected, and [the station's report](#sending-what-happened).

Security problems go privately as [SECURITY.md](SECURITY.md) describes.

## Not yet

A message between two real radios, and moving off the calling frequency on a real radio. **Until field testing is complete, use on the air is for
testing,** and no message should depend on it. Operators use it at their own responsibility.
