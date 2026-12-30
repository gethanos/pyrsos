<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0094 Station setup in the browser

- Task: station setup (Guide 4.1), after the first public release
- Status: accepted
- Wire impact: none

## Context

The station is set up by a terminal wizard (decision 0085) that writes the first station
file; the gateway does not start without one. The station-setup goal is that a radio with
built-in USB is set up in under five minutes by choosing its model and USB port. Many
operators also use the gateway through its web interface, and some run it headless, over SSH
or from scripts; both ways of setting up a station are wanted, without a second
implementation of either. Setting up in the browser means the
gateway runs before a station file exists, and a page that can open the radio's port and key
it must be reachable only by the person at the station.

## Decisions

1. **Setup mode.** The gateway started with a station file path where no file exists starts in
   setup mode. A file that exists is never replaced: one that does not load refuses start-up
   as before. In setup mode the gateway:
   - opens the store at the path the station file will name (beside the station file, as the
     terminal wizard does) and opens no radio, no modem and no runtime;
   - listens on 127.0.0.1 only, whatever any option says, on the port given (default 8080);
   - serves the web interface and the setup endpoints, and answers every other endpoint 503
     `setup_mode`;
   - prints on its standard output the address to open and a setup code, and says how to
     reach it from another machine through an SSH tunnel (`ssh -L 8080:127.0.0.1:8080
     STATION`).
2. **Four checks on every setup request.** A setup request is served only when all hold:
   - the connection comes from a loopback address (127.0.0.0/8 or ::1, either written as an
     IPv4-mapped IPv6 address), as the socket reports it, never as a header says;
   - its `Host` header names a loopback host (`127.0.0.1`, `localhost` or `[::1]`, with or
     without the port), so a web page cannot reach it by renaming its own address to the
     gateway's;
   - it carries no `Forwarded`, `X-Forwarded-For` or `X-Real-IP` header, because a request
     relayed by a proxy on the station is not a request from the person at it;
   - an `Origin` header, where the browser sends one, is the gateway's own origin (the scheme,
     loopback host and port it serves), so a page from another site that the operator's
     browser opens cannot send setup requests to the gateway.

   A request that fails a check answers 403 `setup_local_only` and is logged. The first three
   checks keep out requests from other machines and from other names; the fourth keeps out
   other sites in the operator's own browser. Beyond them, nothing that sets up the station
   rides on what a browser sends by itself: the token travels only in the `Authorization`
   header, never in a cookie; request bodies must be JSON (`Content-Type:
   application/json`), which a form on another site cannot send without the browser asking the
   gateway first; and the gateway sends no CORS headers, so that request is refused.
3. *Changed since in 0163: there is no setup code any more.*
   **The setup code.** Setup mode makes one code of 128 random bits for each run of the
   gateway and keeps it in memory only; it is printed on standard output with the address
   and is not written to the gateway's log or to the store. `POST /api/v1/setup/claim` with the code and a client name:
   - compares the code in constant time, counts a wrong one, consumes a right one and issues
     the first operator token in one step under one lock, so requests at once are taken one
     by one: two cannot both claim the code, and wrong codes sent together are each counted;
   - stores the client like any other (decision 0054): only the token's hash, role operator;
   - returns the token once. A wrong code answers 403 and is logged; after five wrong codes
     the code is discarded and claiming needs a restart, which prints a new one. Under a service manager that keeps
   standard output, the code is as readable as that output; it ends with the run, and is
   spent once claimed.

   A code that was claimed cannot be claimed again in that run. Without a station file
   nothing issues tokens but the claim; the token tool needs a station file, as before.

   The claimed token is an ordinary operator token (decision 0054): it does not expire, its
   hash is all the store keeps, and it is revoked with the token tool once the station file
   exists. In setup mode it authorizes only the setup endpoints. After setup it authorizes
   what any operator token does, and no more: no role keys the radio except through the
   transmit controller's grants.
4. **What setup can do, and with what.** Every setup endpoint but the claim needs the claimed
   operator token, besides the checks of point 2. They are the terminal wizard's steps, built
   on the same code, which moves out of the terminal wizard into a setup module both use:
   - the installed Hamlib's models, the radio profiles and the discovered radios;
   - the connection test (read commands only, decision 0085), after the confirmations the
     terminal wizard asks before opening a port: that opening it can key some interfaces
     briefly, and for a hardware-handshake model whose USB identity does not name the radio,
     whether its interface keys on RTS;
   - the PTT test (decision 0089), with its own confirmations typed by the operator: a dummy
     load is connected, and the radio may transmit on its frequency for the test's seconds,
     at most ten; it runs through the transmit controller as `ptt_test.py` does;
   - the station file: the choices checked and the file shown exactly as it will be written.

   The setup module holds the choices, their defaults and checks, the confirmations, the
   tests and the station file. The browser and the terminal are two front ends on it: a step
   added to setup, such as the built-in tuner, is written once there and asked by both. The
   wizard's logic moves into the module; it is not copied, and the browser does not drive the
   terminal wizard. Each front end keeps only how it asks and shows.

   One radio operation runs at a time; another answers 409. The radio's port is opened for an
   operation and closed after it, as in the terminal wizard; setup mode never holds it.
5. **The choices a radio with built-in USB needs.** The operator chooses the radio found on USB
   and its model, and enters the station's callsign. The PTT method, the CAT rate and the
   sound card default to the profile's and to what discovery paired, and are shown for review,
   not asked. The model's checklist is shown before saving. A built-in tuner is a choice only
   for a model whose Hamlib caps offer TUNE (decision 0090), with the bands where a tune may
   transmit; off by default.
6. **Saving, and leaving setup mode.** `POST /api/v1/setup/save` runs under the lock of radio
   operations, so one save runs at a time. It writes the station file to a temporary file
   beside it and flushes it to disk, then creates the station file from it with a hard link,
   which the operating system refuses if the name exists; a rename is not used, because it
   replaces a file that exists. The temporary file is removed either way. A file that exists
   answers 409 and is left as it is. The new file is read back exactly as the gateway reads
   it; one that does not load is removed and the save answers with its problems.

   A saved file ends setup mode in the same process: the setup endpoints close, and the
   gateway starts from the file as if started with it. The file keeps the port setup ran on
   and names the store setup used. The save answers once that start-up has finished:
   - the gateway runs, and the web interface, still signed in, shows the station; a radio
     that does not answer or a PTT that is not verified leaves it running with transmission
     inhibited, as any start-up does (decision 0089);
   - or start-up refuses, as it would from the command line, for example because the port
     may not be opened (decision 0085): the save answers with the reason, which the gateway
     also prints and logs, and the gateway exits with status 1. The saved file stays.

   A gateway whose station file exists never returns to setup mode, whatever happened before.
   Started again, it starts from that file, or refuses it with the reason, as any gateway
   does. To set up again, the operator corrects the file, or removes it, or runs the
   terminal wizard.
7. **Interruption.** Nothing but the claimed client is stored before the save, and the save
   either leaves a complete file in place or none. A gateway stopped or killed during setup
   restarts in setup mode with a new code; the earlier client stays in the store, and the
   operator can revoke it once the station runs. Killed during the PTT test, the radio is
   left as the PTT test leaves it (decisions 0087 and 0089): a PTT line drops with the port;
   PTT keyed by CAT may stay keyed, which the setup says before the test, as the terminal
   wizard does. Closing the browser loses only the choices not yet saved.
8. **The terminal wizard stays a full way to set up a station**, for headless stations, SSH
   sessions, scripts and operators who prefer a terminal; a gateway can be set up and run
   without a browser. It moves onto the shared setup module with the setup endpoints, and
   asks what the browser asks, the built-in tuner included; the same choices write the same
   file, which a test holds.
9. **Three stages, each a pull request.**
   1. Setup mode, the four checks, the code and the claim (points 1 to 3, 7).
   2. The shared setup module, with the built-in tuner step; the terminal wizard moved onto it;
      the setup endpoints on it, the save and the move to normal operation (points 4 to 6, 8).
   3. The setup pages in the web interface, with a browser test against a gateway in setup
      mode on simulated hardware.

   Then a test on the maintainer's station (Xiegu G90 on a Raspberry Pi, through an SSH
   tunnel): setup from the browser to a running gateway, the connection and PTT tests into a
   dummy load, and a tune. The G90 connects through an interface cable, not built-in USB, so
   this test does not show the five-minute goal of station setup. That goal is a separate
   acceptance test, on a radio with built-in USB, still to be run.

## Done when

- A radio found on USB with a profile is set up in the browser by choosing it, its model and
  the callsign, and reviewing the rest, with no other question.
- No setup endpoint but the claim answers without the claimed token, none answers a request
  that fails a check of point 2, and none opens the radio's port without the confirmations of
  point 4. Tests send requests at once to the claim and to the save: one claim succeeds and
  every wrong code is counted; one save succeeds and an existing file is never replaced.
- A saved file whose start-up is refused leaves the gateway stopped with the reason, and the
  next start runs from that file, not in setup mode.
- A setup interrupted at any step leaves either no station file or a complete one, and the
  gateway restarts in setup mode or from that file.
- The terminal wizard and the browser ask the same steps, the built-in tuner included, and
  write the same file for the same choices.
- The browser test covers the whole setup against simulated hardware, and the station test
  above has been run and recorded.

*Stage 1 implemented (`gateway/api/setup_mode.py`): besides 403 `setup_local_only`, a wrong code
answers 403 `setup_code_wrong`, a claimed or discarded one 403 `setup_code_unavailable`, a client
name in use 409 `client_name_taken` without spending the code, and a body that is not JSON 415
`json_required`; the event stream closes with 1013 in setup mode; `--port` sets setup mode's
port and is refused with a station file. Until stage 3 the announcement also names the terminal
wizard.*

*Stage 2 implemented (`gateway/station_setup.py`, `gateway/api/setup_mode.py`): the shared
module holds the choices, their checks, the confirmations, the connection test, the station
file and its creation, and `resolve()` takes the choices the browser sends through the steps the
terminal wizard asks one by one. Endpoints: `GET /api/v1/setup/hamlib`, `/models?q=` (at most
50), `/profiles` and `/radios`; `POST /api/v1/setup/check`, `/connection-test`, `/ptt-test` and
`/save`. A missing confirmation answers 422 `confirmations_required` naming the ones needed, a
radio operation while another runs 409 `radio_busy`, a choice setup cannot take 422 with the
reason, and a setup request after the save 409 `setup_finished`. The connection test, the PTT
test and the save, whose start-up opens the port, all need the statements asked before the port
opens. The PTT test also needs its own statement that a dummy load is connected, and keys only
on the frequency the operator confirmed. The temporary file of a save is named
`.STATION_FILE.RANDOM.setup-tmp` beside the station file; one left by a killed save is removed
when the gateway starts. The built-in tuner step is in both front ends; the terminal takes its
ranges in kHz.*

*Stage 3 implemented (`gateway/ui/`): a page that finds the gateway in setup mode asks for the
setup code instead of a token. Setup then asks only what the gateway cannot find: the radio and
the callsign. The radios found on USB are listed by the model where their USB identity names it,
otherwise by the adapter's product, each with its USB position and device; one found is chosen
already. A USB serial adapter asks which radio is behind it, with a search as the operator
types; with none found, the page says so and offers a retry. "My radio isn't listed" opens the
serial port, or a device path typed in, and the model. The statement that an antenna or a dummy
load is connected is asked only where opening the port can key the radio: PTT on RTS or DTR, or a
port that is not the radio's own USB port, since the gateway cannot see how an interface is
wired; the gateway refuses to open the port or save without it. The one button, Set up, gives
way to a checklist of each step once done: the radio answering on CAT, with the rate found, the
PTT method, the sound card, the station saved, the station running. A sound card paired through
a shared USB hub is reported as one to check unless it is the one the radio's profile names. A
failed test stops before anything is saved, with one line on what to check, and the button
returns. The connection test finds the
CAT rate when none is given: the port is opened once, at the profile's rate or Hamlib's, and only
its rate changes between tries (`SerialPort.set_speed`, `OwnedRadio.at_rate`), so a line that
keys the radio is not raised again for each rate; the answer names the rate found, and the
save writes it. Overrides (port, PTT method, CAT rate, sound card, built-in tuner), the radio's
instructions, the station file exactly as the save writes it, the PTT test and saving without a
passed test are under Advanced, closed by default. The station's locator is not part of setup. `GET /api/v1/setup/options` gives the PTT
methods and CAT rates, so the page offers no others. Once the station runs, the page opens
Status, beside Help: the radio, whether it answers, its CAT port and rate, the PTT method, the
sound card, the tuner, the modem and whether the station may transmit, from `GET
/api/v1/radio`, which gives the port, rate, PTT method and sound card for it. Setting the radio's data mode is left to
M7, when the modem can verify it. The setup-mode announcement names the
browser and, as the other way, the terminal wizard. The page names itself for what it serves:
Pyrsos-IM in the demo, the Pyrsos gateway on a real radio and in setup mode, from the radio kind
`/api/v1/status` now gives (`radio`, "sim" or "rigctld"); the demo's footer and the help's line
about the simulator show in the demo only. The browser tests (`tests/e2e/test_setup_browser.py`)
set up the gateway's own process against an emulated Kenwood TS-480 set to a rate its profile
does not name, through Hamlib's real `rigctld`, from the code to the running station, and, on
stand-ins, the three ways a radio is found: named by its USB identity, behind an adapter, and
not found. Set up on a real station, the Xiegu G90, on 2026-12-16 (docs/radios/xiegu-g90.md).*

*Changed in 0168: the page has the gateway's name in the demo too, since Pyrsos-IM is an area on it.*
