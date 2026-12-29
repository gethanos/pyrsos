<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0029 Station runtime

- Task: T3.6
- Status: accepted
- Wire impact: none

## Decisions

1. **Synchronous core.** `StationRuntime` is the router and action executor of
   one station. It has no event loop of its own: received frames, timer expiries
   and burst completions enter through method calls, events are queued, and the
   queue is handled one event at a time in arrival order, so no machine is
   entered while another step is running. The gateway (T5) drives the same core
   from asyncio; the simulator drives it in virtual time.
2. **Ports.** Time is the station's `Clock`; timers go to a `Scheduler` (the
   simulation's queue in tests); the radio is a `RadioPort` that keys the
   transmitter only through the transmit controller, hands one burst to the
   adapter, and reports its end with `transmitted`. A refusal from the
   controller holds the frame and retries at the controller's time, or after
   1 s.
3. **Receive path (spec 5.4).** Envelope; for discovery frames the destination
   and per-source anti-replay, then the body and routing by type; for session
   frames the Session ID (unknown: discarded silently, A05), DIR, per-session
   anti-replay, then the body. A duplicate becomes `DuplicateReceived`; a body
   whose validation asks for ERROR becomes an `Offence`. Any valid frame updates
   presence.
4. **Routing.** SESSION_REQUEST goes to the responder holding that request, or to
   this station's initiator calling the same peer (glare), or to a new
   responder; SESSION_ACCEPT and SESSION_REJECT to the initiator with that
   Request ID; RESUME to the responder holding the session, or to
   `UnknownResume`; RESUME_ACK to the initiator; beacons to presence.
5. **Sequence numbers** are stamped as a frame is queued, from the discovery
   space, starting at a random value, or the session's own space, starting at 0
   in each direction (spec 4.4). *Corrected in 0036; this point first said
   every space started at a random value, which spec 4.4 does not allow for
   sessions.*
6. **Start-up silence.** *Changed in 0161: not for a
   gateway that goes on with its last numbers.* Discovery frames wait in the queue until the silence
   ends; session frames pass.
7. **One transmit queue.** The station sends one burst at a time, one frame per
   burst until the scheduler of T4.8 packs bursts. Every burst goes through the
   transmit controller. The machines learn of a sent frame with `FrameSent`, and
   identification with `CallsignSent`.
8. **Timer ownership.** A timer belongs to one machine of one session (or the
   station's beacon scheduler) and its name; only that owner restarts or cancels
   it, and a dropped session's timers die with it.
9. **Session lifecycle.** On `connected`, the runtime creates the session's
   channels (from the setup channels), ERROR and identification machines and
   marks the peer reachable. On CLOSED it ends them in order, which queues the
   last CHANNEL_CLOSE frames and the final CALLSIGN_ID, through the transmit
   controller like every other frame, also after link loss. The closed session
   stays for 120 s to answer duplicates, then is dropped.
10. **Acceptance.** Auto-accept is off by default (Guide 4): a request waits for
    `decide`. A glare request is accepted automatically (spec 6.7). Requested
    channels for an application the station does not serve get status 1.
11. **Not yet wired.** Channel access (listen before transmitting, decision
    0024) needs a busy report from the adapter, which the adapter contract and
    Pyrsos-SIM do not have yet; until then, two stations ending a session at the
    same moment can collide on their final frames in simulation.
