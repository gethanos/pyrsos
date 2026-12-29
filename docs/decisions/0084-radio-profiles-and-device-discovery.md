<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0084 Radio profiles and device discovery

- Task: station setup (Guide 4.1, after the first public release)
- Status: accepted
- Wire impact: none

## Decisions

1. **Profiles are gateway data.** One TOML file per radio in `gateway/radio/profiles/`, shipped
   in the package; the file name is the profile ID. Every file is checked in full when the
   profiles are loaded and every problem is reported at once, as for the station file (0052).
   A profile names the Hamlib model, the USB identity of the radio's CAT port, the recommended
   PTT method, the CAT rate, a sound-card hint, the turnaround allowance, the duty-cycle
   fraction, the menu checklist and who verified it on real hardware.
2. **First radios.** Icom IC-7300, IC-7300MK2, IC-705, IC-7610, IC-7100; Yaesu FT-991A, FT-891,
   FT-710, FTDX10, FTDX101D, FTDX101MP, FT-817, FT-818; Kenwood TS-590S, TS-590SG, TS-890S,
   TS-480; Xiegu G90, X6100; Elecraft K3, K3S, KX3, KX2. More are added the same way.
3. **Only what is known goes in a profile.**
   - Hamlib models come from Hamlib's model list; a test holds every profile to it.
   - A USB identity is given only when it is the radio's own: the IC-7300 by the model in its
     USB serial number string, the IC-705 by its own vendor and product, the Yaesu radios on a
     CP2105 dual bridge, which names no model, so all of them are suggested. A generic bridge
     chip (CP2102, CH340, FTDI) names no radio and is never matched.
   - Checklist lines come from the radio's manual. Every checklist also asks for the transmit
     time-out timer, and for the CAT rate where the profile sets one.
   - Values not measured on the radio are defaults: a turnaround of 300 ms, the Pyrsos-SIM guard
     (spec A.4), and a duty-cycle fraction of 0.5, or 0.3 for portable radios. `verified_by`
     stays empty until someone checks the profile on real hardware and names themselves.
4. **PTT method.** A hardware line is recommended where it is on the CAT port: USB SEND on RTS
   for the IC-7300 and IC-705 (Guide 4, release path 3). Yaesu radios key on the RTS line of
   their second (Standard) port, and the station file names one port, so they use CAT PTT
   until a separate PTT port comes with T5.8. Radios reached through an interface (G90, KX3)
   use CAT PTT, because interfaces differ. *Changed in 0157: the G90 uses RTS.*
5. **CAT rate.** Hamlib opens the port at the model's highest rate unless told otherwise, while
   many radios leave the factory at a lower one. A profile therefore states the rate where the
   radio needs one set, its checklist asks the operator to set it, and `radio.serial_speed`
   in the station file overrides it.
6. **The station file names a profile.** A rigctld radio names its profile in `radio.model`;
   the Hamlib model, PTT method, CAT rate and duty-cycle fraction come from the profile unless
   the file sets them. A radio without a profile is written with `radio.hamlib_model` and its
   PTT method. Writing both, or naming no profile, is refused with the profiles listed.
7. **Discovery reads Linux sysfs.** A serial port is found by its `/dev/serial/by-id` link; a
   port without one is listed as unstable. A sound card is found by its position in the USB
   tree (`usb-1-2.2`), because the sound cards built into radios often carry no serial number
   and two radios of one model would look alike. Only USB devices are listed; others are
   written in the station file by hand. Windows and macOS discovery follow.
8. **Pairing suggests, the operator confirms.** Serial ports are grouped by USB device, so a
   radio with two ports is one candidate. A sound card pairs with a radio on the same USB
   device, or else on the same hub, not a root hub, with no other serial device claiming it; a
   card two radios could claim pairs with neither. The radio then identifies itself through
   Hamlib in the connection test.
9. **First setup happens before the gateway runs.** The gateway does not start without a
   valid station file, so the wizard that writes the first one is a command, run on the
   station; the operator API (`/api/v1/radio/profiles`, `/api/v1/radio/devices`) serves a
   running gateway.
10. **For T5.8.** When PTT uses a serial line, opening the CAT port must hold RTS and DTR low:
    interfaces such as the Digirig key the radio on RTS, and a port opened with the line raised
    keys it.
11. **Evidence.** Profile files rejected with every problem named; every shipped profile held to
    its Hamlib model and to a checklist line for its CAT rate and for the time-out timer;
    discovery over sysfs trees laid out as Linux lays them out (IC-7300 with its internal hub,
    IC-705 composite device, Yaesu dual bridge, a radio through an external interface, two
    radios of one model, an external hub, an ambiguous card, a root port, devices that are not
    USB); station files with a profile, without one, and with each refusal; the two endpoints
    refused to viewers and users.

*Changed in 0091: `verified_by` names who ran the radio-side procedure in TESTING.md, with the results in `docs/radios/`.*

*Changed in 0152: discovery works on Windows too.*
