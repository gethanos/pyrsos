<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0068 What the interface says about each station

- Task: R2 (release preparation)
- Status: accepted
- Wire impact: none

## Decisions

1. **Heard and reached are kept apart.** The presence table keeps, per station, when a frame
   from it last arrived and, separately, when a two-way exchange last completed. Hearing a
   station does not mean it hears you; on HF the two differ often. *Refined in 0069: two-way contact is also
   renewed by every answer from the other station in a session.*
2. **The modem's measurement belongs to the station it came from.** The runtime's `receive`
   takes the SNR and mode the adapter reports with a frame, and keeps them for the station
   the frame came from once the frame is attributed (discovery source or session peer). The
   simulated adapter now reports the SNR it delivers with; a modem that measures nothing
   leaves the link unknown.
3. **`GET /api/v1/stations`** lists every station within retention, recent or stale (no
   longer only recent ones), each with `presence`, `heard_age_s`, `heard_utc` (when the
   station knows the time), `two_way_age_s` (null if never), `reachable`, and `link`: null
   without a measurement, otherwise `snr_db`, `mode`, `age_s`, `source` ("modem") and `stale`,
   true over 10 minutes (`LINK_STALE_S`).
4. **The interface** shows, per station: "Heard 4 min ago" or "Not heard lately: last …";
   "Never heard" for a station only called; "Two-way contact …" or "No two-way contact yet";
   "SNR 15.9 dB, mode 0, 1 min ago", marked "(stale)" when old, or "Link quality unknown".
   Unknown, stale and never-heard lines are shown dimmed. Ages move on every 15 s and the list
   is fetched again every minute and on session and link events. Nothing is ever shown as 0 dB
   or as a good link when it is not known.
5. **The help explains the three lines,** and a test holds it to the gateway's behaviour, as
   with the rest of the help (0062).
6. **The demo's band varies by up to 3 dB per burst,** so testers see a measurement that moves.
7. **Evidence.** Unit tests for the presence table; through the API on two demo gateways:
   heard by beacon only (no two-way contact, not reachable, a fresh measurement), two-way
   contact after a session, a silent station going stale with a stale measurement, and no
   measurement giving `link: null`. In a browser: heard, "No two-way contact yet" and an SNR
   before connecting, and "Never heard" for a station only called.
