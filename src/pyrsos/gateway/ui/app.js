// SPDX-License-Identifier: AGPL-3.0-or-later
// The gateway's web interface (T5.7; decision 0059). Plain JavaScript, no
// external resources. Rules it keeps:
// - the access token lives in sessionStorage for this tab only, and never in a
//   URL, the page, a log line or the event state;
// - everything a user or another station wrote is shown with textContent, never
//   as HTML;
// - every message keeps one idempotency key until the gateway has answered, so a
//   retry after a lost connection never sends it twice (G01);
// - the event stream is resumed with the run and the last sequence number, and a
//   "resync" reloads everything from the REST API (decision 0058).
"use strict";

const TOKEN_KEY = "pyrsos.token";
const $ = (id) => document.getElementById(id);
const STATES = {
  queued: "Queued",
  sending: "Sending",
  pending_retry: "Waiting to retry",
  delivered: "Delivered",
  failed: "Not delivered",
};

const state = {
  role: null,
  callsign: "",
  stations: [],
  sessions: [],
  outbox: [],
  inbox: [],
  peer: null, // the open conversation
  draftKey: null, // the idempotency key of the message being sent
  // How many loads of each kind have started. Loads overlap, and one that started
  // earlier can answer later: only the latest started is shown.
  loads: { stations: 0, sessions: 0, messages: 0 },
  run: null,
  seq: null,
  socket: null,
  retryMs: 1000,
  reloadTimer: null,
};

function token() {
  return sessionStorage.getItem(TOKEN_KEY);
}

async function api(method, path, body, extraHeaders) {
  const headers = { Authorization: "Bearer " + token(), ...(extraHeaders || {}) };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  if (response.status === 401) {
    signOut("Your access token is not valid any more.");
    throw new Error("unauthorised");
  }
  let data = null;
  if (response.status !== 204) {
    try {
      data = await response.json();
    } catch {
      data = null;
    }
  }
  return { status: response.status, data };
}

function detail(result) {
  const d = result.data && result.data.detail;
  if (d === "store_unavailable") return "The gateway cannot use its store just now. Try again later.";
  if (typeof d === "string") return d;
  return "The gateway refused it (" + result.status + ").";
}

// ------------------------------------------------------------------ sign in

function showLogin(message) {
  $("app").hidden = true;
  $("login").hidden = false;
  $("signout").hidden = true;
  $("helpbutton").hidden = true;
  $("transmit").hidden = true;
  $("stream").hidden = true;
  $("call").textContent = "";
  $("loginerror").textContent = message || "";
  $("token").focus();
}

function signOut(message) {
  sessionStorage.removeItem(TOKEN_KEY);
  if (state.socket) state.socket.close();
  state.socket = null;
  showLogin(message);
}

async function start() {
  const result = await api("GET", "/api/v1/status").catch(() => null);
  if (!result || result.status !== 200) {
    if (result) signOut("The gateway did not accept this token.");
    return;
  }
  $("login").hidden = true;
  $("app").hidden = false;
  $("signout").hidden = false;
  $("helpbutton").hidden = false;
  await reloadAll(result);
  openStream();
}

// -------------------------------------------------------------------- state

async function reloadAll(status) {
  status = status || (await api("GET", "/api/v1/status"));
  const s = status.data;
  state.role = s.you.role;
  state.callsign = s.callsign;
  $("call").textContent = s.callsign;
  document.title = "Pyrsos-IM · " + s.callsign; // two stations, two tabs: tell them apart
  const transmit = $("transmit");
  transmit.hidden = false;
  transmit.textContent = s.transmit === "ok" ? "Transmit ready" : "Transmit inhibited: " + s.transmit;
  transmit.className = "pill " + (s.transmit === "ok" ? "ok" : "bad");
  $("connectform").hidden = state.role !== "operator";
  await Promise.all([loadStations(), loadSessions(), loadMessages()]);
}

async function loadStations() {
  const load = ++state.loads.stations;
  const stations = (await api("GET", "/api/v1/stations")).data || [];
  if (load !== state.loads.stations) return; // a later load answers instead
  state.stations = stations;
  state.stationsAt = Date.now(); // ages in the answer are as of this moment
  renderStations();
}

// "4 min ago" from an age in seconds at fetch time, kept current between fetches.
function ago(ageS) {
  const s = ageS + Math.floor((Date.now() - state.stationsAt) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + " min ago";
  if (s < 86400) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / 86400) + " d ago";
}

// What we know about a station, and only that (decision 0068): heard is not
// reachable, and an old or missing measurement is never shown as a good link.
function stationLines(station) {
  if (!station) return ["Never heard"];
  const lines = [];
  lines.push((station.presence === "recent" ? "Heard " : "Not heard lately: last ") + ago(station.heard_age_s));
  lines.push(station.two_way_age_s === null ? "No two-way contact yet" : "Two-way contact " + ago(station.two_way_age_s));
  const link = station.link;
  if (!link || link.snr_db === null) {
    lines.push("Link quality unknown");
  } else {
    let text = "SNR " + link.snr_db.toFixed(1) + " dB";
    if (link.mode !== null) text += ", mode " + link.mode;
    text += ", " + ago(link.age_s);
    lines.push(link.stale ? text + " (stale)" : text);
  }
  return lines;
}

async function loadSessions() {
  const load = ++state.loads.sessions;
  const sessions = (await api("GET", "/api/v1/sessions")).data || [];
  if (load !== state.loads.sessions) return; // a later load answers instead
  state.sessions = sessions;
  renderSessions();
}

async function loadMessages() {
  if (state.role === "viewer") {
    $("norights").hidden = false;
    $("compose").hidden = true;
    $("newmsg").hidden = true;
    $("nopeers").hidden = true;
    renderPeers();
    return;
  }
  // The API returns a page of each list at a time (decision 0081); the interface
  // walks them all and sorts what it shows itself. A walk takes several requests,
  // so walks overlap: only the latest started is shown.
  const load = ++state.loads.messages;
  const inbox = [], outbox = [];
  let next = { inbox: null, outbox: null }, first = true;
  while (first || next.inbox !== null || next.outbox !== null) {
    const query = [];
    if (next.inbox !== null) query.push("inbox_before=" + next.inbox);
    if (next.outbox !== null) query.push("outbox_before=" + next.outbox);
    const result = await api("GET", "/api/v1/messages" + (query.length ? "?" + query.join("&") : ""));
    // A list whose pages ended was not asked for again: its answer is its first
    // page again, so it is ignored and stays ended.
    const more = { inbox: first || next.inbox !== null, outbox: first || next.outbox !== null };
    if (more.inbox) inbox.push(...result.data.inbox);
    if (more.outbox) outbox.push(...result.data.outbox);
    next = {
      inbox: more.inbox ? result.data.next.inbox : null,
      outbox: more.outbox ? result.data.next.outbox : null,
    };
    first = false;
  }
  if (load !== state.loads.messages) return; // a later walk answers instead
  state.outbox = outbox.sort((x, y) => x.id - y.id);
  state.inbox = inbox.sort((x, y) => x.created - y.created || x.id - y.id);
  renderPeers();
  renderThread();
}

function reloadSoon(what) {
  // Events say what changed; the REST API says what is true. Several events in a
  // row cause one reload.
  state.pending = new Set([...(state.pending || []), ...what]);
  clearTimeout(state.reloadTimer);
  state.reloadTimer = setTimeout(async () => {
    const pending = state.pending;
    state.pending = new Set();
    if (pending.has("stations")) await loadStations();
    if (pending.has("sessions")) await loadSessions();
    if (pending.has("messages")) await loadMessages();
  }, 150);
}

// ------------------------------------------------------------------- events

function openStream() {
  const scheme = location.protocol === "https:" ? "wss://" : "ws://";
  const socket = new WebSocket(scheme + location.host + "/api/v1/events");
  state.socket = socket;
  setStream("Connecting", "");
  socket.onopen = () => {
    const first = { token: token() };
    if (state.run !== null && state.seq !== null) {
      first.run = state.run;
      first.since = state.seq;
    }
    socket.send(JSON.stringify(first));
  };
  socket.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.type === "hello") {
      const resumed = state.run === event.run;
      state.run = event.run;
      if (!resumed || state.seq === null) state.seq = event.seq;
      state.retryMs = 1000;
      setStream("Live", "ok");
      return;
    }
    if (event.type === "resync") {
      state.seq = event.seq;
      reloadAll();
      return;
    }
    state.seq = event.seq;
    const family = event.type.split(".")[0];
    if (family === "station") reloadSoon(["stations"]);
    else if (family === "session") reloadSoon(["sessions", "stations"]); // two-way contact
    else if (family === "link") reloadSoon(["stations"]); // a new measurement
    else if (family === "message" || family === "record") reloadSoon(["messages"]);
    else if (family === "radio") reloadAll();
  };
  socket.onclose = (closed) => {
    if (state.socket !== socket) return; // signed out
    if (closed.code === 4401) {
      signOut("Your access token is not valid any more.");
      return;
    }
    setStream("Reconnecting", "bad");
    setTimeout(() => {
      if (state.socket === socket) openStream();
    }, state.retryMs);
    state.retryMs = Math.min(15000, state.retryMs * 2);
  };
}

function setStream(text, kind) {
  const el = $("stream");
  el.hidden = false;
  el.textContent = text;
  el.className = "pill " + kind;
}

// ---------------------------------------------------------------- rendering

function item(parts, className) {
  const li = document.createElement("li");
  if (className) li.className = className;
  for (const part of parts) li.append(part);
  return li;
}

function span(text, className) {
  const s = document.createElement("span");
  s.className = className;
  s.textContent = text;
  return s;
}

function button(text, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn ghost small";
  b.textContent = text;
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    onClick(b);
  });
  return b;
}

function renderStations() {
  // One row per station: heard, in a session, or both (decisions 0060, 0068).
  const list = $("stations");
  list.replaceChildren();
  const calls = new Set(state.stations.map((s) => s.callsign));
  for (const s of state.sessions) if (s.state !== "closed") calls.add(s.peer);
  const known = new Map(state.stations.map((s) => [s.callsign, s]));
  for (const call of [...calls].sort()) {
    const station = known.get(call);
    const presence = station ? station.presence : "none";
    const session = sessionWith(call);
    const text = document.createElement("div");
    text.className = "grow";
    text.append(span(call, "who"));
    if (session) text.append(span(sessionLabel(session), "what" + (session.state === "connected" ? " ok" : "")));
    for (const line of stationLines(station)) {
      const kind = line.endsWith("(stale)") || line.startsWith("Never") || line.endsWith("unknown") ? " dim" : "";
      text.append(span(line, "what small" + kind));
    }
    const parts = [span("", "dot " + presence), text];
    if (state.role !== "viewer") {
      text.classList.add("open");
      text.title = "Open the conversation with " + call;
      text.addEventListener("click", () => openPeer(call));
    }
    if (state.role === "operator") {
      if (session) parts.push(button("Close", (b) => closeSession(session.id, b)));
      else parts.push(button("Connect", () => connect(call)));
    }
    list.append(item(parts));
  }
  $("nostations").hidden = calls.size > 0;
  $("stationcount").textContent = calls.size ? String(calls.size) : "";
}

function sessionLabel(s) {
  const labels = {
    request_sent: "Calling",
    request_received: "Being called",
    accepted: "Answering",
    connected: "Connected",
    recovering: "Recovering",
    closing: "Closing",
    closed: "Closed",
  };
  return labels[s.state] || s.state;
}

function renderSessions() {
  renderStations(); // sessions are shown with their stations
  renderThread(); // the conversation's state and its messages' labels follow them
}

function peers() {
  const seen = new Map(); // peer -> newest time
  for (const m of state.outbox) seen.set(m.to, Math.max(seen.get(m.to) || 0, m.created));
  for (const m of state.inbox) seen.set(m.from, Math.max(seen.get(m.from) || 0, m.created));
  // The open conversation is listed even before its first message, at the top.
  if (state.peer && !seen.has(state.peer)) seen.set(state.peer, Number.MAX_SAFE_INTEGER);
  return [...seen.entries()].sort((a, b) => b[1] - a[1]).map(([peer]) => peer);
}

function lastMessage(peer) {
  const all = [
    ...state.inbox.filter((m) => m.from === peer).map((m) => ({ ...m, dir: "in" })),
    ...state.outbox.filter((m) => m.to === peer).map((m) => ({ ...m, dir: "out" })),
  ].sort((a, b) => a.created - b.created);
  return all[all.length - 1];
}

function renderPeers() {
  const list = $("peers");
  list.replaceChildren();
  const all = peers();
  for (const peer of all) {
    const waiting = state.outbox.filter(
      (m) => m.to === peer && (m.state === "queued" || m.state === "sending" || m.state === "pending_retry"),
    ).length;
    const last = lastMessage(peer);
    let preview = last ? (last.dir === "out" ? "You: " : "") + last.text : "";
    let kind = "what";
    if (waiting) {
      preview = waiting + (waiting === 1 ? " message" : " messages") + " waiting";
      kind = "what wait";
    }
    const text = document.createElement("div");
    text.className = "grow";
    text.append(span(peer, "who"), span(preview, kind));
    const li = item([text], "pick");
    if (peer === state.peer) li.classList.add("sel");
    li.tabIndex = 0;
    li.addEventListener("click", () => openPeer(peer));
    li.addEventListener("keydown", (e) => {
      if (e.key === "Enter") openPeer(peer);
    });
    list.append(li);
  }
  $("nopeers").hidden = all.length > 0 || state.role === "viewer";
}

function openPeer(peer) {
  state.peer = peer;
  state.draftKey = null;
  $("to").hidden = true;
  $("senderror").textContent = "";
  renderPeers();
  renderThread();
  $("text").focus();
}

function sessionWith(peer) {
  const live = state.sessions.filter((s) => s.peer === peer && s.state !== "closed");
  return live.find((s) => s.state === "connected") || live[0] || null;
}

function renderPeerState() {
  const connectButton = $("peerconnect");
  connectButton.hidden = true;
  if (!state.peer) {
    $("peerstate").textContent = "";
    return;
  }
  const session = sessionWith(state.peer);
  if (session && session.state === "connected") {
    $("peerstate").textContent = "Connected";
  } else if (session) {
    $("peerstate").textContent = sessionLabel(session) + "…";
  } else {
    // A message waits for a session; only an operator opens one (decision 0060).
    $("peerstate").textContent = "No session: messages wait until one opens";
    if (state.role === "operator") {
      connectButton.textContent = "Connect to " + state.peer;
      connectButton.hidden = false;
    }
  }
}

function when(seconds) {
  if (!seconds) return "";
  return new Date(seconds * 1000).toISOString().slice(11, 16) + " UTC";
}

function renderThread() {
  const list = $("msgs");
  list.replaceChildren();
  const composing = state.peer !== null || !$("to").hidden;
  $("compose").hidden = state.role === "viewer" || !composing;
  $("start").hidden = state.peer !== null || !$("to").hidden || state.role === "viewer";
  $("peer").classList.toggle("plain", !state.peer);
  if (!state.peer) {
    $("peer").textContent = $("to").hidden ? "Choose a conversation" : "New message";
    $("nomsgs").hidden = true;
    renderPeerState();
    return;
  }
  $("peer").textContent = state.peer;
  renderPeerState();
  const msgs = [
    ...state.inbox.filter((m) => m.from === state.peer).map((m) => ({ ...m, dir: "in" })),
    ...state.outbox.filter((m) => m.to === state.peer).map((m) => ({ ...m, dir: "out" })),
  ].sort((a, b) => a.created - b.created);
  for (const m of msgs) {
    const li = document.createElement("li");
    li.className = "msg " + m.dir;
    const text = document.createElement("span");
    text.textContent = m.text;
    let status;
    if (m.dir === "in") {
      status = span("Received " + when(m.arrived || m.created), "st");
    } else {
      let label = STATES[m.state] || m.state;
      if (m.state === "failed" && m.reason) label += " (" + m.reason + ")";
      const waiting = m.state === "queued" || m.state === "pending_retry";
      const session = sessionWith(state.peer);
      if (waiting && !(session && session.state === "connected")) label += ", waiting for a session";
      status = span(label + (m.created ? " · " + when(m.created) : ""), "st " + m.state);
    }
    li.append(text, status);
    list.append(li);
  }
  $("nomsgs").hidden = msgs.length > 0;
  list.scrollTop = list.scrollHeight;
}

// ------------------------------------------------------------------ actions

async function connect(peer) {
  const result = await api("POST", "/api/v1/sessions", { peer });
  if (result.status >= 300) {
    alert(detail(result));
    return;
  }
  // Connecting to a station is the start of talking to it (decision 0062).
  if (state.role !== "viewer") openPeer(peer);
  await loadSessions();
}

async function closeSession(id, b) {
  b.disabled = true;
  await api("DELETE", "/api/v1/sessions/" + id);
  await loadSessions();
}

async function send(event) {
  event.preventDefault();
  const to = state.peer || $("to").value.trim().toUpperCase();
  const text = $("text").value;
  if (!to || !text.trim()) return;
  // One key per message until the gateway has answered: a retry after a lost
  // connection sends the same key, and the gateway queues it once (G01).
  if (!state.draftKey) state.draftKey = crypto.randomUUID();
  const submit = event.submitter || $("compose").querySelector("button");
  submit.disabled = true;
  $("senderror").textContent = "";
  try {
    const result = await api("POST", "/api/v1/messages", { to, text }, { "Idempotency-Key": state.draftKey });
    if (result.status === 200 || result.status === 202) {
      state.draftKey = null;
      // Only the message just sent is cleared: what was typed while it was on its
      // way is the next message, and stays.
      if ($("text").value === text) $("text").value = "";
      if (!state.peer) {
        $("to").value = "";
        openPeer(to);
      }
      await loadMessages();
    } else if (result.data && result.data.detail === "store_unavailable") {
      // The message may be stored already: sent again with the same key, it is
      // queued once (G01; decision 0093).
      $("senderror").textContent = "The gateway cannot use its store just now. Send again later: it will not be sent twice.";
    } else {
      $("senderror").textContent = detail(result);
      if (result.status !== 429) state.draftKey = null; // refused: a new attempt is a new message
    }
  } catch (e) {
    if (e.message !== "unauthorised") {
      $("senderror").textContent = "Not sure it reached the gateway. Send again: it will not be sent twice.";
    }
  } finally {
    submit.disabled = false;
  }
}

async function connectFromForm(event) {
  event.preventDefault();
  const peer = $("connectpeer").value.trim().toUpperCase();
  if (!peer) return;
  $("connectpeer").value = "";
  await connect(peer);
}

function newMessage() {
  state.peer = null;
  state.draftKey = null;
  $("to").hidden = false;
  renderPeers();
  renderThread();
  $("to").focus();
}

// --------------------------------------------------------------------- wire

document.addEventListener("DOMContentLoaded", () => {
  $("loginform").addEventListener("submit", (event) => {
    event.preventDefault();
    sessionStorage.setItem(TOKEN_KEY, $("token").value.trim());
    $("token").value = "";
    start();
  });
  $("signout").addEventListener("click", () => signOut(""));
  $("compose").addEventListener("submit", send);
  $("connectform").addEventListener("submit", connectFromForm);
  $("newmsg").addEventListener("click", newMessage);
  $("helpbutton").addEventListener("click", () => $("help").showModal());
  $("helpclose").addEventListener("click", () => $("help").close());
  $("peerconnect").addEventListener("click", () => {
    if (state.peer) connect(state.peer);
  });
  $("text").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("compose").requestSubmit();
    }
  });
  setInterval(() => {
    if (!$("app").hidden) renderStations(); // ages move on
  }, 15000);
  setInterval(() => {
    if (!$("app").hidden) loadStations(); // new measurements and stations
  }, 60000);
  if (token()) start();
  else showLogin("");
});
