// SPDX-License-Identifier: AGPL-3.0-or-later
// Apps on the gateway's page (decision 0168). An app is a page of its own in a sandboxed
// frame, and speaks with this page only, by messages. What it may ask is in ASKED below;
// everything else, the token and the transmitter among it, stays on this side.
//
// The app asks {ask, id, ...} and gets {answer: id, ...} or {answer: id, error}. This page
// tells it {tell: "stations" | "record" | "result", ...}. Nothing of an app is shown as HTML.
"use strict";

const ASKS_WAITING = 50; // of one app; what it asks beyond them is refused
const ASK_MS = 50; // between two answers, and between two savings of its settings:
const SAVE_MS = 1000; // an app cannot keep the gateway busy
const IN_SESSION = ["connected", "link_recovery", "qsy"];
const APP_REFUSED = {
  comes_with_the_gateway: t("This app comes with Pyrsos and is updated with it."),
  number_in_use: t("Another app has the same number. Remove that one first."),
  not_registered: t("The number of this app is registered for no app that this version of Pyrsos knows. For an app that is registered, get the newest version."),
  records_waiting: t("The app has new messages that this release may not understand. Open the app first, or discard them."),
  no_such_app: t("The app is not here any more."),
};
const NOT_SENT = {
  status_1: t("The other station does not have this app, or it is off."),
  status_2: t("The other station has another version of this app, or another app with the same number."),
  status_3: t("The other station has no channel free."),
  no_answer: t("The other station did not answer."),
  no_channel_free: t("This station has no channel free."),
  airtime: t("This did not go out completely: it needs more time on the air than the app may use. Allow more, then send it again."),
};

const apps = { list: null, open: null, load: 0, question: null, news: { im: false, apps: false } };

function showArea(area) {
  $("app").hidden = area !== "im";
  $("apps").hidden = area !== "apps";
  $("imtab").setAttribute("aria-pressed", String(area === "im"));
  $("appstab").setAttribute("aria-pressed", String(area === "apps"));
  apps.news[area] = false; // it is being looked at
  renderNews();
}

// A light on the area that has something new while the other one is looked at, and on Apps
// also for as long as an app that is not open has new messages.
function renderNews() {
  const waits = (apps.list || []).some((a) => a.records && !(apps.open && apps.open.id === a.id));
  for (const [id, news] of [["imtab", apps.news.im], ["appstab", apps.news.apps || waits]]) {
    $(id).classList.toggle("news", news);
    $(id).title = news ? t("New messages") : "";
  }
}

function newsIn(area) {
  if (!$(area === "im" ? "app" : "apps").hidden) return;
  apps.news[area] = true;
  renderNews();
}

// Signed out, or in setup: there are no apps.
function hideApps() {
  closeApp();
  apps.list = null;
  apps.news = { im: false, apps: false };
  $("stationbar").hidden = $("areas").hidden = $("apps").hidden = true;
}

// One line under the header: the areas, and the radio's band beside them, which stays
// whatever area is looked at.
function renderStationBar() {
  $("imname").hidden = !$("areas").hidden; // its name is on the tab
  $("stationbar").hidden = $("areas").hidden && $("bandbar").hidden;
}

async function loadApps() {
  const load = ++apps.load;
  const result = state.role === "viewer" ? null : await api("GET", "/api/v1/apps");
  if (load !== apps.load) return;
  apps.list = result && result.status === 200 ? result.data : null; // a gateway without apps
  const operator = state.role === "operator";
  $("areas").hidden = !apps.list || (!operator && !apps.list.length);
  renderStationBar();
  if ($("areas").hidden && !$("apps").hidden) showArea("im");
  $("appadding").hidden = !operator;
  if (!apps.list) return;
  $("noapps").hidden = apps.list.length > 0;
  $("applist").replaceChildren(...apps.list.map((a) => appRow(a, operator)));
  renderNews();
  const open = apps.open;
  const here = open && apps.list.find((a) => a.id === open.id && a.release === open.release);
  if (open && !here) closeApp();
  if (!here) return;
  renderOpen(here);
  if (!open.started) return;
  bringRecords(open); // what an interruption held back
  if (open.left !== here.air_left_s) {
    open.left = here.air_left_s;
    tellApp(open, { tell: "air", left_s: open.left });
  }
}

// The bar of the open app: what holds it up, or what became of what it sent.
function renderOpen(a) {
  const waits = waitsForAir(a);
  $("appstate").textContent = !a.on ? t("Off: it sends and receives nothing.") : waits || apps.open.said;
  $("appmore").hidden = state.role !== "operator" || !a.on || !(waits || apps.open.short);
}

function appRow(a, operator) {
  const text = document.createElement("div");
  text.className = "grow";
  text.append(span(a.name, "who"), span(a.ours ? t("Comes with Pyrsos")
    : [a.release, a.author, a.registered ? t("registered") : t("experimental")].join(" · "), "what"));
  if (a.records) {
    const news = a.nearly_full
      ? t("{n} new {n|message|messages}. Its space is nearly full: open the app, or discard them.", { n: a.records })
      : t("{n} new {n|message|messages}", { n: a.records });
    text.append(span(news, "what wait"));
  }
  const waits = waitsForAir(a);
  if (waits) text.append(span(waits, "what wait"));
  const parts = [text];
  if (operator && waits) parts.push(button(t("Allow more"), () => allowMore(a)));
  if (operator) {
    const label = document.createElement("label");
    label.className = "switch";
    const on = document.createElement("input");
    on.type = "checkbox";
    on.setAttribute("role", "switch");
    on.checked = a.on;
    on.addEventListener("change", () => changeApp("PATCH", a, "", { on: on.checked }));
    label.append(a.on ? t("On") : t("Off"), on);
    parts.push(label);
  }
  parts.push(button(t("Open"), () => openApp(a)));
  if (operator && a.records) {
    parts.push(button(t("Discard"), () => askFirst(
      t("Discard the new messages of {name}, unread?", { name: a.name }), t("Discard"),
      () => changeApp("DELETE", a, "/records"))));
  }
  if (operator && !a.ours) {
    const question = a.records
      ? t("Remove {name} and all its data? It has {n} new {n|message|messages}.", { name: a.name, n: a.records })
      : t("Remove {name} and all its data?", { name: a.name });
    parts.push(button(t("Remove"), () => askFirst(question, t("Remove"),
      () => changeApp("DELETE", a, "?with_records=" + (a.records > 0)))));
  }
  return item(parts);
}

// An app has 5 minutes on the air in any 60; the gateway counts.
function waitsForAir(a) {
  if (a.goes_on_in_s === null) return "";
  return t("It has used its time on the air. It goes on at {time}.", { time: clockTime(Date.now() / 1000 + a.goes_on_in_s) });
}

async function allowMore(a) {
  await changeApp("POST", a, "/more");
}

// ----------------------------------------- the session, from the open app's bar
//
// An app does not call (decision 0168, point 16): the operator does, here as in Pyrsos-IM,
// with the same list. A session serves both.
function renderAppLink() {
  if (!apps.open) return;
  const live = state.sessions.filter((s) => s.state !== "closed" && s.state !== "request_received");
  const up = stationsNow();
  const other = live.find((s) => !up.includes(s.peer));
  const link = $("applink"), operator = state.role === "operator" && state.modem;
  link.classList.toggle("up", up.length > 0);
  link.textContent = up.length ? up.join(", ") : other ? other.peer : t("Connect");
  link.disabled = !operator;
  link.hidden = !operator && !up.length && !other;
  const ended = !live.length && state.called ? state.ended.get(state.called) : "";
  const moved = live.map(moveState).find((parts) => parts.length);
  $("applinktext").replaceChildren(...(other
    ? [sessionLabel(other) + "…" + (calling(other) ? " " + callText(other) : "")] : moved || [ended || ""]));
  if ($("applinks").hidden) return;
  // Those with a session first, then the last heard; what is typed narrows them.
  const typed = $("appconnectpeer").value.trim().toUpperCase();
  const age = (call) => {
    const station = state.stations.find((s) => s.callsign === call);
    return sessionWith(call) ? -1 : station ? station.heard_age_s : Infinity;
  };
  const calls = stationCalls().sort((a, b) => age(a) - age(b));
  const found = calls.filter((call) => call.includes(typed));
  $("appstations").replaceChildren(...found.map((call) => stationRow(call, false)));
  $("noappstations").hidden = calls.length > 0;
  $("appmoveform").hidden = !live.some(mayMove);
}

function showAppLinks(shown) {
  if (shown && $("applinks").hidden) $("appconnectpeer").value = "";
  $("applinks").hidden = !shown;
  $("applink").setAttribute("aria-expanded", String(shown));
  renderAppLink();
}

function askFirst(text, yes, action) {
  apps.question = action;
  $("apperror").textContent = "";
  $("appquestiontext").textContent = text;
  $("appyes").textContent = yes;
  $("appquestion").hidden = false;
  $("appyes").focus();
}

function answerFirst(yes) {
  const action = apps.question;
  apps.question = null;
  $("appquestion").hidden = true;
  if (yes && action) action();
}

function sayApp(result) {
  const why = result && result.data && result.data.detail;
  $("apperror").textContent = !result ? t("The gateway did not answer.")
    : result.status < 300 ? "" : APP_REFUSED[why] || detail(result);
}

async function changeApp(method, a, path, body) {
  sayApp(await api(method, "/api/v1/apps/" + a.id + path, body).catch(() => null));
  await loadApps();
}

async function addApp(file, update) {
  const result = await api("POST", "/api/v1/apps" + (update ? "?update=true" : ""), file).catch(() => null);
  const why = result && result.data && result.data.detail;
  if (why === "is_an_update") {
    askFirst(t("This app is here already. Replace it with this file? Its data stays."), t("Update"), () => addApp(file, true));
    return;
  }
  if (result && result.status === 422) {
    $("apperror").textContent = t("This file is not an app: {why}", { why });
  } else if (result && result.status === 413) {
    $("apperror").textContent = t("The file is larger than an app may be, 1 MB.");
  } else {
    sayApp(result);
  }
  await loadApps();
}

// ------------------------------------------------------------- the open app

async function openApp(a) {
  closeApp();
  const result = await api("POST", "/api/v1/apps/" + a.id + "/open").catch(() => null);
  if (!result || result.status !== 200) {
    sayApp(result);
    return;
  }
  const frame = document.createElement("iframe");
  frame.setAttribute("sandbox", "allow-scripts"); // before it has an address
  frame.title = a.name;
  frame.src = result.data.path;
  apps.open = { id: a.id, release: a.release, frame, asks: [], busy: false, started: false, last: 0, bringing: false, saved: 0, stations: "", heard: "", said: "", short: false, left: null };
  $("appname").textContent = a.name;
  renderOpen(a);
  $("appchoice").hidden = true;
  $("appopen").hidden = false;
  $("appframe").replaceChildren(frame);
  showAppLinks(false);
  renderNews();
}

function closeApp() {
  apps.open = null;
  $("appframe").replaceChildren();
  $("appopen").hidden = true;
  $("appchoice").hidden = false;
  renderNews();
}

// The frame's origin is no address, so there is none to name: what goes to it is only what
// an app may know.
function tellApp(open, message) {
  if (apps.open === open) open.frame.contentWindow.postMessage(message, "*");
}

function stationsNow() {
  return state.sessions.filter((s) => IN_SESSION.includes(s.state)).map((s) => s.peer).sort();
}

function appStations() {
  const open = apps.open;
  if (!open || !open.started) return;
  const stations = stationsNow();
  if (String(stations) === open.stations) return;
  open.stations = String(stations);
  tellApp(open, { tell: "stations", stations });
}

// Who was heard, and where they say that they are (decision 0171), the last heard first.
function heardNow() {
  return state.stations.filter((s) => s.heard_age_s !== null)
    .sort((a, b) => a.heard_age_s - b.heard_age_s)
    .map((s) => ({ callsign: s.callsign, locator: s.locator, recent: s.presence === "recent", heard_at: s.heard_utc }));
}

function appHeard() {
  const open = apps.open;
  if (!open || !open.started) return;
  const heard = heardNow();
  if (JSON.stringify(heard) === open.heard) return;
  open.heard = JSON.stringify(heard);
  tellApp(open, { tell: "heard", heard });
}

function appEvent(kind, data) {
  const open = apps.open;
  if (kind === "record") newsIn("apps");
  if (kind === "result" && open && open.id === data.app) {
    open.said = data.state === "accepted" ? "" : NOT_SENT[data.reason] || "";
    open.short = data.reason === "airtime";
    const here = (apps.list || []).find((one) => one.id === open.id);
    if (here) renderOpen(here);
    tellApp(open, { tell: "result", key: data.key, state: data.state, reason: data.reason });
  }
  clearTimeout(apps.timer);
  apps.timer = setTimeout(loadApps, 150);
}

// Every record that the app is not finished with, once for each time it is opened.
async function bringRecords(open) {
  if (open.bringing) return;
  open.bringing = true;
  try {
    for (let more = true; more && apps.open === open;) {
      const result = await api("GET", "/api/v1/apps/" + open.id + "/records?after=" + open.last);
      if (result.status !== 200) return;
      more = result.data.more;
      for (const r of result.data.records) {
        open.last = r.id;
        const data = Uint8Array.from(atob(r.data), (c) => c.charCodeAt(0));
        tellApp(open, { tell: "record", id: r.id, from: r.from, arrived: r.arrived, data });
      }
    }
  } catch {
    // the gateway does not answer: they come when the page has it again
  } finally {
    open.bringing = false;
  }
}

// What an app may ask. Each gives what goes into the answer, or throws an error's name.
const ASKED = {
  async start(open) {
    const path = "/api/v1/apps/" + open.id;
    const [settings, sent] = [await api("GET", path + "/settings"), await api("GET", path + "/sent")];
    const beacon = await api("GET", "/api/v1/beacon"); // it says where this station is
    if (settings.status !== 200 || sent.status !== 200) throw new Error("no_answer");
    const stations = stationsNow();
    open.stations = String(stations);
    const heard = heardNow();
    open.heard = JSON.stringify(heard);
    open.left = (apps.list.find((a) => a.id === open.id) || { air_left_s: 0 }).air_left_s;
    open.started = true;
    open.last = 0;
    setTimeout(() => bringRecords(open)); // behind the answer
    return {
      callsign: state.callsign, locator: beacon.status === 200 ? beacon.data.locator : null, stations, heard, language: LANGUAGE, settings: settings.data.settings,
      air_left_s: open.left,
      sent: sent.data.map((s) => ({ key: s.key, to: s.to, state: s.state, reason: s.reason })),
    };
  },
  async send(open, asked) {
    const { to, key, data } = asked;
    if (typeof to !== "string" || typeof key !== "string" || !/^[\x21-\x7e]{1,128}$/.test(key)
      || !(data instanceof Uint8Array)) throw new Error("not_understood");
    if (data.length < 1 || data.length > 4000) throw new Error("record_size");
    const body = { to, data: btoa(String.fromCharCode(...data)) };
    const result = await api("POST", "/api/v1/apps/" + open.id + "/records", body, { "Idempotency-Key": key });
    if (result.status >= 300) throw new Error(appError(result));
    return { state: result.data.state, reason: result.data.reason };
  },
  async finished(open, asked) {
    if (!Number.isSafeInteger(asked.record) || asked.record < 1) throw new Error("not_understood");
    const result = await api("DELETE", "/api/v1/apps/" + open.id + "/records/" + asked.record);
    if (result.status >= 300) throw new Error(appError(result));
    clearTimeout(apps.timer);
    apps.timer = setTimeout(loadApps, 500);
    return {};
  },
  async save(open, asked) {
    if (typeof asked.settings !== "string") throw new Error("not_understood");
    const wait = open.saved + SAVE_MS - Date.now();
    if (wait > 0) await new Promise((resolve) => setTimeout(resolve, Math.min(wait, SAVE_MS)));
    open.saved = Date.now();
    const result = await api("PUT", "/api/v1/apps/" + open.id + "/settings", { settings: asked.settings });
    if (result.status >= 300) throw new Error(result.status === 503 ? appError(result) : "too_large");
    return {};
  },
};

// The names of the gateway's refusals are for the app; a sentence is not.
function appError(result) {
  const why = result.data && result.data.detail;
  if (result.status === 429 && why !== "too_many_waiting") return "too_fast";
  return typeof why === "string" && /^[a-z_]+$/.test(why) ? why : "refused";
}

function heardFromApp(event) {
  const open = apps.open;
  if (!open || event.source !== open.frame.contentWindow) return;
  const asked = event.data;
  if (!asked || typeof asked !== "object" || !["string", "number"].includes(typeof asked.id)) return;
  if (open.asks.length >= ASKS_WAITING) {
    tellApp(open, { answer: asked.id, error: "too_many" });
    return;
  }
  open.asks.push(asked);
  answerApp(open);
}

async function answerApp(open) {
  if (open.busy) return;
  open.busy = true;
  while (open.asks.length && apps.open === open) {
    const asked = open.asks.shift();
    let answer;
    try {
      if (typeof asked.ask !== "string" || !Object.hasOwn(ASKED, asked.ask)) throw new Error("not_understood");
      if (asked.ask !== "start" && !open.started) throw new Error("not_started");
      answer = await ASKED[asked.ask](open, asked);
    } catch (e) {
      answer = { error: /^[a-z_]+$/.test(e.message) ? e.message : "no_answer" };
    }
    tellApp(open, { answer: asked.id, ...answer });
    await new Promise((resolve) => setTimeout(resolve, ASK_MS));
  }
  open.busy = false;
}

document.addEventListener("DOMContentLoaded", () => {
  addEventListener("message", heardFromApp);
  $("imtab").addEventListener("click", () => showArea("im"));
  $("appstab").addEventListener("click", () => showArea("apps"));
  $("appadd").addEventListener("click", () => $("appfile").click());
  $("appfile").addEventListener("change", () => {
    const [file] = $("appfile").files;
    $("appfile").value = ""; // the same file can be chosen again
    answerFirst(false);
    if (file) addApp(file, false);
  });
  $("appyes").addEventListener("click", () => answerFirst(true));
  $("appno").addEventListener("click", () => answerFirst(false));
  $("appclose").addEventListener("click", closeApp);
  $("applink").addEventListener("click", () => {
    showAppLinks($("applinks").hidden);
    // Ready to type, but no keyboard over the list on a phone.
    if (matchMedia("(pointer:fine)").matches) $("appconnectpeer").focus();
  });
  $("appmoveform").addEventListener("submit", (event) => submitMove(event, state.sessions.find(mayMove), $("appmovekhz")));
  $("appconnectpeer").addEventListener("input", renderAppLink);
  // A choice closes the menu, and so does a press anywhere else; one in the app's frame
  // takes the focus from the page. Buttons keep their click, so it is seen on the way down.
  $("applinks").addEventListener("click", (event) => {
    if (event.target.closest("button")) showAppLinks(false);
  }, true);
  document.addEventListener("click", (event) => {
    if (!event.composedPath().includes($("linkmenu"))) showAppLinks(false);
  }, true);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") showAppLinks(false);
  });
  window.addEventListener("blur", () => showAppLinks(false));
  $("appconnectform").addEventListener("submit", (event) => connectFromForm(event, $("appconnectpeer")));
  $("appmore").addEventListener("click", () => {
    if (!apps.open) return;
    apps.open.said = "";
    apps.open.short = false;
    allowMore(apps.open);
  });
});
