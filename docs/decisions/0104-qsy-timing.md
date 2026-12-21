<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0104 QSY timing

- Task: T6.5
- Status: accepted
- Wire impact: none

## Context

A timing scenario found a defect of decision 0103: a moved session that lost its link could not
recover on its working frequency, because its RESUME uses the discovery envelope and the runtime
held every discovery frame off the discovery frequency.

## Decisions

1. **Recovery frames go with their session.** RESUME and RESUME_ACK use the discovery envelope
   but belong to an existing session: they go out on whatever frequency the session is on, so a
   moved session recovers on its working frequency (0101 point 19). The other discovery frames,
   BEACON, SESSION_REQUEST, SESSION_ACCEPT and SESSION_REJECT, announce a station or open a
   session and stay on the discovery frequency. Decision 0103 point 4 carries a correction
   marker, and the scenarios' check that no discovery frame goes out off the discovery frequency
   now leaves these two out.
