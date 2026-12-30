<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0142 Pyrsos-DATAC is registered

- Task: T7.11
- Status: accepted
- Wire impact: the link profile's ID in SESSION_REQUEST, SESSION_ACCEPT and the lists of link profiles. Its waveforms and
  blocks are as before

## Context

Pyrsos-DATAC is the link profile of Pyrsos for use on the air. It had an ID in the experimental range, `0x8002`, while it was
built (decision 0112). The specification grants an ID in the interoperable range after the modem evaluation (5.8), to a profile with
a published definition and an open implementation (15.3). All of this is there. The profile has not been tested on the air, and
the field tests of M8 may show that something in it has to change.

## Decisions

1. **The profile is registered as `0x0001`, version 1,** the first interoperable link profile. Section 9 of
   `docs/profiles/pyrsos-datac.md` says where each item of the checklist (11.8) is defined, and section 8 lists the tests of what can
   go wrong.
2. **Version 1 is settled with the field tests of M8.** Until then a release may change what goes over the air, and the version stays 1.
   Two stations need the same release, unless its notes say that nothing of this has changed. The notes of every release say which
   of the two it is. After that, such a change takes a new version.
   *Added since in 0167: `docs/registry/on-the-air.toml` names the oldest release that `main` talks with, and a change that ends that
   goes out as a release.*
3. **`0x8002` is given up** and not used for another profile. No release has sent it. A station on a build of `main` from before opens
   no session with a newer one until it is updated.
4. **The vectors have the frames in parts as well,** with what a receiver makes of their bursts: 5 cases in which the frames arrive
   and 6 in which a burst is missing, late or too many.
5. **Registered does not mean tested on the air.** The registry says `rf = false`, and the profile and the README say that it
   is not tested there. The allowances for PTT and the guard time stay provisional until the field tests.
6. **The gate of M7 (15.2) is met:** one registered profile passes K04 and K05 in a Watterson simulation.

## Results

On the audio channel of decision 0111:

- **K04:** the first bursts in the faster mode are lost. The sender goes back by itself, and a later change works. Then the
  channel permits the faster mode no longer. Over a steady path, and over two paths 1 ms apart with a spread of 0.5 Hz, at 15 dB.
- **K05:** two gateways exchange messages through their REST API over fading channels, with lost bursts, a link lost for six minutes
  and both gateways stopped and started again. Each message is stored once.
