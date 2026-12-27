<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0059 The web interface and the two-station demo

- Task: T5.7
- Status: accepted
- Wire impact: none

## Decisions

1. **One page, served by the gateway.** `gateway/ui` holds `index.html`, `app.css` and
   `app.js`: plain JavaScript, no framework, no build step, nothing loaded from anywhere else (no
   fonts, no CDN), so it works on a station without internet. The gateway serves the page at
   `/` and only these files under `/ui/`; the page itself holds no data, so it needs no token.
   It has the look of the project page's Pyrsos-IM mock, in dark and light.
2. **What it shows** (Guide 8, T5.7): the stations heard, with their presence; the sessions,
   with Connect and Close for operators; and conversations, each message with its state as the
   outbox records it (Queued, Sending, Waiting to retry, Delivered, Not delivered with the
   reason) and received messages with their time. A viewer sees stations and sessions only.
3. **The token** lives in `sessionStorage` for the tab, and never in a URL, the page, a log line
   or the event state; a 401 or a stream closed with 4401 signs the user out. *Changed in 0145: a
   device may stay signed in, and the gateway's own computer needs no token.*
4. **Nothing written by others is ever HTML:** message texts and callsigns are set with
   `textContent`. The gateway sends a Content-Security-Policy that allows only its own scripts,
   styles and connections, no frames and no inline code, with `nosniff`, `no-referrer` and
   `no-store`, on every response.
5. **One idempotency key per message** until the gateway answers; after a lost connection the
   user sends again and the gateway queues it once (G01). A refused message gets a new key.
6. **Live, not polled.** The interface reloads what an event says has changed, resumes its
   stream with the run and last sequence number, and reloads everything on `resync`
   (decision 0058).
7. **The demo** (`python -m pyrsos.demo`) runs two gateways (DEMO1, DEMO2: the format of no real
   callsign) in one process, each with its own store, runtime, Pyrsos-IM and web interface on its
   own port, linked by the simulator advancing in real time. It lets the start-up discovery
   silence pass in simulated time at once, prints a new operator token per station each run
   (revoking the previous ones), and takes `--loss` to make the band lossy.
8. **Supporting changes.** The simulated-station glue moved from the tests to `pyrsos.demo`, a new
   top layer, since it joins the simulator and the gateway; `gateway/clock.py` holds the real
   clocks, the only place outside the simulator that reads them; the gateway extra gains
   `websockets`, without which uvicorn refuses WebSocket connections: the demo found this, and
   the CI gate for the extra now imports it, the demo and uvicorn.
9. **Evidence.** In CI: the demo's two gateways exchange a Greek message through their APIs over
   a band losing 10% of bursts, queued before the session and delivered after; the page and its
   files are served with the policy, and nothing else is; the script parses and uses no
   `localStorage`, `innerHTML` or `eval` *(Changed in 0143: the language chosen is kept in `localStorage`, nothing else)*. In a real browser (Chromium, `tests/e2e`, run where
   Playwright is installed): two operators sign in, connect, exchange messages both ways and see
   them delivered, with no page errors, the token in no lasting storage and never in the
   address.
