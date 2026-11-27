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
  if (typeof d === "string") return d;
  return "The gateway refused it (" + result.status + ").";
}

// ------------------------------------------------------------------ sign in

function showLogin(message) {
  $("app").hidden = true;
  $("login").hidden = false;
  $("signout").hidden = true;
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
  const transmit = $("transmit");
  transmit.hidden = false;
  transmit.textContent = s.transmit === "ok" ? "Transmit ready" : "Transmit inhibited: " + s.transmit;
  transmit.className = "pill " + (s.transmit === "ok" ? "ok" : "bad");
  $("connectform").hidden = state.role !== "operator";
  await Promise.all([loadStations(), loadSessions(), loadMessages()]);
}

async function loadStations() {
  state.stations = (await api("GET", "/api/v1/stations")).data || [];
  renderStations();
}

async function loadSessions() {
  state.sessions = (await api("GET", "/api/v1/sessions")).data || [];
  renderSessions();
}

async function loadMessages() {
  if (state.role === "viewer") {
    $("norights").hidden = false;
    $("compose").hidden = true;
    $("newmsg").hidden = true;
    renderPeers();
    return;
  }
  const result = await api("GET", "/api/v1/messages");
  state.outbox = result.data.outbox;
  state.inbox = result.data.inbox;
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
    else if (family === "session") reloadSoon(["sessions"]);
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

function stack(who, what) {
  const div = document.createElement("div");
  div.className = "grow";
  div.append(span(who, "who"), document.createElement("br"), span(what, "what"));
  return div;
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
  const list = $("stations");
  list.replaceChildren();
  for (const s of state.stations) {
    const dot = span("", "dot " + s.presence);
    const what = s.presence === "recent" ? "Heard recently" : "Not heard lately";
    const parts = [dot, stack(s.callsign, what)];
    const open = state.sessions.some((x) => x.peer === s.callsign && x.state !== "closed");
    if (state.role === "operator" && !open) parts.push(button("Connect", () => connect(s.callsign)));
    list.append(item(parts));
  }
  $("nostations").hidden = state.stations.length > 0;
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
  return (labels[s.state] || s.state) + (s.responder ? ", they called" : "");
}

function renderSessions() {
  const list = $("sessions");
  list.replaceChildren();
  const shown = state.sessions.filter((s) => s.state !== "closed");
  for (const s of shown) {
    const parts = [stack(s.peer, sessionLabel(s))];
    if (state.role === "operator") parts.push(button("Close", (b) => closeSession(s.id, b)));
    list.append(item(parts));
  }
  $("nosessions").hidden = shown.length > 0;
  renderPeerState();
  renderStations(); // a station's Connect button follows its sessions
}

function peers() {
  const seen = new Map(); // peer -> newest time
  for (const m of state.outbox) seen.set(m.to, Math.max(seen.get(m.to) || 0, m.created));
  for (const m of state.inbox) seen.set(m.from, Math.max(seen.get(m.from) || 0, m.created));
  return [...seen.entries()].sort((a, b) => b[1] - a[1]).map(([peer]) => peer);
}

function renderPeers() {
  const list = $("peers");
  list.replaceChildren();
  for (const peer of peers()) {
    const unsent = state.outbox.filter((m) => m.to === peer && m.state !== "delivered").length;
    const li = item([stack(peer, unsent ? unsent + " not delivered yet" : "")], "pick");
    if (peer === state.peer) li.classList.add("sel");
    li.tabIndex = 0;
    li.addEventListener("click", () => openPeer(peer));
    li.addEventListener("keydown", (e) => {
      if (e.key === "Enter") openPeer(peer);
    });
    list.append(li);
  }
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

function renderPeerState() {
  if (!state.peer) {
    $("peerstate").textContent = "";
    return;
  }
  const open = state.sessions.find((s) => s.peer === state.peer && s.state === "connected");
  $("peerstate").textContent = open ? "Connected" : "No session: messages wait until one opens";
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
  if (result.status >= 300) alert(detail(result));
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
      $("text").value = "";
      if (!state.peer) {
        $("to").value = "";
        openPeer(to);
      }
      await loadMessages();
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
  $("text").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("compose").requestSubmit();
    }
  });
  if (token()) start();
  else showLogin("");
});
