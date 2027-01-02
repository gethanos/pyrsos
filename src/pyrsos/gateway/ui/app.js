// SPDX-License-Identifier: AGPL-3.0-or-later
// The gateway's web interface (T5.7; decision 0059). Plain JavaScript, no
// external resources. It is the page of the Pyrsos gateway, on a real radio, in setup and
// in the demo, where two stations talk through the simulator; Pyrsos-IM and the apps are
// areas on it. Rules it keeps:
// - the access token is kept for this tab, or for this device if its user wants to stay
//   signed in, and never in a URL, a log line or the event state; on the gateway's own
//   computer the page asks the gateway for one by itself (decision 0145). A token made
//   for another device is on the page once, to be copied;
// - everything a user or another station wrote is shown with textContent, never
//   as HTML;
// - every message keeps one idempotency key until the gateway has answered, so a
//   retry after a lost connection never sends it twice (G01);
// - the event stream is resumed with the run and the last sequence number, and a
//   "resync" reloads everything from the REST API (decision 0058).
// A gateway in setup mode (decision 0094) answers every other endpoint with
// "setup_mode": the page then shows setup instead of signing in. Setup asks
// what the terminal wizard asks, from the gateway's own setup endpoints, which
// check every choice; the page only collects them and shows the answers.
"use strict";

const TOKEN_KEY = "pyrsos.token";
const $ = (id) => document.getElementById(id);
const STATES = {
  queued: t("Queued"),
  sending: t("Sending"),
  pending_retry: t("Waiting to retry"),
  delivered: t("Delivered"),
  failed: t("Not delivered"),
};

const state = {
  role: null,
  callsign: "",
  modem: true, // false: a station that controls the radio only (decision 0089)
  stations: [],
  sessions: [],
  answering: null, // how calls are answered, and the missed ones (decision 0139)
  title: "", // of the page while nobody calls
  ended: new Map(), // peer -> why this station's last call to it did not become a session
  called: null, // the station this page called last
  ringing: null, // the timer of the sound
  sound: null,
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
  levelsTimer: null,
  levelMoving: false, // a slider is being moved
  calling: [], // the calling frequencies of Pyrsos-IM, one for each band
  choosing: false, // Custom is chosen, and its frequency not yet
  typed: false, // the frequency there is the operator's, and no longer what the dial reads
  settingRadio: false, // until the gateway answers, the band's area keeps what it says
  asked: null, // the frequency that waits for the word that a session ends
  place: null, // the frequency Pyrsos works on, for a tune
  tuneW: null, // the power of the radio's tune, where it is known
  tuning: false, // asked, or under way
  tuneAnyway: false, // the button offers it although the channel is busy
  tuneText: "", // what became of the last tune, for a while
  tuneTimer: null,
  blocked: false, // nothing may be transmitted
  noModem: false, // its sound card is not open
  still: false, // paused
  sentAnyway: null, // the session and the try that the operator has sent anyway
  channelBusy: false, // as last asked, while a call waits
  transmitting: false, // the same
  reconnecting: false, // no event stream: what the page showed may be old
  channelTimer: null,
  beaconTimer: null, // until the page asks about the beacons again
  away: false, // a session is on another frequency than the station's own
  moves: new Map(), // session -> what became of its last change of frequency
  pausedByOperator: false,
  advanced: "station", // what Status, Settings shows: this, "level" or "device"
  pausing: false, // asked, and the transmission under way is not over yet
  mode: "station", // or "setup", while the gateway has no station file
};

// The name the page goes by. The footer and the help's last line say where nothing is
// transmitted.
function named(name, callsign, demo) {
  const shown = { "Pyrsos gateway": t("Pyrsos gateway"), "Pyrsos gateway setup": t("Pyrsos gateway setup") }[name];
  $("brandname").textContent = shown;
  state.title = callsign ? shown + " · " + callsign : shown; // two stations, two tabs: tell them apart
  renderTitle();
  $("foot").textContent = demo ? t("Simulation: nothing is transmitted.") : t("Experimental: on the air for testing only.");
  $("helpdemo").hidden = !demo;
}

function token() {
  return sessionStorage.getItem(TOKEN_KEY) || onDevice((kept) => kept.getItem(TOKEN_KEY));
}

// The browser may refuse a page its lasting store: the token is then the tab's only.
function onDevice(use) {
  try {
    return use(localStorage);
  } catch {
    return null;
  }
}

function forgetToken() {
  sessionStorage.removeItem(TOKEN_KEY);
  onDevice((kept) => kept.removeItem(TOKEN_KEY));
}

// A browser gives crypto.randomUUID only to https and to its own computer.
function newKey() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

// Whether this page is on the gateway's own computer: the gateway then gives it a token,
// which is good until the gateway stops.
async function signInHere() {
  const response = await fetch("/api/v1/local", { method: "POST", cache: "no-store" }).catch(() => null);
  if (!response || response.status !== 200) return false;
  forgetToken();
  sessionStorage.setItem(TOKEN_KEY, (await response.json()).token);
  return true;
}

async function api(method, path, body, extraHeaders) {
  const response = await request(method, path, body, extraHeaders);
  // Another run of the gateway: a page on its own computer gets a new token.
  return response.status === 401 && await signInHere()
    ? replyOf(await request(method, path, body, extraHeaders)) : replyOf(response);
}

function request(method, path, body, extraHeaders) {
  const headers = { Authorization: "Bearer " + token(), ...(extraHeaders || {}) };
  const file = body instanceof Blob; // an app, as it is
  if (body !== undefined) headers["Content-Type"] = file ? "text/html" : "application/json";
  return fetch(path, {
    method,
    headers,
    body: body === undefined || file ? body : JSON.stringify(body),
    cache: "no-store",
  });
}

async function replyOf(response) {
  if (response.status === 401) {
    signOut(t("Your access token is not valid any more."));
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
  if (d === "store_unavailable") return t("The gateway cannot use its store just now. Try again later.");
  if (typeof d === "string") return said(d);
  return t("The gateway refused it ({status}).", { status: result.status });
}

// ------------------------------------------------------------------ sign in

function showLogin(message) {
  hideApps();
  $("app").hidden = true;
  $("login").hidden = false;
  $("signout").hidden = true;
  $("helpbutton").hidden = true;
  $("statusbutton").hidden = true;
  $("stopbutton").hidden = true;
  $("pausebutton").hidden = true;
  $("transmit").hidden = true;
  $("stream").hidden = true;
  $("newerpill").hidden = true;
  $("call").textContent = "";
  $("loginerror").textContent = message || "";
  $("token").focus();
}

function signOut(message) {
  forgetToken();
  if (state.socket) state.socket.close();
  state.socket = null;
  state.sessions = [];
  renderCalls(); // nobody is told of a call on a page that is signed out
  if (state.mode === "setup") showNotHere();
  else showLogin(message);
}

async function start() {
  const result = await api("GET", "/api/v1/status").catch(() => null);
  if (!result || result.status !== 200) {
    if (result) signOut(t("The gateway did not accept this token."));
    return;
  }
  state.reconnecting = false;
  $("login").hidden = true;
  showArea("im");
  $("signout").hidden = result.data.you.here; // it would be signed in again at once
  $("helpbutton").hidden = false;
  $("statusbutton").hidden = false;
  await reloadAll(result);
  openStream();
  loadNewer(); // it may take some seconds, and nothing waits for it
}

// ------------------------------------------------------------------- status

// ------------------------------------------------ the levels (decision 0132)
//
// The gateway's own: it finds the receive level where the station works, and the
// transmit level starts low (decision 0134).
// The check asks one thing, the power the radio showed; the gateway decides.
const LEVELS_REFUSED = {
  no_sound_card: t("The sound card is not open: see the modem under Status."),
  paused: t("Paused: choose a band first."),
  channel_unknown: t("The modem has not heard the channel yet. Try again in a moment."),
  duty_cycle: t("The radio has transmitted for long enough. Wait a minute, then send it again."),
  busy: t("The radio is busy. Try again."),
  load_connected: t("Connect an antenna or a dummy load and say so first."),
};
const ADVICE = { good: t("good"), too_loud: t("too loud"), too_quiet: t("too quiet") };
const RECEIVE = {
  finding: t("The gateway is setting it"),
  waiting: t("Set by the gateway once the radio is on the band you choose"),
  good: t("Set"),
  operator: t("Set by the operator"),
  too_loud: t("Too loud: lower the level of the radio's data output"),
  too_quiet: t("Too quiet: check the audio cable and raise the level of the radio's data output"),
};
const CHECK_ENDS = {
  too_loud: t("Even the lowest level is too loud for the radio. Lower the level of its data input, in the radio's menu, and check again."),
  no_power: t("The radio shows no power. Check the audio cable, the radio's data mode and the level of its data input, then check again."),
};

function checkDone(found) {
  const values = { level: found.level, power: found.power_w };
  return (found.power_w === null ? t("Done: {level} %.", values) : t("Done: {level} %, about {power} W.", values))
    + (found.loudest ? " " + t("That is the sound card's loudest. If the radio gives less power than it is set to, raise the level of its data input, in the radio's menu, and check again.") : "")
    + " " + t("If you change the power on the radio, run this check again.");
}

function levelsRefused(result) {
  return !result ? t("The gateway did not answer.") : LEVELS_REFUSED[result.data.detail] || detail(result);
}

async function readLevels() {
  const result = await api("GET", "/api/v1/levels").catch(() => null);
  return result && result.status === 200 ? result.data : null;
}

// A card without a volume of its own leaves only the radio's to change.
function receiveText(v) {
  if (!v.open) return t("No sound card open");
  if (v.receive_state !== "radio") return RECEIVE[v.receive_state];
  return v.heard && v.heard.advice !== "good" ? RECEIVE[v.heard.advice] : t("Good, as the radio gives it");
}

function renderLevels(v) {
  $("heardtext").textContent = !v.heard ? t("Nothing heard yet") : v.heard.rms_dbfs + " dB, " + ADVICE[v.heard.advice];
  $("heard").value = v.heard ? v.heard.rms_dbfs : -90;
  $("receiverow").hidden = $("autorow").hidden = v.receive === null;
  $("receiveauto").checked = v.receive_state !== "operator";
  for (const [id, text, value] of [["receive", "receivetext", v.receive], ["transmitlevel", "transmittext", v.transmit]]) {
    if (state.levelMoving) continue; // under the operator's hand
    $(id).value = value === null ? 0 : value;
    $(text).textContent = $(id).value + " %";
  }
}

function watchLevels() {
  clearTimeout(state.levelsTimer);
  state.levelsTimer = setTimeout(async () => {
    if (!$("status").open || !$("statusadvanced").open || $("leveladvanced").hidden) return;
    const levels = await readLevels();
    if (levels) renderLevels(levels);
    watchLevels();
  }, 1000);
}

function levelMoved(id, text) {
  state.levelMoving = true;
  $(text).textContent = $(id).value + " %";
}

async function setLevel(name, value) {
  const result = await api("POST", "/api/v1/levels", { [name]: value }).catch(() => null);
  state.levelMoving = false;
  $("levelresult").textContent = result && result.status === 200 ? "" : levelsRefused(result);
  if (result && result.status === 200) renderLevels(result.data);
}

function openCheck() {
  $("status").close();
  $("checkload").checked = false;
  $("checktext").textContent = "";
  $("checkstart").textContent = t("Start");
  $("checkstart").dataset.answer = "";
  askPower(false);
  $("check").showModal();
}

// Stop is there only while the radio transmits, and Close in its place otherwise.
function checkSends(sending) {
  $("checkstop").hidden = !sending;
  $("checkend").hidden = sending;
}

// While no question is open the check can be started, or a burst sent again.
function askPower(open) {
  checkSends(false);
  $("powerrow").hidden = !open;
  $("checkstart").hidden = open;
  $("checkstart").disabled = !$("checkload").checked;
  if (!open) return;
  $("power").value = "";
  $("power").focus();
}

function answerPower() {
  const watts = $("power").valueAsNumber;
  if (watts >= 0) checkStep(watts);
  else $("power").focus();
}

async function checkStep(answer) {
  askPower(false);
  $("checkstart").hidden = true;
  checkSends(true);
  $("checktext").textContent = t("Sending: watch for the highest power.");
  const body = { load_connected: $("checkload").checked, ...(answer === undefined ? {} : { answer }) };
  const result = await api("POST", "/api/v1/levels/check", body).catch(() => null);
  const ok = result && result.status === 200;
  if (ok && result.data.state === "asking" && result.data.sent) {
    $("checktext").textContent = t("What was the highest power?");
    askPower(true);
    return;
  }
  const again = !ok || result.data.state === "asking"; // the burst did not go out whole
  $("checktext").textContent = !ok ? levelsRefused(result)
    : again ? t("The burst broke off before its end.")
    : result.data.state === "done" ? checkDone(result.data) : CHECK_ENDS[result.data.state];
  $("checkstart").textContent = again ? t("Send it again") : t("Check again");
  $("checkstart").dataset.answer = again && !(result && result.data && result.data.detail === "no_check") ? "again" : "";
  askPower(false);
}

// The gateway as it runs: the radio and how it is reached, the sound card, the
// modem and whether it may transmit, from the gateway each time it is opened.
async function showStatus() {
  const [radio, status] = await Promise.all([api("GET", "/api/v1/radio"), api("GET", "/api/v1/status")]);
  if (radio.status !== 200 || status.status !== 200) return;
  const r = radio.data, s = status.data;
  const levels = r.kind !== "sim" && s.modem && s.you.role !== "viewer" ? await readLevels() : null;
  const rows = [];
  if (r.kind === "sim") {
    rows.push([t("Radio"), t("Simulated: nothing is transmitted")]);
  } else {
    const verified = r.verified ? t("verified by {who}", { who: r.verified_by.join(", ") }) : t("unverified profile");
    rows.push([t("Radio"), r.name ? r.name + " (" + verified + ")" : t("Hamlib model {number}", { number: r.hamlib_model })]);
    rows.push(["CAT", r.answers === null ? t("Not checked yet") : r.answers ? t("The radio answers") : t("The radio does not answer")]);
    rows.push([t("CAT port"), (r.port || t("none")) + (r.serial_speed ? ", " + r.serial_speed + " bps" : "")]);
    rows.push(["PTT", r.ptt.toUpperCase()]);
    rows.push([t("Sound card"), r.audio || t("None yet")]);
    rows.push([t("Tuner"), r.tuner === "builtin" ? t("The radio's own: Tune, beside the band") : t("None that Pyrsos can start")]);
  }
  rows.push([t("Modem"), !s.modem ? t("None yet: no messages over the radio")
    : r.audio_moved ? t("Waits: its sound card is in another USB port")
    : s.modem_unavailable ? t("Unavailable: {why}", { why: said(s.modem_unavailable) }) : t("Ready")]);
  if (s.modem && r.kind !== "sim") rows.push([t("Frequency"), frequencyText(r)]);
  if (levels) {
    rows.push([t("Receive level"), receiveText(levels)]);
    rows.push([t("Transmit level"), levels.transmit_checked ? t("Set for this station") : t("Low, not checked yet")]);
  }
  if (r.paused_by_operator) rows.push([t("Paused"), t("By the operator: nothing is sent by itself until Continue is pressed")]);
  rows.push([t("Transmit"), r.transmit === "emergency_stop" ? t("Stopped: nothing is sent until an operator presses Recover")
    : r.transmit !== "ok" ? t("Blocked: {why}", { why: BLOCKED[r.transmit] || r.transmit })
    : s.modem_unavailable ? t("Not ready: the modem is unavailable") : s.paused ? t("Paused") : t("Ready")]);
  rows.push([t("Gateway"), s.version + (s.commit ? " (" + s.commit + ")" : "")]);
  $("untestedactions").hidden = !s.unconfirmed || s.you.role !== "operator";
  $("statusactions").hidden = r.kind === "sim" || ["ok", "not_confirmed"].includes(r.transmit) || s.you.role !== "operator";
  renderMovedCard(r.audio_moved, s.you.role === "operator");
  $("checkactions").hidden = $("levelstab").hidden = !levels || s.you.role !== "operator";
  $("statusadvanced").hidden = s.you.role !== "operator";
  showAdvanced(state.advanced === "level" && !levels ? "station" : state.advanced);
  if (s.you.role === "operator") await Promise.all([loadStation(), showDevices(), showMaps()]);
  mapAroundHere();
  if (levels) renderLevels(levels);
  $("statuslist").replaceChildren(
    ...rows.flatMap(([term, text]) => {
      const dt = document.createElement("dt");
      dt.textContent = term;
      const dd = document.createElement("dd");
      dd.textContent = text;
      return [dt, dd];
    }),
  );
  $("endactions").hidden = !s.can_end;
  if (!$("status").open) $("status").showModal();
}

// A station that an icon started has no terminal to end it in (decision 0165).
async function endPyrsos() {
  const path = state.mode === "setup" ? "/api/v1/setup/end" : "/api/v1/end";
  const result = await api("POST", path).catch(() => null);
  if (!result || result.status !== 202) {
    const said = result ? detail(result) : t("The gateway did not answer.");
    $(state.mode === "setup" ? "setuperror" : "statusresult").textContent = said;
    return;
  }
  if ($("status").open) $("status").close();
  if (state.socket) state.socket.close();
  state.socket = null;
  state.mode = "ended";
  hideAll();
  for (const id of ["pausebutton", "newerpill"]) $(id).hidden = true;
  $("ended").hidden = false;
}

// Settings shows one thing at a time.
function showAdvanced(tab) {
  for (const name of ["station", "level", "map", "device"]) {
    $(name + (name === "map" ? "sadvanced" : "advanced")).hidden = name !== tab;
    $(name + "stab").setAttribute("aria-pressed", name === tab);
  }
}

function chooseAdvanced(tab) {
  state.advanced = tab;
  showAdvanced(tab);
  watchLevels();
}

// ------------------------------------------------------------------ help (decision 0174)
//
// Each section of the help is a topic, and its heading is its name in the menu.
function helpMenu() {
  $("helpmenu").replaceChildren(...[...$("helptopics").children].map((topic) => {
    const choice = button(topic.querySelector("h3").textContent, () => readTopic(topic.id));
    choice.dataset.topic = topic.id;
    choice.className = "link " + topic.className;
    return choice;
  }));
}

function chooseTopic(id) {
  for (const topic of $("helptopics").children) topic.hidden = topic.id !== id;
  for (const choice of $("helpmenu").children) choice.setAttribute("aria-current", String(choice.dataset.topic === id));
  $("helptopics").scrollTop = 0;
}

// On a narrow screen there is room for the menu or for a topic.
function readTopic(id) {
  chooseTopic(id);
  $("help").classList.add("reading");
}

// It opens where the operator is: at the apps, at an open conversation, or at the start.
function showHelp() {
  $("help").classList.remove("reading");
  $("help").showModal();
  chooseTopic(!$("apps").hidden ? "help-apps" : state.peer ? "help-messages" : "help-start");
}

// --------------------------------------------------- newer versions (decision 0149)

function renderNewer(newer) {
  $("newer").hidden = false;
  $("newerupdate").hidden = $("newernotes").hidden = !newer.newer;
  state.newer = !!newer.newer;
  renderPill();
  $("newerdaily").checked = newer.daily;
  $("newertext").textContent = !newer.answered ? t("It could not check. Is this computer on the internet?")
    : newer.newer ? t("Version {version} is available.", { version: newer.latest })
    : newer.newer === false ? t("You have the newest version.") : "";
  $("newerline").hidden = !newer.update;
  $("newerinstaller").hidden = !!newer.update;
  $("newercommand").textContent = newer.update;
  if (newer.notes) $("newernotes").href = newer.notes;
}

// For a newer Pyrsos, and for newer files of apps.
function renderPill() {
  const newer = (apps.list || []).filter((a) => a.newer);
  $("newerpill").hidden = state.role !== "operator" || (!state.newer && !newer.length);
  $("newerapps").hidden = !newer.length;
  $("newerapps").textContent = t("Newer files of your apps: {names}. Update them in the Apps area.", { names: newer.map(appName).join(", ") });
}

// In whatever area.
function signedIn() {
  return !$("app").hidden || !$("apps").hidden;
}

// Without a word where the gateway looks for none, as in the demo.
async function loadNewer() {
  const result = state.role !== "operator" ? null : await api("GET", "/api/v1/newer").catch(() => null);
  if (result && result.status === 200) renderNewer(result.data);
  else {
    $("newer").hidden = true;
    state.newer = false;
    renderPill();
  }
}

async function askNewer(path, body) {
  const result = await api("POST", path, body).catch(() => null);
  if (result && result.status === 200) renderNewer(result.data);
  else $("newertext").textContent = result ? detail(result) : t("The gateway did not answer.");
  return result && result.status === 200;
}

async function lookForNewer() {
  $("newerbutton").disabled = true;
  $("newertext").textContent = t("Checking...");
  await askNewer("/api/v1/newer");
  $("newerbutton").disabled = false;
}

async function lookDaily() {
  if (!await askNewer("/api/v1/newer/daily", { daily: $("newerdaily").checked })) {
    $("newerdaily").checked = !$("newerdaily").checked;
  } else if ($("newerdaily").checked) loadNewer(); // the first of them now
}

// ------------------------------------------------------------- maps (decision 0179)

const MAP_REFUSED = {
  locator: t("This is not a locator, such as KN10 or KN10AB."),
  map_is_there: t("This map is here already."),
  disk_full: t("There is no room for it on the disk."),
  no_answer: t("The map service did not respond. Is there an internet connection?"),
  nothing_there: t("There is no map of this place."),
};

const megabytes = (n) => t("{n} MB", { n: Math.max(1, Math.round(n / 1e6)) });

// Around this station, unless an app or the operator gives another place.
function chooseMaps(locator) {
  state.mapsHere = true;
  chooseAdvanced("map");
  if (locator) $("mapplace").value = locator;
  mapAroundHere();
}

// In this page or in another one, or by a file that was put into the folder.
function mapsChanged() {
  appMap();
  if ($("status").open && state.role === "operator") showMaps();
}

function mapAroundHere() {
  if (state.mapsHere && !$("mapplace").value) $("mapplace").value = $("locator").value;
}

async function showMaps() {
  const result = await api("GET", "/api/v1/maps").catch(() => null);
  if (result && result.status === 200) renderMaps(result.data);
}

function renderMaps({ folder, maps, work }) {
  clearTimeout(state.mapsTimer);
  $("maps").replaceChildren(...maps.map((map) => {
    const about = span(map.name, "grow");
    about.append(span(megabytes(map.bytes), "muted"));
    return item([about, button(t("Remove"), () => changeMaps("DELETE", "/" + encodeURIComponent(map.name)))]);
  }));
  $("maps").title = folder;
  const busy = work && work.state !== "failed";
  $("mapform").hidden = Boolean(busy);
  $("mapget").hidden = !work || work.state !== "found";
  $("mapend").hidden = !busy;
  if (work) $("maptext").textContent = {
    looking: t("Looking for {name}…", work),
    found: t("{name}: about {size}.", { name: work.name, size: megabytes(work.bytes) }),
    getting: t("{name}: {done} of {size}.", { name: work.name, done: megabytes(work.done), size: megabytes(work.bytes) }),
    failed: MAP_REFUSED[work.why] || t("The map could not be downloaded."),
  }[work.state];
  else if (state.mapsBusy) $("maptext").textContent = t("The map has been saved.");
  state.mapsBusy = Boolean(busy);
  if (busy && work.state !== "found") state.mapsTimer = setTimeout(showMaps, $("status").open ? 1000 : 5000);
}

async function changeMaps(method, path, body) {
  $("maptext").textContent = "";
  state.mapsBusy = false;
  const result = await api(method, "/api/v1/maps" + path, body).catch(() => null);
  const why = result && result.data && result.data.detail;
  await showMaps();
  if (!result) $("maptext").textContent = t("The gateway did not answer.");
  else if (result.status >= 300) $("maptext").textContent = MAP_REFUSED[why] || (result.status === 422 ? MAP_REFUSED.locator : detail(result));
}

// -------------------------------------------------- other devices (decision 0145)

const MAY = { operator: t("do everything"), user: t("read and write messages"), viewer: t("see the station only") };

async function showDevices() {
  const result = await api("GET", "/api/v1/clients").catch(() => null);
  if (!result || result.status !== 200) return;
  renderNetwork(result.data.network);
  $("devices").replaceChildren(...result.data.clients.map((device) => {
    const revoke = button(t("Revoke"), () => revokeDevice(device.name));
    const about = span(device.name, "grow");
    about.append(span([MAY[device.role], ...usedWhen(device)].join(", "), "muted"));
    return item([about, revoke]);
  }));
}

// Which of them are in use, in days: the gateway keeps it to the hour.
function usedWhen(device) {
  const day = (utcS) => new Date(utcS * 1000).toLocaleDateString(LANGUAGE, { day: "numeric", month: "short", year: "numeric" });
  return [
    ...(device.made === null ? [] : [t("made {day}", { day: day(device.made) })]),
    device.used !== null ? t("last used {day}", { day: day(device.used) })
      : device.made !== null ? t("not used yet") : t("last use not known"),
  ];
}

// Without a network of its own to open, as in the demo, there is nothing to choose.
function renderNetwork(network) {
  $("networkrow").hidden = !network || network.by_file;
  $("network").checked = Boolean(network && network.open);
  $("networkplain").hidden = Boolean(network && network.encrypted);
  $("networktext").textContent = !network ? t("The demo answers on this computer only.")
    : !network.open ? t("Now the gateway answers on this computer only.")
    : network.urls.length ? t("On the other device open {address}", { address: network.urls.join(", ") })
    : t("This computer has no address on a local network now.");
}

// The gateway listens anew, so the page loses it for a moment.
async function openNetwork() {
  const wanted = $("network").checked;
  $("network").disabled = true;
  $("networktext").textContent = wanted ? t("Opening...") : t("Closing...");
  const asked = await api("POST", "/api/v1/network", { open: wanted }).catch(() => null);
  let now = null;
  for (let tries = 0; asked && asked.status === 202 && tries < 20; tries += 1) {
    await new Promise((done) => setTimeout(done, 500));
    const result = await api("GET", "/api/v1/clients").catch(() => null);
    now = result && result.status === 200 ? result.data.network : null;
    if (now && now.open === wanted) break;
  }
  $("network").disabled = false;
  if (now) renderNetwork(now);
  if (!now || now.open !== wanted) {
    $("network").checked = Boolean(now && now.open);
    $("networktext").textContent = asked && asked.status === 202 && wanted
      ? t("It could not be opened: another program may have the port. See the gateway's log.") : t("The gateway did not answer.");
  }
}

function hideDeviceToken() {
  $("devicetoken").hidden = true;
  $("devicetokenvalue").textContent = $("deviceresult").textContent = "";
}

async function addDevice(event) {
  event.preventDefault();
  hideDeviceToken();
  const name = $("devicename").value.trim();
  const result = await api("POST", "/api/v1/clients", { name, role: $("devicerole").value }).catch(() => null);
  if (!result || result.status !== 201) {
    $("deviceresult").textContent = !result ? t("The gateway did not answer.")
      : result.status === 409 ? t("There is a device of that name. Choose another name, or revoke it first.")
      : detail(result);
    return;
  }
  $("devicename").value = "";
  $("devicetokentext").textContent = t("The token for {name}. Copy it to the device now: it is not shown again.", { name });
  $("devicetokenvalue").textContent = result.data.token;
  $("devicetoken").hidden = false;
  await showDevices();
}

async function copyToken() {
  let copied = true;
  try { // a page without https, other than on this computer, has no clipboard
    await navigator.clipboard.writeText($("devicetokenvalue").textContent);
  } catch {
    copied = false;
  }
  $("deviceresult").textContent = copied ? t("Copied.") : t("The browser did not copy it: select it and copy it by hand.");
}

async function revokeDevice(name) {
  hideDeviceToken();
  const result = await api("POST", "/api/v1/clients/revoke", { name }).catch(() => null);
  $("deviceresult").textContent = !result ? t("The gateway did not answer.")
    : result.status === 204 ? t("{name} is signed out, and its token does not work any more.", { name }) : detail(result);
  await showDevices();
}

// The station's sound card in another USB port: the gateway finds it by its name, and
// the operator says whether it is the one (decision 0141).
function renderMovedCard(card, operator) {
  $("cardactions").hidden = !card;
  if (!card) return;
  $("cardtext").textContent = t("Found in another USB port: {card}, at {place}.", { card: card.product || card.name, place: card.id })
    + " " + (operator ? t("Is it your radio's sound card?") : t("An operator can choose it."));
  $("cardbutton").hidden = !operator;
  $("cardbutton").dataset.card = card.id;
}

async function useCard() {
  $("cardbutton").disabled = true;
  $("statusresult").textContent = t("Opening the sound card...");
  try {
    const result = await api("POST", "/api/v1/radio/use-card", { id: $("cardbutton").dataset.card }).catch(() => null);
    const chosen = result && result.status === 200;
    // The rest of Status follows when the modem is ready, or with the next look.
    $("statusresult").textContent = !result ? t("The gateway did not answer.")
      : chosen ? t("The station uses it from now on. The modem starts in a moment.")
      : result.data && result.data.detail === "card_not_there" ? t("It is no longer there. Look at Status again.")
      : detail(result);
    if (chosen) $("cardactions").hidden = true;
  } finally {
    $("cardbutton").disabled = false;
  }
}

async function modemReady() {
  await showStatus();
  $("statusresult").textContent = t("The modem is ready.");
}

function khz(hz) {
  return (hz / 1000).toFixed(3).replace(/0{1,2}$/, "") + " kHz";
}

// Hamlib's name for a mode, in the operator's words.
function modeName(mode) {
  return mode === "PKTUSB" ? t("USB data mode") : mode;
}

// The operator owns the radio: a dial elsewhere is no fault, and Pyrsos waits
// (decision 0119).
function frequencyText(r) {
  const place = r.session_hz === null ? r.works_on_hz : r.session_hz;
  if (!r.paused) {
    const where = r.session_hz === null ? t("Pyrsos works on {place}", { place: khz(place) })
      : t("Pyrsos works on {place} for this session", { place: khz(place) });
    return [where, r.mode && modeName(r.mode), r.narrow_only && t("with the narrow signal only")].filter(Boolean).join(", ");
  }
  if (r.dial_hz !== null && r.dial_hz === place) {
    const back = r.works_in === "PKTUSB" ? t("its {mode}", { mode: modeName(r.works_in) }) : modeName(r.works_in);
    return t("Paused: the radio is in {mode}. Set it back to {back} to go on.", { mode: modeName(r.mode), back });
  }
  const dial = r.dial_hz === null ? t("Paused: the dial was not read yet.") : t("Paused: the dial is at {place}.", { place: khz(r.dial_hz) });
  if (elsewhere(r)) return dial;
  return dial + " " + (r.works_on_hz === null ? t("No frequency was chosen yet.")
    : t("Set it back to {place} to go on.", { place: khz(place) }));
}

const callingAt = (hz) => state.calling.find((c) => c.frequency_hz === hz);

// The operator has the station on a frequency of his own, or is about to choose one. If he
// turns the dial then, he is not sent back, unless a session waits there.
function elsewhere(r) {
  const own = state.choosing || (r.works_on_hz !== null && !callingAt(r.works_on_hz));
  return own && !state.sessions.some((s) => s.state !== "closed");
}

// A band is Pyrsos-IM's choice of a calling frequency; the gateway sets the radio. Custom is
// any frequency: typed, or as it is on the radio.
function renderBand(r) {
  const operator = state.role === "operator", known = callingAt(r.works_on_hz);
  const own = operator && state.choosing ? "custom" : known ? known.band : r.works_on_hz === null ? "" : "custom";
  const options = state.calling.map((c) => new Option(c.band + ", " + khz(c.frequency_hz), c.band));
  if (own === "") options.unshift(new Option(t("Choose a band"), ""));
  // Who cannot type the frequency reads it here.
  if (operator || own === "custom") options.push(new Option(operator ? t("Custom:") : t("Custom: {place}", { place: khz(r.works_on_hz) }), "custom"));
  $("band").replaceChildren(...options);
  $("band").value = own;
  $("customform").hidden = !operator || own !== "custom";
  const at = r.dial_hz === null ? r.works_on_hz : r.dial_hz;
  if ($("customform").hidden) state.typed = false;
  else if (!state.typed) $("customkhz").value = at === null ? "" : at / 1000;
  lockBand();
  $("stepband").hidden = r.works_on_hz !== null;
  state.place = r.session_hz === null || r.session_hz === undefined ? r.works_on_hz : r.session_hz;
  state.tuneW = r.tune_w;
  appRadio();
  state.away = r.session_hz !== null && r.session_hz !== undefined && r.session_hz !== r.works_on_hz;
  $("tunebutton").hidden = state.role !== "operator" || r.tuner !== "builtin";
  $("tunebutton").disabled = r.paused || state.tuning || state.settingRadio;
  $("tunebutton").title = r.tune_w
    ? t("Start the radio's antenna tuner here: it transmits a carrier of about {power} W", { power: r.tune_w })
    : t("Start the radio's antenna tuner here: it transmits a carrier");
  $("backbutton").hidden = !operator || r.dial_hz === null || !r.paused || !state.place || elsewhere(r);
  $("backbutton").textContent = state.place ? t("Back to {place}", { place: khz(state.place) }) : "";
  $("usebutton").hidden = state.role !== "operator" || r.dial_hz === null || !(r.paused || !r.mode_fits);
  if (state.asked || state.settingRadio) return; // the question stays until it is answered
  $("endbutton").hidden = true;
  $("bandresult").textContent = r.works_on_hz === null ? "" : r.paused ? frequencyText(r)
    : state.tuneText || (r.session_hz !== null ? frequencyText(r) : modeText(r));
}

// While the radio is being set or tuned, no other frequency is chosen.
function lockBand() {
  const locked = state.role !== "operator" || state.settingRadio || state.tuning;
  for (const id of ["band", "customkhz", "customset"]) $(id).disabled = locked;
}

// A tune starts here and nowhere else (decision 0134). The gateway waits for its turn,
// and events say what becomes of it.
const TUNE_REFUSED = {
  other_frequency: t("The frequency has just changed. Press Tune again."),
  busy: t("The radio is busy. Try again."),
  duty_cycle: t("The radio has transmitted for long enough. Wait a minute, then tune."),
  inhibited: t("Transmitting is stopped: see Status."),
  not_confirmed: t("Transmitting is stopped: see Status."),
  adapter_unavailable: t("The modem is unavailable: see Status."),
  radio_unhealthy: t("The radio does not answer: see Status."),
};
// Why nothing may be transmitted, and what the operator does about it (decision 0159).
const BY_ITSELF = t("The station goes on by itself once the radio answers and is in receive.");
const BLOCKED = {
  radio_absent: t("the radio is not connected. Connect its USB cable.") + " " + BY_ITSELF,
  radio_fault: t("the radio does not answer. Check that it is on, and its cable.") + " " + BY_ITSELF,
  radio_check: t("the radio did not answer the check at the start.") + " " + BY_ITSELF,
  ptt_unverified: t("it is not known whether the radio is in receive.") + " " + BY_ITSELF,
  tune_overrun: t("the radio is still tuning.") + " " + BY_ITSELF,
  not_confirmed: t("Pyrsos is not tested with a radio on this system. An operator has to allow it."),
  ptt_stuck: t("the radio said that it still transmits. Look at it: if it is in receive, press Recover; if not, switch it off."),
};

// ``anyway``: the button offers the tune once more, although the channel is busy.
function sayTune(text, tuning, anyway) {
  state.tuneText = $("bandresult").textContent = text;
  state.tuning = tuning;
  $("tunebutton").disabled = tuning || state.settingRadio;
  lockBand();
  state.tuneAnyway = !!anyway;
  $("tunebutton").textContent = anyway ? t("Tune anyway") : t("Tune");
  clearTimeout(state.tuneTimer);
  if (!tuning) state.tuneTimer = setTimeout(() => {
    sayTune("", false);
    loadBand();
  }, 20000);
}

async function tune() {
  const anyway = state.tuneAnyway;
  sayTune(t("Waiting to tune..."), true);
  const body = { frequency_hz: state.place, anyway };
  const result = await api("POST", "/api/v1/radio/tune", body).catch(() => null);
  if (result && result.status === 202) return;
  const reason = result && result.data && result.data.detail;
  if (reason === "channel_busy") sayTune(t("The channel is busy."), false, true);
  else sayTune(!result ? t("The gateway did not answer.") : TUNE_REFUSED[reason] || t("Not tuned: {why}", { why: detail(result) }), false);
}

function tuneEvent(kind, data) {
  if (kind === "started") sayTune(state.tuneW ? t("Tuning, with about {power} W...", { power: state.tuneW }) : t("Tuning..."), true);
  else if (kind === "completed") sayTune(t("Tuned in {seconds} s.", { seconds: data.seconds }), false);
  else if (kind === "failed" && data.reason === "tune_refused") sayTune(t("The radio did not start its tuner. Try again."), false);
  else if (kind === "failed") sayTune(t("The tune failed: {why}.", { why: data.detail || data.reason }), false);
}

function modeText(r) {
  if (!r.mode_fits) return t("The radio did not take a mode for data: it is in {mode}. Set it on the radio, then use the dial's frequency.", { mode: modeName(r.mode) });
  return r.mode ? "" : t("The radio cannot say its mode: set it to upper sideband for data.");
}

async function loadBand() {
  const [radio, calling] = await Promise.all([
    api("GET", "/api/v1/radio"),
    state.calling.length ? null : api("GET", "/api/v1/im/frequencies"),
  ]);
  if (calling && calling.status === 200) state.calling = calling.data;
  if (radio.status === 200) renderBand(radio.data);
}

// A session stays behind on the old frequency: the first answer says so, and the
// second press ends it.
async function useFrequency(wanted, end) {
  state.asked = null;
  state.settingRadio = true; // Tune and the band are back with the new frequency, in renderBand
  if (!state.tuning) sayTune("", false);
  $("endbutton").hidden = true;
  $("usebutton").disabled = true;
  $("bandresult").textContent = t("Setting the radio...");
  const body = { ...wanted, end_sessions: !!end };
  const result = await api("POST", "/api/v1/radio/use-frequency", body).catch(() => null);
  state.settingRadio = false;
  $("usebutton").disabled = false;
  const refused = result && result.status !== 200 && result.data.detail;
  if (refused === "session_active") state.asked = wanted;
  if (result && result.status === 200) state.choosing = state.typed = false;
  await reloadAll().catch(() => null);
  if (refused === "session_active") {
    $("bandresult").textContent = t("A session is open here. Changing the frequency ends it.");
    $("endbutton").hidden = false;
  } else if (!result || result.status !== 200) {
    $("bandresult").textContent = !result ? t("The gateway did not answer.") : RECOVERY_REFUSED[refused] || detail(result);
  }
}

// The dial was turned: the gateway turns it back, and an open session goes on.
async function goBack() {
  $("backbutton").disabled = $("usebutton").disabled = true;
  $("bandresult").textContent = t("Setting the radio...");
  state.settingRadio = true;
  const result = await api("POST", "/api/v1/radio/back").catch(() => null);
  state.settingRadio = $("backbutton").disabled = $("usebutton").disabled = false;
  await reloadAll().catch(() => null);
  if (result && result.status === 200) return;
  $("bandresult").textContent = !result ? t("The gateway did not answer.") : RECOVERY_REFUSED[result.data.detail] || detail(result);
}

function chooseBand() {
  const c = state.calling.find((one) => one.band === $("band").value);
  state.choosing = !c;
  state.typed = false;
  if (c) useFrequency({ frequency_hz: c.frequency_hz, narrow_only: c.narrow_only });
  else loadBand().then(() => $("customkhz").select());
}

function setCustom(e) {
  e.preventDefault();
  const hz = Math.round(Number($("customkhz").value) * 1000);
  if (hz > 0) useFrequency({ frequency_hz: hz });
}

const RECOVERY_REFUSED = {
  not_inhibited: t("Nothing to recover: transmitting is allowed."),
  radio_busy: t("The radio is busy. Try again in a moment."),
  frequency_refused: t("The radio did not go to that frequency."),
  radio_unhealthy: t("The radio does not answer. Check it and its cable first."),
  ptt_stuck: t("PTT still reads keyed. Check the radio, then recover again."),
  tune_in_progress: t("The radio is still finishing its tune. Transmitting is allowed again once it ends."),
  ptt_unverified: t("PTT could not be read back. Try again."),
};

// The station then sends nothing until it is recovered, so Status opens with Recover.
async function stopTransmitting() {
  const result = await api("POST", "/api/v1/radio/stop").catch(() => null);
  if (!result || result.status !== 200) {
    $("transmit").textContent = t("Stop refused: {why}", { why: result ? detail(result) : t("the gateway did not answer") });
    $("transmit").className = "pill bad";
    return;
  }
  $("check").close();
  if (state.role !== "operator") return reloadAll(); // Recover is the operator's
  $("statusresult").textContent = "";
  await Promise.all([reloadAll(), showStatus()]);
  $("statusactions").scrollIntoView({ block: "nearest" });
}

// On a system where no radio was tried the operator is asked once, before anything is sent
// (decision 0182). "Not now" holds until the page is opened again; Status has the button.
function askUntested() {
  state.untestedAsked = true;
  $("untestedresult").textContent = "";
  if (!$("untested").open) $("untested").showModal();
}

async function allowUntested() {
  $("untestedyes").disabled = true;
  const result = await api("POST", "/api/v1/radio/confirm-untested").catch(() => null);
  $("untestedyes").disabled = false;
  if (!result || result.status !== 200) {
    $("untestedresult").textContent = result ? detail(result) : t("The gateway did not answer.");
    return;
  }
  $("untested").close();
  await Promise.all([reloadAll(), $("status").open ? showStatus() : null]);
}

// Nothing is sent by itself until Continue (decision 0130). The gateway answers a
// pause once the transmission under way is over, and only then the page says Paused.
async function pauseOrContinue() {
  const button = $("pausebutton");
  const wanted = !state.pausedByOperator;
  button.disabled = true;
  if (wanted) $("transmit").textContent = t("Pausing...");
  state.pausing = wanted;
  const result = await api("POST", "/api/v1/radio/" + (wanted ? "pause" : "continue")).catch(() => null);
  state.pausing = false;
  button.disabled = false;
  await reloadAll().catch(() => null);
  if (!result || result.status !== 200) {
    const why = result ? detail(result) : t("the gateway did not answer");
    $("transmit").textContent = wanted ? t("Pause refused: {why}", { why }) : t("Continue refused: {why}", { why });
    $("transmit").className = "pill bad";
  }
}

async function recoverTransmit() {
  $("recoverbutton").disabled = true;
  $("statusresult").textContent = t("Reading PTT back from the radio...");
  try {
    const result = await api("POST", "/api/v1/radio/recover").catch(() => null);
    const d = result && result.data && result.data.detail;
    $("statusresult").textContent =
      result && result.status === 200 ? t("Recovered: transmitting is allowed again.")
      : !result ? t("The gateway did not answer.")
      : RECOVERY_REFUSED[d] || detail(result);
    await Promise.all([reloadAll(), showStatus()]); // the header's transmit state too
  } finally {
    $("recoverbutton").disabled = false;
  }
}

// -------------------------------------------------------------------- state

async function reloadAll(status) {
  status = status || (await api("GET", "/api/v1/status"));
  const s = status.data;
  state.role = s.you.role;
  state.blocked = s.transmit !== "ok";
  state.noModem = !!s.modem_unavailable;
  state.still = s.paused || s.paused_by_operator;
  state.callsign = s.callsign;
  // Without a modem the station controls the radio only (decision 0089): no
  // session opens and no message is sent, so the page offers neither.
  state.modem = s.modem;
  $("nomodem").hidden = s.modem;
  $("newmsg").hidden = state.role === "viewer" || !s.modem;
  $("call").textContent = s.callsign;
  named("Pyrsos gateway", s.callsign, s.radio === "sim");
  // Stopping is for any user or operator of a real radio; recovery is the
  // operator's, in Status (decision 0096).
  $("stopbutton").hidden = s.radio !== "rigctld" || state.role === "viewer";
  state.pausedByOperator = s.paused_by_operator;
  $("pausebutton").hidden = s.radio !== "rigctld" || !s.modem || state.role !== "operator";
  // Its two names are the same in every language, as on a radio (decision 0143).
  $("pausebutton").textContent = s.paused_by_operator && !state.pausing ? "Continue" : "Pause";
  // Ready means all of it: the gateway, the radio and the modem (decision 0134). A radio
  // that does not answer inhibits transmitting.
  const transmit = $("transmit");
  const missing = s.transmit === "emergency_stop" ? t("Stopped: see Status")
    : s.transmit !== "ok" ? t("Transmitting blocked: see Status") : s.modem_unavailable ? t("Modem unavailable") : "";
  transmit.hidden = state.reconnecting;
  transmit.textContent = missing || (state.pausing ? t("Pausing...") : s.paused ? t("Paused") : t("Transmit ready"));
  transmit.className = "pill " + (missing ? "bad" : s.paused ? "" : "ok");
  if (s.unconfirmed && state.role === "operator" && !state.untestedAsked) askUntested();
  $("connectform").hidden = state.role !== "operator" || !s.modem;
  // The band is the station's, whatever area is looked at; without a radio there is none.
  $("bandbar").hidden = s.radio !== "rigctld" || !s.modem;
  $("help").classList.toggle("has-radio", !$("bandbar").hidden);
  await Promise.all([loadStations(), loadSessions(), loadMessages(), $("bandbar").hidden ? null : loadBand(), loadApps()]);
}

async function loadStations() {
  const load = ++state.loads.stations;
  const stations = (await api("GET", "/api/v1/stations")).data || [];
  if (load !== state.loads.stations) return; // a later load answers instead
  state.stations = stations;
  state.stationsAt = Date.now(); // ages in the answer are as of this moment
  renderStations();
  renderMove();
  appHeard();
  await loadBeacon();
}

// ----------------------------------- this station's own beacons (decision 0148)

function renderBeacon(beacon) {
  $("beaconing").hidden = state.role !== "operator";
  $("beacons").checked = beacon.on;
  const minutes = beacon.next_s === null ? null : Math.round(beacon.next_s / 60);
  const lately = beacon.last !== null && Date.now() / 1000 - beacon.last < 86400;
  $("beacontext").textContent = !beacon.on ? t("The radio sends a short beacon by itself now and then.") : [
    ...(lately ? [t("Last beacon {time}.", { time: clockTime(beacon.last) })] : []),
    beacon.waiting ? t("A beacon waits for a clear channel.")
      : beacon.missed ? t("A beacon could not be sent and is tried again.")
      : minutes ? t("Next beacon in about {n} min.", { n: minutes })
      : t("Next beacon in less than a minute."),
  ].join(" ");
  // Asked again soon after the next one, so that the page shows that it went out.
  clearTimeout(state.beaconTimer);
  if (beacon.on) state.beaconTimer = setTimeout(loadBeacon, 1000 * Math.min(Math.max(beacon.next_s || 0, 5) + 5, 60));
}

function clockTime(utcS) {
  return new Date(utcS * 1000).toLocaleTimeString(LANGUAGE, { hour: "2-digit", minute: "2-digit", hour12: false });
}

// The Maidenhead locator of a place, with 4 or 6 characters.
function locatorOf(latitude, longitude, length) {
  let lon = Math.min(longitude + 180, 359.999999), lat = Math.min(latitude + 90, 179.999999), text = "";
  for (const [wide, high, first] of [[20, 10, "A"], [2, 1, "0"], [1 / 12, 1 / 24, "A"]].slice(0, length / 2)) {
    for (const [value, step] of [[lon, wide], [lat, high]]) {
      text += String.fromCharCode(first.charCodeAt(0) + Math.floor(value / step));
    }
    lon %= wide;
    lat %= high;
  }
  return text;
}

// Fills a locator in from where the browser says that this device is. The browser asks the
// user first. Without a receiver for GPS it asks a service on the internet, and may be far
// off: then the locator is shorter, or stays for the user to type.
function findPlace(input, text, filled) {
  text.textContent = t("Looking for your position…");
  navigator.geolocation.getCurrentPosition(({ coords }) => {
    const km = Math.ceil(coords.accuracy / 1000);
    if (km > 100) {
      text.textContent = t("The position found is not accurate enough. Type your locator.");
      return;
    }
    input.value = locatorOf(coords.latitude, coords.longitude, km > 5 ? 4 : 6);
    text.textContent = t("Found to within {km} km. Correct it if it is wrong.", { km });
    filled();
  }, (error) => {
    text.textContent = error.code === error.PERMISSION_DENIED
      ? t("The browser is not allowed to give your position. Type your locator.")
      : t("This browser did not find your position, which is common on Linux. Type your locator. The Station map, under Apps, shows it for any place.");
  }, { timeout: 20000 });
}

const PLACE_USE = t("Optional. Your beacons say it, so that others see you on their map. The Station map, under Apps, shows the locator of any place.");

// The station's own settings, whatever the operator uses it for: under Status.
async function loadStation() {
  $("stationerror").textContent = "";
  const [beacon, callsign] = await Promise.all([api("GET", "/api/v1/beacon").catch(() => null),
    api("GET", "/api/v1/callsign").catch(() => null), loadMoves()]);
  renderCallsign(callsign && callsign.status === 200 ? callsign.data : null);
  const there = !!beacon && beacon.status === 200; // without a modem there are no beacons
  for (const part of document.querySelectorAll("#stationadvanced .placerow")) part.hidden = !there;
  if (!there || document.activeElement === $("locator")) return;
  $("locator").value = beacon.data.locator || "";
  $("placetext").textContent = PLACE_USE;
}

// Its prefix and suffix (decision 0175). Where the page cannot change them, only the callsign.
function renderCallsign(own) {
  if (own && (!$("callbutton").hidden || [$("callprefix"), $("callsuffix")].includes(document.activeElement))) return;
  for (const part of document.querySelectorAll("#callparts .callpart")) part.hidden = !own;
  $("stationcall").textContent = own ? own.home : state.callsign;
  $("calltext").textContent = "";
  $("callbutton").hidden = true;
  if (!own) return;
  $("callprefix").value = own.prefix;
  $("callsuffix").value = own.suffix;
}

function newCallsign() {
  const typed = ["callprefix", "callsuffix"].map((id) => $(id).value.trim().toUpperCase().replace(/^\/+|\/+$/g, ""));
  return [typed[0], $("stationcall").textContent, typed[1]].filter(Boolean).join("/");
}

function showNewCallsign() {
  const callsign = newCallsign();
  $("callbutton").hidden = callsign === state.callsign;
  $("calltext").textContent = $("callbutton").hidden ? ""
    : t("On the air: {callsign}. For the others it is another station, with a conversation of its own. Messages that wait go out with it.", { callsign });
}

async function useCallsign() {
  const callsign = newCallsign();
  const body = { prefix: $("callprefix").value, suffix: $("callsuffix").value };
  const result = await api("POST", "/api/v1/callsign", body).catch(() => null);
  const why = result && result.data && result.data.detail;
  if (result && result.status === 202) $("callbutton").hidden = true;
  $("calltext").textContent = !result ? t("The gateway did not answer.")
    : result.status === 202 ? t("The station starts again as {callsign}.", { callsign })
    : why === "session_open" ? t("A session is open. Close it first.")
    : why === "not_a_callsign" ? t("Letters, digits and /, at most 12 with your callsign.") : detail(result);
}

async function sayPlace() {
  const result = await api("POST", "/api/v1/beacon/place", { locator: $("locator").value.trim() || null }).catch(() => null);
  const ok = result && result.status === 200;
  $("stationerror").textContent = ok ? "" : !result ? t("The gateway did not answer.")
    : result.data.detail === "not_a_locator" ? t("This is not a locator, such as KN10 or KN10AB.") : detail(result);
  if (ok) $("locator").value = result.data.locator || "";
}

async function loadBeacon() {
  if ($("app").hidden || $("bandbar").hidden) return;
  const result = await api("GET", "/api/v1/beacon").catch(() => null);
  if (result && result.status === 200) renderBeacon(result.data);
}

async function chooseBeacons() {
  const result = await api("POST", "/api/v1/beacon", { on: $("beacons").checked }).catch(() => null);
  if (result && result.status === 200) {
    renderBeacon(result.data);
    return;
  }
  $("beacons").checked = !$("beacons").checked;
  $("beacontext").textContent = result ? detail(result) : t("The gateway did not answer.");
}

// "4 min ago" from an age in seconds at fetch time, kept current between fetches.
function ago(ageS) {
  const s = ageS + Math.floor((Date.now() - state.stationsAt) / 1000);
  if (s < 60) return t("just now");
  if (s < 3600) return t("{n} min ago", { n: Math.floor(s / 60) });
  if (s < 86400) return t("{n} h ago", { n: Math.floor(s / 3600) });
  return t("{n} d ago", { n: Math.floor(s / 86400) });
}

// What we know about a station, and only that (decision 0068): heard is not
// reachable, and an old or missing measurement is never shown as a good link.
function stationLines(station) {
  if (!station) return [{ text: t("Never heard"), dim: true }];
  const lines = [];
  const heard = { ago: ago(station.heard_age_s) };
  lines.push({ text: station.presence === "recent" ? t("Heard {ago}", heard) : t("Not heard lately: last {ago}", heard) });
  lines.push({
    text: station.two_way_age_s === null ? t("No two-way contact yet")
      : t("Two-way contact {ago}", { ago: ago(station.two_way_age_s) }),
  });
  const link = station.link;
  if (!link || link.snr_db === null) {
    lines.push({ text: t("Link quality unknown"), dim: true });
  } else {
    const parts = ["SNR " + link.snr_db.toFixed(1) + " dB"];
    if (link.mode !== null) parts.push(t("mode {mode}", { mode: link.mode }));
    parts.push(ago(link.age_s));
    const text = parts.join(", ");
    lines.push({ text: link.stale ? t("{text} (stale)", { text }) : text, dim: link.stale });
  }
  return lines;
}

async function loadSessions() {
  const load = ++state.loads.sessions;
  const sessions = (await api("GET", "/api/v1/sessions")).data || [];
  const answering = state.modem ? (await api("GET", "/api/v1/calls")).data : null;
  if (load !== state.loads.sessions) return; // a later load answers instead
  state.sessions = sessions;
  state.answering = answering;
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
  setStream(t("Connecting"), "");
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
    if (event.type.startsWith("radio.tune_")) tuneEvent(event.type.slice(11), event.data);
    if (event.type.startsWith("session.")) {
      moveEvent(event.type.slice(8), event.data);
      callEvent(event.type.slice(8), event.data);
    }
    if (event.type === "hello") {
      const resumed = state.run === event.run;
      state.run = event.run;
      if (!resumed || state.seq === null) state.seq = event.seq;
      state.retryMs = 1000;
      setStream("", "ok"); // all is well: nothing to say
      if (state.reconnecting) {
        state.reconnecting = false;
        reloadAll();
        if (!resumed) mapsChanged(); // maybe, while the gateway was away
      }
      return;
    }
    if (event.type === "resync") {
      state.seq = event.seq;
      sayTune("", false); // its end may be among what was missed
      reloadAll();
      mapsChanged(); // so may this
      return;
    }
    state.seq = event.seq;
    const family = event.type.split(".")[0];
    if (family === "station") reloadSoon(["stations"]);
    else if (family === "session") reloadSoon(["sessions", "stations"]); // two-way contact
    else if (family === "link") reloadSoon(["stations"]); // a new measurement
    else if (family === "message" || family === "record") reloadSoon(["messages"]);
    else if (family === "radio") reloadAll();
    if (event.type === "message.received") newsIn("im");
    if (family === "app") appEvent(event.type.slice(4), event.data);
    if (family === "maps") mapsChanged();
    if (event.type === "radio.modem_ready" && $("status").open) modemReady();
    if (event.type === "radio.transmit" && $("status").open) showStatus();
  };
  socket.onclose = (closed) => {
    if (state.socket !== socket) return; // signed out
    if (closed.code === 4401) {
      signInHere().then((here) => {
        if (state.socket !== socket) return;
        if (here) openStream();
        else signOut(t("Your access token is not valid any more."));
      });
      return;
    }
    setStream(t("Reconnecting"), "bad");
    state.reconnecting = $("transmit").hidden = true;
    setTimeout(() => {
      if (state.socket === socket) openStream();
    }, state.retryMs);
    state.retryMs = Math.min(15000, state.retryMs * 2);
  };
}

function setStream(text, kind) {
  const el = $("stream");
  el.hidden = !text;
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

// Heard, in a session, or both (decisions 0060, 0068).
function stationCalls() {
  const calls = new Set(state.stations.map((s) => s.callsign));
  for (const s of state.sessions) if (s.state !== "closed") calls.add(s.peer);
  return [...calls].sort();
}

// In full with its conversation behind it, or the callsign alone, for a menu.
function stationRow(call, full) {
  const station = state.stations.find((s) => s.callsign === call);
  const session = sessionWith(call);
  const text = document.createElement("div");
  text.className = "grow";
  text.append(span(call, "who"));
  if (session) text.append(span(sessionLabel(session), "what" + (session.state === "connected" ? " ok" : "")));
  for (const line of full ? stationLines(station) : []) {
    text.append(span(line.text, "what small" + (line.dim ? " dim" : "")));
  }
  const parts = [span("", "dot " + (station ? station.presence : "none")), text];
  if (full && state.role !== "viewer") {
    text.classList.add("open");
    text.title = t("Open the conversation with {call}", { call });
    text.addEventListener("click", () => openPeer(call));
  }
  if (state.role === "operator" && state.modem) {
    const calls = session && session.state === "request_received"; // it has its own buttons
    if (session && !calls) parts.push(button(t("Close"), (b) => closeSession(session.id, b)));
    else if (!session) parts.push(button(t("Connect"), () => connect(call)));
  }
  return item(parts);
}

function renderStations() {
  const calls = stationCalls();
  $("stations").replaceChildren(...calls.map((call) => stationRow(call, true)));
  // Without a modem nothing is heard: the page says why the list stays empty.
  $("nostations").hidden = calls.length > 0 || !state.modem;
  $("nostationsmodem").hidden = calls.length > 0 || state.modem;
  $("stationcount").textContent = calls.length ? String(calls.length) : "";
  renderAppLink();
}

function sessionLabel(s) {
  const labels = {
    request_sent: t("Calling"),
    request_received: t("Calling you"),
    accepted: t("Answering"),
    connected: t("Connected"),
    link_recovery: t("Recovering"),
    qsy: t("Changing frequency"),
    disconnecting: t("Closing"),
    closed: t("Closed"),
  };
  return labels[s.state] || s.state;
}

function renderSessions() {
  renderCalls();
  renderStations(); // sessions are shown with their stations
  renderThread(); // the conversation's state and its messages' labels follow them
  watchChannel();
  appStations();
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
    let preview = last ? last.dir === "out" ? t("You: {text}", { text: last.text }) : last.text : "";
    let kind = "what";
    if (waiting) {
      preview = waiting === 1 ? t("1 message waiting") : t("{n} messages waiting", { n: waiting });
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
  $("nopeers").hidden = all.length > 0 || state.role === "viewer" || !state.modem;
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
  $("sendanyway").hidden = true;
  renderMove();
  if (!state.peer) {
    $("peerstate").textContent = "";
    return;
  }
  const session = sessionWith(state.peer);
  if (session && session.state === "connected") {
    $("peerstate").textContent = t("Connected");
  } else if (session) {
    // For as long as the call waits, not only while something is heard: a channel that is
    // busy now and then would show the button now and then (decision 0159).
    const waits = calling(session) && session.call && session.call.waits && !state.transmitting
      && !state.blocked && !state.noModem && !state.still && !goesAnyway(session);
    $("peerstate").textContent = sessionLabel(session) + "…" + (calling(session) ? " " + callText(session) : "");
    $("sendanyway").hidden = !waits || state.role !== "operator";
  } else if (!state.modem) {
    $("peerstate").textContent = t("No modem: no session can open");
  } else {
    // A message waits for a session; only an operator opens one (decision 0060).
    const ended = state.ended.get(state.peer);
    $("peerstate").textContent = (ended ? ended + " " : "") + t("No session: messages wait until one opens");
    if (state.role === "operator") {
      connectButton.textContent = t("Connect to {peer}", { peer: state.peer });
      connectButton.hidden = false;
    }
  }
}

// The two stations of a session go to another frequency together (decision 0133). What
// happened is told by the session's events, and stays until the next move or session.
function mayMove(session) {
  const told = state.moves.get(session.id);
  return session.can_move && state.role === "operator" && !(told && told.under_way);
}

// What became of the last QSY of a session, with the button that asks for it again.
function moveState(session) {
  const told = state.moves.get(session.id);
  if (!told) return othersHere(session);
  if (!told.again || !mayMove(session)) return [told.text];
  return [told.text, " ", button(t("Try again"), () => askToMove(session, told.hz))];
}

// Another station works on the frequency where this session is: a QSY would leave it free.
function othersHere(session) {
  if (state.away || !mayMove(session)) return [];
  const other = state.stations.find((s) => s.callsign !== session.peer && s.presence === "recent" && s.heard_age_s < 600);
  return other ? [t("{station} is on this frequency too. QSY leaves it free.", { station: other.callsign })] : [];
}

// How far apart two frequencies are says whether the antenna may have to be tuned again.
function tuneAgain(told) {
  if ($("tunebutton").hidden || !told || !told.hz || !told.from) return "";
  const ratio = told.hz / told.from;
  return ratio < 0.9 || ratio > 1.1 ? " " + t("Press Tune if the antenna needs it.") : "";
}

function renderMove() {
  const session = state.peer ? sessionWith(state.peer) : null;
  const may = !!session && mayMove(session);
  $("movebutton").hidden = !may || !$("moveform").hidden;
  if (!may) $("moveform").hidden = true;
  const parts = session ? moveState(session) : [];
  $("movestate").hidden = !parts.length;
  $("movestate").replaceChildren(...parts);
}

function tellMove(id, change) {
  state.moves.set(id, { ...state.moves.get(id), under_way: false, again: false, ...change });
  renderMove();
  renderAppLink();
}

async function askToMove(session, hz) {
  $("moveform").hidden = true;
  tellMove(session.id, { hz, from: state.place, under_way: true, text: t("Asking {peer} to QSY to {place}…", { peer: session.peer, place: khz(hz) }) });
  const result = await api("POST", "/api/v1/sessions/" + session.id + "/move", { frequencies_hz: [hz] }).catch(() => null);
  if (result && result.status === 202) return; // the events say the rest
  const refused = result && result.data.detail;
  tellMove(session.id, {
    text: !result ? t("The gateway did not answer.") : refused === "paused" ? t("The station is paused.")
      : refused === "moving" ? t("A QSY is under way already.")
      : refused === "cannot_move" ? t("This session cannot QSY now.") : detail(result),
  });
}

function moveEvent(kind, data) {
  const { id, peer } = data;
  const told = state.moves.get(id);
  const there = told && told.hz ? khz(told.hz) : t("the other frequency");
  const failed = t("The QSY to {there} didn't work.", { there }) + " ";
  const texts = {
    qsy_moved: (told && told.hz ? t("You are both on {there} now.", { there }) : t("You are both on the new frequency now.")) + tuneAgain(told),
    qsy_no_answer: t("{peer} did not answer. You are both where you were.", { peer }),
    qsy_not_committed: t("{peer} did not answer. You are where you were.", { peer }),
    qsy_rejected: t("{peer} does not go to {there}. You are both where you were.", { peer, there }),
    qsy_unanswered: t("{peer} asked for a QSY and got no answer. You are both where you were.", { peer }),
    qsy_too_late: t("{peer} no longer waited for your answer. You are both where you were.", { peer }),
    qsy_no_commit: t("The QSY did not start. You are both where you were."),
    qsy_refused: t("Close the other sessions first."),
    qsy_retune_failed: failed + t("Going back…"),
    qsy_rendezvous_failed: failed + t("Going back…"),
    qsy_stranded: failed + t("The radio is not where Pyrsos had it, so the station is paused. Choose a frequency to go on."),
  };
  if (kind === "resumed" && told && told.returning) {
    tellMove(id, { returning: false, again: !!told.hz, text: failed + t("You are both back.") });
  } else if (kind === "closed" || kind === "cancelled") {
    state.moves.delete(id);
  } else if (texts[kind]) {
    const returning = kind === "qsy_retune_failed" || kind === "qsy_rendezvous_failed";
    const again = !!(told && told.hz) && !returning && kind !== "qsy_moved" && kind !== "qsy_stranded";
    tellMove(id, { text: texts[kind], returning, again, under_way: returning });
  }
}

function openMove() {
  $("moveform").hidden = false;
  $("movebutton").hidden = true;
  $("movekhz").focus();
}

function submitMove(event, session, input) {
  event.preventDefault();
  if (session) askToMove(session, Math.round(Number(input.value) * 1000));
}

function calling(session) {
  return session.state === "request_sent" && !session.responder;
}

// The operator has sent this try of the call although the channel is busy.
function goesAnyway(session) {
  return !!session.call && state.sentAnyway === session.id + ":" + session.call.try;
}

// What a call does now, and what comes next (decision 0140).
function callText(session) {
  const call = session.call;
  if (!call) return "";
  const which = { n: call.try, of: call.tries };
  if (state.blocked) return t("Transmitting is stopped: see Status.");
  if (state.noModem) return t("The modem is unavailable: see Status.");
  if (state.still) return t("The station is paused.");
  if (state.transmitting) return t("Transmitting, try {n} of {of}.", which);
  if (call.waits && goesAnyway(session)) return t("The call goes out in a moment.");
  if (state.channelBusy) return t("The channel is busy: try {n} of {of} waits.", which);
  if (call.waits || !call.left_s) return t("Listening before the call, try {n} of {of}.", which);
  const left = { seconds: call.left_s };
  return t("Listening for an answer.") + " " + (call.try < call.tries ? t("Next try in {seconds} s.", left) : t("Gives up in {seconds} s.", left));
}

// While a call waits, the page asks every second how it goes, and whether the channel is
// busy, so that the operator can send it anyway (decision 0130).
function watchChannel() {
  if (state.channelTimer !== null || !state.sessions.some(calling)) return;
  state.channelTimer = setTimeout(async () => {
    state.channelTimer = null;
    const result = await api("GET", "/api/v1/status").catch(() => null);
    if (result && result.status !== 200) return; // signed out
    state.channelBusy = !!result && result.data.channel_busy;
    state.blocked = !!result && result.data.transmit !== "ok";
    state.noModem = !!result && !!result.data.modem_unavailable;
    state.still = !!result && (result.data.paused || result.data.paused_by_operator);
    state.transmitting = !!result && result.data.transmitting;
    const now = await api("GET", "/api/v1/sessions").catch(() => null);
    for (const s of (now && now.data) || []) {
      const shown = state.sessions.find((known) => known.id === s.id);
      if (shown) shown.call = s.call; // its state follows with the events
    }
    renderPeerState();
    renderAppLink();
    watchChannel();
  }, 1000);
}

// ------------------------------------ calls from other stations (decision 0139)

function renderTitle() {
  const caller = state.sessions.find((s) => s.state === "request_received");
  const mover = state.sessions.find(asksToMove);
  document.title = caller ? t("{peer} is calling", { peer: caller.peer })
    : mover ? t("{peer} asks for a QSY", { peer: mover.peer }) : state.title;
}

function asksToMove(session) {
  return !!session.asked_hz && session.asked_hz.length > 0;
}

function renderCalls() {
  const waiting = state.sessions.filter((s) => s.state === "request_received");
  const movers = state.sessions.filter(asksToMove);
  const list = $("calls");
  // An unchanged list is left alone, so that a screen reader says a call once.
  const shown = [state.role, ...waiting.map((s) => s.id), ...movers.map((s) => s.id + ":" + s.asked_hz)].join();
  if (list.dataset.shown !== shown) {
    list.dataset.shown = shown;
    list.replaceChildren(...waiting.map(callRow), ...movers.map(moveRow));
  }
  list.hidden = !waiting.length && !movers.length;
  renderTitle();
  const a = state.answering;
  ring(!!a && a.ring && waiting.length > 0);
  $("answering").hidden = !a || state.role !== "operator";
  if (a) {
    $("automatic").checked = a.automatic;
    $("ring").checked = a.ring;
  }
  const missed = a ? a.missed : [];
  $("missedpanel").hidden = !missed.length;
  $("missed").replaceChildren(...missed.map(missedRow));
}

function callRow(session) {
  const say = span("", "say");
  say.append(span(session.peer, "who"), " " + t("is calling"));
  const parts = [say];
  if (state.role === "operator") {
    const accept = button(t("Accept"), (b) => answer(session, b));
    accept.classList.add("accept");
    parts.push(accept, button(t("Decline"), (b) => closeSession(session.id, b)));
  }
  return item(parts);
}

// The peer of a session asks this station to go to another frequency with it (decision
// 0170). It waits about a minute; without an answer both stay where they are.
function moveRow(session) {
  const say = span("", "say");
  const places = session.asked_hz.map(khz).join(", ");
  say.append(span(session.peer, "who"), " " + t("asks for QSY to {place}", { place: places }));
  const parts = [say];
  if (state.role === "operator") {
    const one = session.asked_hz.length === 1;
    for (const hz of session.asked_hz) {
      const go = button(one ? t("Go") : t("Go to {place}", { place: khz(hz) }), (b) => answerMove(session, hz, b));
      go.classList.add("accept");
      parts.push(go);
    }
    parts.push(button(t("Stay"), (b) => answerMove(session, null, b)));
  }
  return item(parts);
}

async function answerMove(session, hz, b) {
  b.disabled = true;
  const url = "/api/v1/sessions/" + session.id + "/move-answer";
  const result = await api("POST", url, { frequency_hz: hz }).catch(() => null);
  if (result && result.status === 202) {
    if (hz) tellMove(session.id, { hz, from: state.place, under_way: true, text: t("Going to {place} with {peer}…", { place: khz(hz), peer: session.peer }) });
  } else {
    b.disabled = false;
    const why = !result ? t("The gateway did not answer.") : result.data.detail === "paused"
      ? t("The station is paused. Let it go on first, then answer.")
      : result.data.detail === "not_asked" ? t("The other station no longer asks for the QSY.") : detail(result);
    alert(why);
  }
  await loadSessions();
}

async function loadMoves() {
  const result = state.modem ? await api("GET", "/api/v1/moves").catch(() => null) : null;
  const there = !!result && result.status === 200 && result.data.available;
  $("moving").hidden = !there;
  $("movesbyitself").checked = there && result.data.by_itself;
}

async function chooseMoves() {
  const result = await api("POST", "/api/v1/moves", { by_itself: $("movesbyitself").checked }).catch(() => null);
  $("stationerror").textContent = result && result.status === 200 ? "" : result ? detail(result) : t("The gateway did not answer.");
  await loadMoves();
}

function missedRow(call) {
  const text = document.createElement("div");
  text.className = "grow";
  const times = call.calls > 1 ? t("{n} calls", { n: call.calls }) : "";
  const at = call.time ? new Date(call.time * 1000).toISOString().slice(0, 10) + " " + when(call.time) : "";
  const last = at && times ? t("last {when}", { when: at }) : at;
  text.append(span(call.peer, "who"), span([times, last].filter(Boolean).join(", "), "what"));
  const parts = [text];
  if (state.role === "operator") {
    parts.push(button(t("Call"), () => connect(call.peer)));
    const dismiss = button("×", async (b) => {
      b.disabled = true;
      await api("DELETE", "/api/v1/calls/missed/" + call.peer);
      await loadSessions();
    });
    dismiss.title = t("Take {peer} off the list", { peer: call.peer });
    dismiss.setAttribute("aria-label", dismiss.title);
    parts.push(dismiss);
  }
  return item(parts);
}

// What became of a call of this station's own.
function callEvent(kind, data) {
  if (kind === "rejected") state.ended.set(data.peer, t("The call was declined, or nobody answered."));
  else if (kind === "failed") state.ended.set(data.peer, t("No answer from the station."));
  else if (kind === "connected" || kind === "cancelled") state.ended.delete(data.peer);
}

async function answer(session, b) {
  b.disabled = true;
  const result = await api("POST", "/api/v1/sessions/" + session.id + "/accept").catch(() => null);
  if (result && result.status === 202) {
    openPeer(session.peer);
  } else {
    b.disabled = false;
    const why = !result ? t("The gateway did not answer.") : result.data.detail === "paused"
      ? t("The station is paused. Let it go on first, then accept the call.")
      : result.data.detail === "not_waiting" ? t("The call is over.") : detail(result);
    alert(why);
  }
  await loadSessions();
}

async function chooseAnswering(what) {
  const result = await api("POST", "/api/v1/calls", what).catch(() => null);
  $("answeringerror").textContent = result && result.status === 200 ? "" : result ? detail(result) : t("The gateway did not answer.");
  await loadSessions();
}

// Two short tones every three seconds while a call waits. A browser plays them only on
// a page that was clicked or typed on since it was loaded.
function ring(on) {
  if (!on) {
    clearInterval(state.ringing);
    state.ringing = null;
  } else if (state.ringing === null) {
    tones();
    state.ringing = setInterval(tones, 3000);
  }
}

function tones() {
  state.sound = state.sound || new AudioContext();
  if (state.sound.state === "suspended") state.sound.resume();
  for (const [hz, after] of [[660, 0], [880, 0.2]]) {
    const at = state.sound.currentTime + after;
    const tone = state.sound.createOscillator(), level = state.sound.createGain();
    tone.frequency.value = hz;
    level.gain.setValueAtTime(0.15, at);
    level.gain.exponentialRampToValueAtTime(0.001, at + 0.18);
    tone.connect(level).connect(state.sound.destination);
    tone.start(at);
    tone.stop(at + 0.2);
  }
}

async function sendAnyway() {
  const session = sessionWith(state.peer);
  if (!session) return;
  $("sendanyway").disabled = true;
  const result = await api("POST", "/api/v1/sessions/" + session.id + "/send-anyway").catch(() => null);
  $("sendanyway").disabled = false;
  $("sendanyway").hidden = true;
  if (result && result.status === 202 && session.call) state.sentAnyway = session.id + ":" + session.call.try;
  $("peerstate").textContent = !result ? t("The gateway did not answer.")
    : result.status === 202 ? t("The call goes out in a moment.")
    : result.data.detail === "not_calling" ? t("The call is over.")
    : result.data.detail === "paused" ? t("The station is paused.")
    : result.data.detail === "inhibited" ? t("Transmitting is stopped: see Status.") : detail(result);
}

function when(seconds) {
  if (!seconds) return "";
  return new Date(seconds * 1000).toISOString().slice(11, 16) + " UTC";
}

function renderThread() {
  const list = $("msgs");
  list.replaceChildren();
  const composing = state.peer !== null || !$("to").hidden;
  $("compose").hidden = state.role === "viewer" || !state.modem || !composing;
  $("start").hidden = state.peer !== null || !$("to").hidden || state.role === "viewer" || !state.modem;
  $("peer").classList.toggle("plain", !state.peer);
  if (!state.peer) {
    $("peer").textContent = $("to").hidden ? t("Choose a conversation") : t("New message");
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
      status = span(t("Received {when}", { when: when(m.arrived || m.created) }), "st");
    } else {
      let label = STATES[m.state] || m.state;
      if (m.state === "failed" && m.reason) label += " (" + said(m.reason) + ")";
      const waiting = m.state === "queued" || m.state === "pending_retry";
      const session = sessionWith(state.peer);
      if (waiting && !(session && session.state === "connected")) label = t("{state}, waiting for a session", { state: label });
      status = span(label + (m.created ? " · " + when(m.created) : ""), "st " + m.state);
    }
    li.append(text, status);
    list.append(li);
  }
  $("nomsgs").hidden = msgs.length > 0;
  list.scrollTop = list.scrollHeight;
}

// ------------------------------------------------------------------ actions

// Whether the station calls now.
async function connect(peer) {
  state.ended.delete(peer);
  const result = await api("POST", "/api/v1/sessions", { peer });
  if (result.status >= 300) {
    alert(detail(result));
    return false;
  }
  // Connecting to a station is the start of talking to it (decision 0062).
  state.called = peer;
  if (state.role !== "viewer") openPeer(peer);
  await loadSessions();
  return true;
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
  if (!state.draftKey) state.draftKey = newKey();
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
      $("senderror").textContent = t("The gateway cannot use its store just now. Send again later: it will not be sent twice.");
    } else {
      $("senderror").textContent = detail(result);
      if (result.status !== 429) state.draftKey = null; // refused: a new attempt is a new message
    }
  } catch (e) {
    if (e.message !== "unauthorised") {
      $("senderror").textContent = t("Not sure it reached the gateway. Send again: it will not be sent twice.");
    }
  } finally {
    submit.disabled = false;
  }
}

async function connectFromForm(event, input) {
  event.preventDefault();
  const peer = input.value.trim().toUpperCase();
  if (!peer) return;
  input.value = "";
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

// -------------------------------------------------------------------- setup
//
// Setup asks only what the gateway cannot find: which radio, where its USB
// identity does not say, and the callsign (decision 0094). One radio found is
// chosen already; a USB serial adapter asks which radio is behind it; with none
// found, the page says so. "My radio isn't listed" opens the port and the model
// by hand. "Set up" tests the radio, finding its CAT rate, saves the station file
// and starts the station, listing each step once it is done. The gateway checks
// every choice and refuses to open the port before the statements it needs; the
// page only collects them. What the gateway chooses itself is under Advanced.

const setup = {
  radios: [],
  cards: [],
  profiles: {}, // by ID
  options: { ptt_methods: [], serial_speeds: [] },
  models: [], // what "Which radio?" lists: suggestions, then a search's matches
  manual: false, // "My radio isn't listed"
  view: null, // the gateway's answer to the choices as they are now
  report: null, // the last connection test that passed, for the PTT test
  rate: null, // the CAT rate the gateway found the radio at
  timer: null,
  searchTimer: null,
};

const SETUP_ERRORS = {
  setup_local_only: t("Setup works only from the station itself, or through an SSH tunnel to it."),
  setup_finished: t("The station file is saved; setup is over."),
  radio_busy: t("The radio is busy with another test. Wait for it to end."),
};

function setupDetail(result) {
  const d = result.data && result.data.detail;
  if (typeof d === "string" && SETUP_ERRORS[d]) return SETUP_ERRORS[d];
  if (d && d.error === "confirmations_required") return t("Tick the statement above first.");
  if (Array.isArray(d)) return t("Some values are missing or not valid.");
  return detail(result);
}

function hideAll() {
  hideApps();
  $("language").disabled = false;
  for (const id of ["login", "app", "nothere", "setup", "ended"]) $(id).hidden = true;
  for (const id of ["signout", "helpbutton", "statusbutton", "stopbutton", "transmit", "stream"]) $(id).hidden = true;
}

// Setup is open to the user at the gateway's own computer alone (decision 0163).
function showNotHere() {
  hideAll();
  named("Pyrsos gateway setup", "", false);
  $("nothere").hidden = false;
}

function options(select, items, chosen) {
  select.replaceChildren(
    ...items.map(([value, text]) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      option.selected = value === chosen;
      return option;
    }),
  );
}

function listInto(id, lines, className) {
  $(id).replaceChildren(
    ...lines.map((line) => {
      const item = document.createElement("li");
      item.textContent = line;
      if (className) item.className = className;
      return item;
    }),
  );
}

async function showSetup() {
  const [opts, profiles] = await Promise.all([
    api("GET", "/api/v1/setup/options"),
    api("GET", "/api/v1/setup/profiles"),
  ]).catch(() => [null, null]);
  if (!opts || opts.status !== 200) {
    if (opts) showNotHere();
    return;
  }
  hideAll();
  named("Pyrsos gateway setup", "", false);
  $("setup").hidden = false;
  setup.options = opts.data;
  $("setupend").hidden = !opts.data.can_end;
  setup.profiles = {};
  for (const p of profiles.status === 200 ? profiles.data : []) setup.profiles[p.id] = p;
  options($("ptt"), setup.options.ptt_methods.map((m) => [m, m.toUpperCase()]), "cat");
  options($("rate"), [["", t("Found by the gateway")], ...setup.options.serial_speeds.map((r) => [String(r), r + " bps"])], "");
  await loadRadios();
  $("callsign").focus();
}

async function loadRadios() {
  const result = await api("GET", "/api/v1/setup/radios").catch(() => null);
  setup.radios = result && result.status === 200 ? result.data.radios : [];
  setup.cards = result && result.status === 200 ? result.data.cards : [];
  options($("card"), [["", t("None for now")], ...setup.cards.map((c) => [c.id, cardName(c) + " (" + c.id + ")"])], "");
  renderRadios();
}

// A radio as the list names it: the model where its USB identity names it, the
// adapter's product otherwise; its USB position and device tell two apart.
function radioName(r) {
  const profile = r.identified ? setup.profiles[r.profiles[0]] : null;
  const where = "USB " + r.usb_path + (r.ports.length ? ", " + r.ports[0].device : "");
  return (profile ? profile.name : r.product) + " (" + where + ")";
}

function renderRadios() {
  const found = setup.radios.length > 0;
  options($("radio"), setup.radios.map((r) => [r.usb_path, radioName(r)]), found ? setup.radios[0].usb_path : "");
  const ports = setup.radios.flatMap((r) => r.ports.map((p) => [p.id, p.device + " (" + r.product + ")"]));
  options($("port"), [...ports, ["", t("Another device: type its path")]], ports.length ? ports[0][0] : "");
  $("radio").hidden = setup.manual || !found;
  $("noradio").hidden = setup.manual || found;
  $("manual").hidden = !setup.manual;
  $("radiolabel").textContent = setup.manual ? t("Serial port") : t("Radio");
  $("radiolabel").htmlFor = setup.manual ? "port" : "radio";
  $("notlisted").hidden = setup.manual && !found;
  $("notlisted").textContent = setup.manual ? t("Use a radio the gateway found") : t("My radio isn't listed");
  radioChanged();
}

function notListed() {
  setup.manual = !setup.manual;
  renderRadios();
}

// The radio found on USB that the choice points at: the one chosen, or by hand,
// the one whose port was chosen; none for a device typed in.
function chosenRadio() {
  if (setup.manual) return setup.radios.find((r) => r.ports.some((p) => p.id === $("port").value)) || null;
  return setup.radios.find((r) => r.usb_path === $("radio").value) || null;
}

function chosenPort() {
  if (!setup.manual) return $("radioport").value;
  return $("port").value || $("device").value.trim();
}

function identified() {
  const radio = chosenRadio();
  return !setup.manual && !!radio && radio.identified;
}

function radioChanged() {
  const radio = chosenRadio();
  const ports = !setup.manual && radio ? radio.ports : [];
  options($("radioport"), ports.map((p) => [p.id, p.stable ? p.device : t("{device} (its name may change)", { device: p.device })]), ports.length ? ports[0].id : "");
  $("radioport").hidden = $("radioportlabel").hidden = ports.length < 2;
  $("device").hidden = !setup.manual || $("port").value !== "";
  $("modelpick").hidden = identified() || (!setup.manual && !radio);
  // The radios its USB identity suggests come first, before any search.
  setup.models = (radio ? radio.profiles : []).map((id) => {
    const p = setup.profiles[id];
    return { number: p.hamlib_model, label: p.name, profiles: [id] };
  });
  $("searchtext").value = "";
  renderModels("");
  $("card").value = radio && radio.audio ? radio.audio : "";
  modelChanged();
}

function renderModels(count) {
  options($("found"), setup.models.map((m, i) => [String(i), m.label]), setup.models.length === 1 ? "0" : "");
  $("found").size = Math.min(Math.max(setup.models.length, 2), 5);
  $("foundcount").textContent = count;
}

function chosenModel() {
  return $("found").value === "" ? null : setup.models[Number($("found").value)];
}

function chosenProfile() {
  const radio = chosenRadio();
  if (identified()) return setup.profiles[radio.profiles[0]];
  const model = chosenModel();
  return model && model.profiles.length ? setup.profiles[model.profiles[0]] : null;
}

function modelChanged() {
  const profile = chosenProfile();
  $("ptt").value = profile ? profile.ptt : "cat";
  changed();
}

async function search() {
  const text = $("searchtext").value.trim();
  if (!text) return;
  const result = await api("GET", "/api/v1/setup/models?q=" + encodeURIComponent(text));
  if (text !== $("searchtext").value.trim()) return; // typed on since
  setup.models = result.status === 200 ? result.data.models : [];
  renderModels(
    result.status !== 200 ? setupDetail(result)
    : !setup.models.length ? t("No radio matches.")
    : result.data.matches > setup.models.length ? t("{n} match; the first {shown} are shown.", { n: result.data.matches, shown: setup.models.length })
    : "",
  );
  modelChanged();
}

function searchSoon() {
  clearTimeout(setup.searchTimer);
  setup.searchTimer = setTimeout(search, 300);
}

// Every choice at once, as the setup endpoints take them. The gateway checks
// them; this only collects them. The CAT rate is the one chosen under Advanced,
// else the one the gateway found; with neither, the gateway finds it.
function collect(extra) {
  const radio = chosenRadio();
  const body = {
    device: chosenPort(),
    callsign: $("callsign").value.trim(),
    locator: $("setuplocator").value.trim(),
    ptt: $("ptt").value,
    confirmations: {},
  };
  if (radio) body.usb_path = radio.usb_path;
  const profile = chosenProfile();
  const model = chosenModel();
  if (profile) body.profile = profile.id;
  else if (model) body.hamlib_model = model.number;
  const rate = $("rate").value ? Number($("rate").value) : setup.rate;
  if (rate) body.serial_speed = rate;
  if ($("card").value) body.audio = $("card").value;
  for (const box of $("statements").querySelectorAll("input[data-key]")) {
    body.confirmations[box.dataset.key] = box.checked;
  }
  return { ...body, ...(extra || {}) };
}

// The button gives way to the checklist, and another language would load the page anew.
function settingUp(on) {
  $("setupbutton").hidden = $("language").disabled = on;
}

function clearOutcome() {
  $("setuperror").textContent = "";
  listInto("progress", []);
  settingUp(false);
}

// A change to any choice: the gateway is asked again, a little later, for the
// statements, the file and the checklist; a test run before no longer counts.
function changed() {
  setup.report = null;
  setup.rate = null;
  pttFrequency();
  clearOutcome();
  clearTimeout(setup.timer);
  setup.timer = setTimeout(() => {
    if ($("callsign").value.trim()) refresh(); // a check needs every choice
  }, 300);
}

// The gateway's answer to the choices as they are now. Its errors are shown
// by "Set up".
async function refresh() {
  const result = await api("POST", "/api/v1/setup/check", collect()).catch(() => null);
  if (result && result.status === 200) show(result.data);
  return result;
}

function statement(c, checked, onChange) {
  const label = document.createElement("label");
  label.className = "check";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.dataset.key = c.key;
  input.checked = checked;
  input.addEventListener("change", onChange);
  const text = document.createElement("span");
  const why = document.createElement("small");
  why.textContent = said(c.why);
  text.append(said(c.statement), why);
  label.append(input, text);
  return label;
}

function show(view) {
  setup.view = view;
  const ticked = {};
  for (const box of $("statements").querySelectorAll("input[data-key]")) ticked[box.dataset.key] = box.checked;
  $("statements").replaceChildren(...view.confirmations.map((c) => statement(c, !!ticked[c.key], refreshFile)));
  listInto("checklist", view.checklist.map(said));
  $("onradio").hidden = !view.checklist.length;
  listInto("notes", view.notes.map(said));
  $("pttnote").textContent = said(view.ptt_confirmation.why);
  $("dummyloadtext").textContent = said(view.ptt_confirmation.statement);
  $("file").textContent = view.file;
}

// A statement or a found rate can change the file.
async function refreshFile() {
  const result = await api("POST", "/api/v1/setup/check", collect()).catch(() => null);
  if (result && result.status === 200) $("file").textContent = result.data.file;
}

function step(text) {
  const item = document.createElement("li");
  item.textContent = text;
  $("progress").append(item);
  return item;
}

function done(item, text, className) {
  item.textContent = text;
  item.className = className;
}

// What must be in place before anything opens the port; an error, or null.
async function ready() {
  if (!setup.manual && !setup.radios.length) return t("No radio found. Check the USB cable and that the radio is on.");
  if (setup.manual && !chosenPort()) return t("Choose the serial port, or type its path.");
  if (!$("modelpick").hidden && !chosenModel()) return t("Choose which radio it is.");
  const checked = await refresh();
  if (!checked || checked.status !== 200) return checked ? setupDetail(checked) : t("The gateway did not answer.");
  const given = collect().confirmations;
  if (setup.view.confirmations.some((c) => !given[c.key])) return t("Tick the statement above first.");
  return null;
}

async function setUp(event) {
  event.preventDefault();
  clearTimeout(setup.timer);
  clearOutcome();
  const problem = await ready();
  if (problem) {
    $("setuperror").textContent = problem;
    return;
  }
  // The button gives way to the checklist; it comes back if a step fails.
  settingUp(true);
  const cat = step(t("Finding the radio on CAT; its rate can take a minute..."));
  const result = await api("POST", "/api/v1/setup/connection-test", collect()).catch(() => null);
  if (!result || result.status !== 200) {
    done(cat, result ? setupDetail(result) : t("The gateway did not answer."), "bad");
    settingUp(false);
    return;
  }
  const r = result.data;
  if (!r.ok) {
    done(cat, t("Radio does not answer on CAT"), "bad");
    cat.title = r.lines.join("; ");
    const more = setup.view.checklist.length ? " " + t("The radio's instructions are under Advanced.") : "";
    $("setuperror").textContent = said(r.hint) + more;
    settingUp(false);
    return;
  }
  setup.report = r;
  setup.rate = r.serial_speed;
  pttFrequency();
  done(cat, r.serial_speed ? t("Radio answers on CAT ({rate} bps)", { rate: r.serial_speed }) : t("Radio answers on CAT"), "ok");
  await refreshFile(); // with the rate found: the file the save writes
  if (!(await saveAndStart())) settingUp(false);
}

// ALSA's name for a USB card is often only "Device".
function cardName(card) {
  return card.product || card.name;
}

// The PTT method and the sound card as they will be saved. A card paired
// through a shared USB hub is a match only where it is the one the radio's
// profile names; otherwise the page says to check it.
function chosenLines(body) {
  const radio = chosenRadio();
  const profile = chosenProfile();
  step(t("PTT method selected ({method})", { method: body.ptt.toUpperCase() })).className = "ok";
  const card = setup.cards.find((c) => c.id === body.audio);
  const named = !!(card && profile && profile.audio_name && card.product === profile.audio_name);
  if (!card) step(t("No matching USB audio device found: choose one under Advanced")).className = "warn";
  else if (!radio || radio.audio !== card.id) step(t("Sound card selected ({card}, set under Advanced)", { card: cardName(card) })).className = "ok";
  else if (radio.audio_note && !named) step(t("Sound card {card} shares a USB hub with the radio: check it under Advanced", { card: cardName(card) })).className = "warn";
  else step(t("Matching USB audio device found ({card})", { card: cardName(card) })).className = "ok";
  if (card && setup.view && !setup.view.modem) step(t("No modem yet: see the notes under Advanced")).className = "warn";
}

// Saves and starts; true once the station runs.
async function saveAndStart() {
  const body = collect();
  chosenLines(body);
  const saving = step(t("Saving the station..."));
  const result = await api("POST", "/api/v1/setup/save", body).catch(() => null);
  if (!result || result.status !== 200) {
    const r = (result && result.data) || {};
    if (r.started === false) {
      done(saving, t("Station saved ({file})", { file: r.station_file }), "ok");
      $("setuperror").textContent =
        t("The gateway did not start from it: {why}", { why: r.detail }) +
        " " + t("It has stopped. Correct or remove the file, and start the gateway again.");
    } else {
      done(saving, result ? setupDetail(result) : t("The gateway did not answer."), "bad");
    }
    return false;
  }
  done(saving, t("Station saved ({file})", { file: result.data.station_file }), "ok");
  const running = step(t("Starting..."));
  if (!(await untilStation())) {
    done(running, t("The station did not answer. Reload this page."), "bad");
    return false;
  }
  done(running, t("Station running"), "ok");
  state.mode = "station";
  const modem = !!(setup.view && setup.view.modem);
  if (modem) await modemLines();
  await read();
  hideAll();
  await start();
  return true;
}

// The checklist stays until the operator goes on to the station.
async function read() {
  const goOn = $("goon");
  goOn.hidden = false;
  goOn.focus();
  await new Promise((resolve) => goOn.addEventListener("click", resolve, { once: true }));
  goOn.hidden = true;
}

// The modem as the running station has it, once the sound card is open or
// ``SETTLE_MS`` are over. Its levels follow: the receive level is found where the
// station works, and it has no band yet (decision 0134).
const SETTLE_MS = 40000;
async function modemLines() {
  const until = Date.now() + SETTLE_MS;
  const modem = step(t("Starting the modem..."));
  while (Date.now() < until) {
    const levels = await readLevels();
    if (levels && levels.open) {
      done(modem, t("Modem ready"), "ok");
      step(t("The receive level is set once you choose a band")).className = "ok";
      if (!levels.transmit_checked) step(t("The transmit level starts low: check it under Status")).className = "ok";
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  const status = await api("GET", "/api/v1/status").catch(() => null);
  const why = status && status.data && status.data.modem_unavailable;
  done(modem, why ? t("Modem not ready: {why}", { why: said(why) }) : t("Modem not ready"), "warn");
}

async function saveAnyway() {
  clearOutcome();
  const problem = await ready();
  if (problem) {
    $("setuperror").textContent = problem;
    return;
  }
  settingUp(true);
  $("saveanyway").disabled = true;
  try {
    if (!(await saveAndStart())) settingUp(false);
  } finally {
    $("saveanyway").disabled = false;
  }
}

// The setup server stops and the gateway's starts on the same port.
async function untilStation() {
  for (let tries = 0; tries < 120; tries++) {
    const result = await api("GET", "/api/v1/status").catch(() => null);
    if (result && result.status === 200) return true;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  return false;
}

// The PTT test, under Advanced: it needs the frequency the radio is on, which a
// connection test reads, and the operator's confirmation of it.
function pttFrequency() {
  const report = setup.report;
  $("frequencyok").checked = false;
  $("frequencyok").disabled = $("pttbutton").disabled = !report;
  $("frequencytext").textContent = report
    ? t("Transmit on {mhz} MHz into the dummy load for {seconds} s", { mhz: (report.frequency_hz / 1e6).toFixed(6), seconds: $("seconds").value })
    : t("Read the radio's frequency first.");
}

async function readFrequency() {
  const problem = await ready();
  if (problem) {
    listInto("pttresult", [problem], "bad");
    return;
  }
  const result = await api("POST", "/api/v1/setup/connection-test", collect());
  if (result.status !== 200 || !result.data.ok) {
    listInto("pttresult", [result.status === 200 ? result.data.lines.join("; ") : setupDetail(result)], "bad");
    return;
  }
  setup.report = result.data;
  setup.rate = result.data.serial_speed;
  listInto("pttresult", []);
  pttFrequency();
  refreshFile();
}

async function pttTest() {
  if (!$("frequencyok").checked) {
    listInto("pttresult", [t("Tick that the radio may transmit on its frequency first.")], "bad");
    return;
  }
  const body = collect({ seconds: Number($("seconds").value), frequency_hz: setup.report.frequency_hz });
  body.confirmations[setup.view.ptt_confirmation.key] = $("dummyload").checked;
  $("pttbutton").disabled = true;
  listInto("pttresult", [t("The radio transmits now: watch its transmit indicator.")]);
  try {
    const result = await api("POST", "/api/v1/setup/ptt-test", body);
    if (result.status !== 200) {
      listInto("pttresult", [setupDetail(result)], "bad");
      return;
    }
    listInto("pttresult", result.data.lines, result.data.released ? "ok" : "bad");
  } finally {
    $("pttbutton").disabled = false;
  }
}

// Whether the gateway is in setup mode: it then answers "setup_mode" to anything
// but setup, before it looks at a token.
async function begin() {
  const probe = await fetch("/api/v1/status", { cache: "no-store" }).catch(() => null);
  let reason = null;
  if (probe && probe.status === 503) reason = ((await probe.json().catch(() => null)) || {}).detail;
  if (reason === "setup_mode") {
    state.mode = "setup";
    if (await signInHere()) showSetup();
    else showNotHere();
    return;
  }
  if (token() || await signInHere()) start();
  else showLogin("");
}

// --------------------------------------------------------------------- wire

document.addEventListener("DOMContentLoaded", () => {
  showLanguage();
  helpMenu();
  $("loginform").addEventListener("submit", (event) => {
    event.preventDefault();
    const given = $("token").value.trim();
    sessionStorage.setItem(TOKEN_KEY, given);
    if ($("staysignedin").checked) onDevice((kept) => kept.setItem(TOKEN_KEY, given));
    $("token").value = "";
    start();
  });
  $("signout").addEventListener("click", () => signOut(""));
  $("compose").addEventListener("submit", send);
  $("connectform").addEventListener("submit", (event) => connectFromForm(event, $("connectpeer")));
  $("newmsg").addEventListener("click", newMessage);
  $("helpbutton").addEventListener("click", showHelp);
  $("helpback").addEventListener("click", () => $("help").classList.remove("reading"));
  $("statusbutton").addEventListener("click", () => {
    $("statusresult").textContent = "";
    showStatus();
    loadNewer(); // another device may have changed the choice
  });
  $("stopbutton").addEventListener("click", stopTransmitting);
  $("recoverbutton").addEventListener("click", recoverTransmit);
  $("untestedbutton").addEventListener("click", askUntested);
  $("untestedyes").addEventListener("click", allowUntested);
  $("untestedno").addEventListener("click", () => $("untested").close());
  $("endpyrsos").addEventListener("click", endPyrsos);
  $("setupend").addEventListener("click", endPyrsos);
  $("cardbutton").addEventListener("click", useCard);
  $("band").addEventListener("change", chooseBand);
  $("tunebutton").addEventListener("click", tune);
  $("usebutton").addEventListener("click", () => useFrequency({}));
  $("customform").addEventListener("submit", setCustom);
  $("customkhz").addEventListener("input", () => { state.typed = true; });
  $("backbutton").addEventListener("click", goBack);
  $("endbutton").addEventListener("click", () => useFrequency(state.asked, true));
  $("pausebutton").addEventListener("click", pauseOrContinue);
  $("sendanyway").addEventListener("click", sendAnyway);
  $("automatic").addEventListener("change", () => chooseAnswering({ automatic: $("automatic").checked }));
  $("beacons").addEventListener("change", chooseBeacons);
  $("movesbyitself").addEventListener("change", chooseMoves);
  $("locator").addEventListener("change", () => {
    $("placetext").textContent = PLACE_USE;
    sayPlace();
  });
  // A browser gives a position only over https or on the gateway's own computer.
  const finds = window.isSecureContext && "geolocation" in navigator;
  $("findplace").hidden = $("setupfind").hidden = !finds;
  for (const id of ["callprefix", "callsuffix"]) $(id).addEventListener("input", showNewCallsign);
  $("callbutton").addEventListener("click", useCallsign);
  $("findplace").addEventListener("click", () => findPlace($("locator"), $("placetext"), sayPlace));
  $("setupfind").addEventListener("click", () => findPlace($("setuplocator"), $("setupplacetext"), changed));
  $("ring").addEventListener("change", () => {
    if ($("ring").checked) tones(); // what it will sound like
    chooseAnswering({ ring: $("ring").checked });
  });
  $("movebutton").addEventListener("click", openMove);
  $("moveform").addEventListener("submit", (event) => submitMove(event, sessionWith(state.peer), $("movekhz")));
  $("movecancel").addEventListener("click", () => { $("moveform").hidden = true; renderMove(); });
  $("statusadvanced").addEventListener("toggle", watchLevels);
  $("stationstab").addEventListener("click", () => chooseAdvanced("station"));
  $("levelstab").addEventListener("click", () => chooseAdvanced("level"));
  $("newerbutton").addEventListener("click", lookForNewer);
  $("newerdaily").addEventListener("change", lookDaily);
  $("newerpill").addEventListener("click", showStatus);
  $("mapstab").addEventListener("click", () => chooseMaps());
  $("maplook").addEventListener("click", () => changeMaps("POST", "", { locator: $("mapplace").value.trim(), km: Number($("mapsize").value) }));
  $("mapget").addEventListener("click", () => changeMaps("POST", "/agree"));
  $("mapend").addEventListener("click", () => changeMaps("POST", "/end"));
  $("devicestab").addEventListener("click", () => chooseAdvanced("device"));
  $("deviceform").addEventListener("submit", addDevice);
  $("network").addEventListener("change", openNetwork);
  $("devicecopy").addEventListener("click", copyToken);
  $("status").addEventListener("close", hideDeviceToken);
  $("receive").addEventListener("input", () => levelMoved("receive", "receivetext"));
  $("receive").addEventListener("change", () => setLevel("receive", Number($("receive").value)));
  $("receiveauto").addEventListener("change", () => setLevel("receive", $("receiveauto").checked ? "auto" : Number($("receive").value)));
  $("transmitlevel").addEventListener("input", () => levelMoved("transmitlevel", "transmittext"));
  $("transmitlevel").addEventListener("change", () => setLevel("transmit", Number($("transmitlevel").value)));
  $("checkbutton").addEventListener("click", openCheck);
  $("checkload").addEventListener("change", () => { $("checkstart").disabled = !$("checkload").checked; });
  $("checkstart").addEventListener("click", () => checkStep($("checkstart").dataset.answer || undefined));
  $("powerok").addEventListener("click", answerPower);
  $("power").addEventListener("keydown", (e) => { if (e.key === "Enter") answerPower(); });
  $("powernone").addEventListener("click", () => checkStep(0));
  $("checkstop").addEventListener("click", stopTransmitting);
  for (const id of ["checkclose", "checkend"]) $(id).addEventListener("click", () => $("check").close());
  $("statusclose").addEventListener("click", () => $("status").close());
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
  setInterval(() => {
    if (signedIn()) loadNewer(); // the gateway looks once a day, if it may
  }, 3600000);
  $("setupform").addEventListener("submit", setUp);
  for (const id of ["radio", "port"]) $(id).addEventListener("change", radioChanged);
  for (const id of ["callsign", "setuplocator", "device", "radioport", "ptt", "rate", "card"]) {
    $(id).addEventListener("input", changed);
  }
  $("found").addEventListener("change", modelChanged);
  $("searchtext").addEventListener("input", searchSoon);
  $("searchtext").addEventListener("keydown", (e) => {
    if (e.key === "Enter") e.preventDefault(); // the search runs as you type
  });
  $("notlisted").addEventListener("click", notListed);
  $("advancedtoggle").addEventListener("click", () => {
    $("advanced").open = !$("advanced").open;
  });
  $("retry").addEventListener("click", loadRadios);
  $("saveanyway").addEventListener("click", saveAnyway);
  $("readfrequency").addEventListener("click", readFrequency);
  $("pttbutton").addEventListener("click", pttTest);
  $("seconds").addEventListener("input", pttFrequency);
  begin();
});
