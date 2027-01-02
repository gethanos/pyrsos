// SPDX-License-Identifier: AGPL-3.0-or-later
// Apps on the gateway's page (decision 0168). An app is a page of its own in a sandboxed
// frame, and speaks with this page only, by messages. What it may ask is in ASKED below;
// everything else, the token and the transmitter among it, stays on this side.
//
// The app asks {ask, id, ...} and gets {answer: id, ...} or {answer: id, error}. This page
// tells it {tell: "stations" | "record" | "result", ...}. Nothing of an app is shown as HTML.
// What reaches out of the frame, a file for the computer or a call to a station, is a question
// to the operator first (decision 0176).
"use strict";

const ASKS_WAITING = 50; // of one app; what it asks beyond them is refused
const ASK_MS = 50; // between two answers, and between two savings of its settings:
const SAVE_MS = 1000; // an app cannot keep the gateway busy
const ITEM_MS = 200; // the same for what it keeps under names
const FILE_MAX = 2_000_000; // bytes of a file that an app gives the operator
const READ_MS = 700; // a press meant for what was there before the question does not answer it
const AGAIN_MS = 30_000; // after a No, before the same question is put again
const IN_SESSION = ["connected", "link_recovery", "qsy"];
const APP_REFUSED = {
  comes_with_the_gateway: t("This app comes with Pyrsos and is updated with it."),
  number_in_use: t("Another app has the same number. Remove that one first."),
  not_registered: t("This version of Pyrsos knows no registered app with this number. If the app is registered, get the newest version."),
  records_waiting: t("The app has new messages that this release may not understand. Open the app first, or discard them."),
  no_such_app: t("The app is not here any more."),
  nothing_newer: t("Its server has another file now. Look at it again."),
};
const NOT_SENT = {
  status_1: t("The other station does not have this app, or it is off."),
  status_2: t("The other station has another version of this app, or another app with the same number."),
  status_3: t("The other station has no channel free."),
  no_answer: t("The other station did not answer."),
  no_channel_free: t("This station has no channel free."),
  calling_frequency: t("This was not sent: on a calling frequency apps send nothing. Press QSY first."),
  transfer_over: t("The transfer is over before everything was sent: its time is used up, or the station is on a calling frequency again."),
  airtime: t("This did not go out completely: it needs more time on the air than the app may use. Allow more, then send it again."),
};

const apps = { list: null, open: null, load: 0, moving: false, question: null, news: { im: false, apps: false } };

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
  renderPill();
  if (!apps.list) return;
  $("noapps").hidden = apps.list.length > 0;
  if (!apps.moving) renderList(operator); // a row that is being dragged stays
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
  $("appmore").hidden = state.role !== "operator" || !a.on || !!a.transfer || !(waits || apps.open.short);
}

// Apps that come with Pyrsos or are registered have a name in the language of the page too.
const APP_NAMES = {
  "Station map": t("Station map"),
  "EmComm Forms": t("EmComm Forms"),
  "EmComm Map": t("EmComm Map"),
  "File Transfer": t("File Transfer"),
  "Weather report": t("Weather report"),
  "Four in a row": t("Four in a row"),
};
const appName = (a) => ((a.ours || a.registered) && Object.hasOwn(APP_NAMES, a.name) ? APP_NAMES[a.name] : a.name);

// The apps for emergency nets are one group in the list, open until the operator closes it.
const EMCOMM = ["EmComm Forms", "EmComm Map"];
const EMCOMM_CLOSED = "pyrsos-emcomm-closed";
const inEmComm = (a) => (a.ours || a.registered) && EMCOMM.includes(a.name);

function renderList(operator) {
  const group = apps.list.filter(inEmComm);
  const top = apps.list.filter((a) => !inEmComm(a) || a === group[0]);
  $("applist").replaceChildren(...inOrder(top, (a) => (inEmComm(a) ? "EmComm" : a.identity))
    .flatMap((a) => (inEmComm(a) ? emcommRows(inOrder(group, (b) => b.identity), operator) : appRow(a, operator))));
}

// --- the order of the list, which this browser keeps as the keys of its rows, from the top

const APP_ORDER = "pyrsos-app-order";

// What is new since then comes after the others, as the gateway has it.
function inOrder(list, key) {
  const kept = (onDevice((store) => store.getItem(APP_ORDER)) || "").split(" ");
  const place = (a) => (kept.includes(key(a)) ? kept.indexOf(key(a)) : kept.length);
  return list.slice().sort((a, b) => place(a) - place(b));
}

function listRow(parts, key, name) {
  const handle = button("", () => {});
  handle.className = "handle";
  handle.title = t("Move {name}: drag it, or press the up and down arrow keys", { name });
  handle.setAttribute("aria-label", handle.title);
  handle.addEventListener("pointerdown", (e) => dragRow(e, row));
  handle.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    e.preventDefault();
    shiftRow(row, e.key === "ArrowUp");
    keepOrder();
  });
  const row = item([...parts, handle]);
  row.dataset.key = key;
  return row;
}

// A row with those that move with it, and its neighbours: the group moves as one in the
// list, and its apps inside the group.
function neighbours(row) {
  const rows = [...$("applist").children], inside = rows.filter((r) => r.classList.contains("ingroup"));
  const all = inside.includes(row) ? inside.map((r) => [r])
    : rows.filter((r) => !inside.includes(r)).map((r) => (r.dataset.key === "EmComm" ? [r, ...inside] : [r]));
  const at = all.findIndex((rs) => rs[0] === row);
  return { moved: all[at], above: all[at - 1], below: all[at + 1] };
}

// The neighbour goes to the other side. The row itself stays in the page, so it keeps the
// keyboard and the finger that is on it.
function shiftRow(row, up) {
  const { moved, above, below } = neighbours(row);
  if (up && above) moved.at(-1).after(...above);
  else if (!up && below) moved[0].before(...below);
  row.scrollIntoView({ block: "nearest" });
}

function keepOrder() {
  const keys = [...$("applist").children].map((r) => r.dataset.key);
  onDevice((store) => store.setItem(APP_ORDER, keys.join(" ")));
}

function dragRow(down, row) {
  if (down.button || apps.moving) return;
  const middle = (rows) => {
    const shown = rows.filter((r) => !r.hidden).map((r) => r.getBoundingClientRect());
    return (shown[0].top + shown.at(-1).bottom) / 2;
  };
  const drag = (e) => {
    if (e.pointerId !== down.pointerId) return;
    const past = (up) => {
      const { above, below } = neighbours(row);
      return up ? above && e.clientY < middle(above) : below && e.clientY > middle(below);
    };
    while (past(true)) shiftRow(row, true);
    while (past(false)) shiftRow(row, false);
  };
  const drop = (e) => {
    if (e.pointerId !== down.pointerId) return;
    document.removeEventListener("pointermove", drag);
    document.removeEventListener("pointerup", drop);
    document.removeEventListener("pointercancel", drop);
    apps.moving = false;
    keepOrder();
    if (apps.list) renderList(state.role === "operator");
  };
  apps.moving = true;
  for (const r of neighbours(row).moved) r.classList.add("moving");
  document.addEventListener("pointermove", drag);
  document.addEventListener("pointerup", drop);
  document.addEventListener("pointercancel", drop);
}

// The rows stay in the list when the group is closed, so its first one says what they wait for.
function emcommRows(group, operator) {
  const rows = group.map((a) => appRow(a, operator));
  const closed = !!onDevice((kept) => kept.getItem(EMCOMM_CLOSED));
  for (const row of rows) row.classList.add("ingroup");
  const head = button("", () => fold(!rows[0].hidden));
  head.className = "group";
  const news = group.reduce((sum, a) => sum + a.records, 0);
  const wait = span("", "what wait");
  head.append(span("EmComm", "who"), span(t("For emergency nets and exercises"), "what"), wait);
  const fold = (shut) => {
    for (const row of rows) row.hidden = shut;
    wait.textContent = shut && news ? newsText(news, group.some((a) => a.nearly_full)) : "";
    head.setAttribute("aria-expanded", String(!shut));
    onDevice((kept) => (shut ? kept.setItem(EMCOMM_CLOSED, "1") : kept.removeItem(EMCOMM_CLOSED)));
  };
  fold(closed);
  return [listRow([head], "EmComm", "EmComm"), ...rows];
}

const newsText = (n, nearlyFull) => (nearlyFull
  ? t("{n} new {n|message|messages}. Its space is nearly full: open the app, or discard them.", { n })
  : t("{n} new {n|message|messages}", { n }));

function appRow(a, operator) {
  const text = document.createElement("div");
  text.className = "grow";
  text.append(span(appName(a), "who"), span(a.ours ? t("Comes with Pyrsos")
    : [a.release, a.author, a.registered ? t("registered") : t("experimental")].join(" · "), "what"));
  if (a.records) text.append(span(newsText(a.records, a.nearly_full), "what wait"));
  const waits = waitsForAir(a);
  if (waits) text.append(span(waits, "what wait"));
  if (operator && a.newer) text.append(span(newerText(a), "what wait"));
  const parts = [text];
  if (operator && a.newer) parts.push(button(t("Update"), () => askUpdate(a)));
  if (operator && waits && !a.transfer) parts.push(button(t("Allow more"), () => allowMore(a)));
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
      t("Discard the new messages of {name}, unread?", { name: appName(a) }), t("Discard"),
      () => changeApp("DELETE", a, "/records"))));
  }
  if (operator && a.server) {
    parts.push(button(a.looks ? t("Stop checking") : t("Check for updates"), () => (a.looks ? letLook(a, false) : askLook(a))));
  }
  if (operator && !a.ours) {
    const question = a.records
      ? t("Remove {name} and all its data? It has {n} new {n|message|messages}.", { name: appName(a), n: a.records })
      : t("Remove {name} and all its data?", { name: appName(a) });
    parts.push(button(t("Remove"), () => askFirst(question, t("Remove"),
      () => changeApp("DELETE", a, "?with_records=" + (a.records > 0)))));
  }
  return listRow(parts, a.identity, appName(a));
}

// --- newer files of an app, from the server that it names (decision 0181)

const newerText = (a) => (a.newer.release === a.release
  ? t("There is another file of release {release}.", { release: a.newer.release })
  : t("Release {release} is available.", { release: a.newer.release }));

function askLook(a) {
  askFirst(t("{name} names a server for its newest file: {server}. Look there for updates? The server then sees your internet address. Nothing is replaced without you.", { name: appName(a), server: a.server }),
    t("Check for updates"), () => letLook(a, true));
}

const letLook = (a, looks) => changeApp("PUT", a, "/looks", { looks });

// What changes beside the release is said too: a file from somebody else would show there.
function askUpdate(a) {
  const { release, author, licence, server, digest } = a.newer;
  askFirst([
    t("Update {name} from release {old} to {release}? Its data stays.", { name: appName(a), old: a.release, release }),
    author !== a.author && t("Its author was {old} and is now {author}.", { old: a.author, author }),
    licence !== a.licence && t("Its licence was {old} and is now {licence}.", { old: a.licence, licence }),
    server && server !== a.server && t("It names another server from now on: {server}.", { server }),
  ].filter(Boolean).join(" "), t("Update"), async () => {
    const result = await changeApp("POST", a, "/update", { digest });
    if (result && result.status === 200 && result.data.server && !result.data.looks) askLook(result.data);
  });
}

// An app has 5 minutes on the air in any 60; the gateway counts.
function waitsForAir(a) {
  if (a.goes_on_in_s === null) return "";
  if (a.transfer) return t("The radio rests. It goes on at {time}.", { time: clockTime(Date.now() / 1000 + a.goes_on_in_s) });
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
  const result = await api(method, "/api/v1/apps/" + a.id + path, body).catch(() => null);
  sayApp(result);
  await loadApps();
  return result;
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
  if (result && result.status < 300 && result.data.server && !result.data.looks) askLook(result.data);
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
  frame.title = appName(a);
  frame.src = result.data.path;
  apps.open = { id: a.id, name: appName(a), release: a.release, frame, asks: [], busy: false, started: false, last: 0, bringing: false, saved: 0, stations: "", heard: "", radio: state.place, said: "", short: false, left: null, question: null, refused: {} };
  $("appname").textContent = appName(a);
  renderOpen(a);
  $("appchoice").hidden = true;
  $("appopen").hidden = false;
  $("appframe").replaceChildren(frame);
  showAppLinks(false);
  renderNews();
}

function closeApp() {
  if (apps.open) answerQuestion(apps.open, false);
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
    .map((s) => ({
      callsign: s.callsign, locator: s.locator, recent: s.presence === "recent", heard_at: s.heard_utc,
      snr_db: s.link && !s.link.stale ? s.link.snr_db : null,
    }));
}

function appHeard() {
  const open = apps.open;
  if (!open || !open.started) return;
  const heard = heardNow();
  if (JSON.stringify(heard) === open.heard) return;
  open.heard = JSON.stringify(heard);
  tellApp(open, { tell: "heard", heard });
}

// The map with roads that the gateway has (decision 0179), or null.
async function mapNow() {
  const maps = await api("GET", "/api/v1/maps/about").catch(() => null);
  return maps && maps.status === 200 && maps.data.zoom ? maps.data : null;
}

// Said when the maps have changed, so that an open app shows it at once.
async function appMap() {
  const open = apps.open;
  if (open && open.started) tellApp(open, { tell: "map", map: await mapNow() });
}

// The frequency the station works on, to be read only.
function appRadio() {
  const open = apps.open;
  if (!open || !open.started || open.radio === state.place) return;
  open.radio = state.place;
  tellApp(open, { tell: "radio", frequency_hz: open.radio || null });
}

function appEvent(kind, data) {
  if (kind === "progress") {
    if (apps.open && apps.open.id === data.app) {
      tellApp(apps.open, { tell: "progress", key: data.key, held: data.held, parts: data.parts });
    }
    return;
  }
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
        tellApp(open, { tell: "record", id: r.id, from: r.from, arrived: r.arrived, data: bytes(r.data) });
      }
    }
  } catch {
    // the gateway does not answer: they come when the page has it again
  } finally {
    open.bringing = false;
  }
}

// A question of the open app to the operator, above its frame. Nothing happens before he presses
// a button there, and after a No the same question waits for a while. The answer is false, true,
// or "also" for the second way to agree that some questions have.
function askOperator(open, kind, text, yes, also = "") {
  if (open.question) throw new Error("question_open");
  if (Date.now() < (open.refused[kind] || 0)) throw new Error("declined");
  $("appasktext").textContent = text;
  $("appaskyes").textContent = yes;
  $("appaskalso").textContent = also;
  $("appaskalso").hidden = !also;
  $("appask").hidden = false;
  const buttons = [$("appaskyes"), $("appaskalso"), $("appaskno")];
  for (const b of buttons) b.disabled = true;
  setTimeout(() => { for (const b of buttons) b.disabled = false; }, READ_MS);
  return new Promise((resolve) => { open.question = { kind, resolve }; });
}

function answerQuestion(open, yes) {
  const question = open.question;
  if (!question) return;
  open.question = null;
  $("appask").hidden = true;
  if (!yes) open.refused[question.kind] = Date.now() + AGAIN_MS;
  question.resolve(yes);
}

// A name of a file and nothing else: no folder, no character that is not seen.
function fileName(name) {
  const clean = typeof name === "string" ? name.replace(/[\p{C}\p{Zl}\p{Zp}\\/:*?"<>|]/gu, "_").replace(/^[. ]+|[. ]+$/g, "") : "";
  if (!clean || clean.length > 100) throw new Error("not_understood");
  return clean;
}

// Writing waits until ``ms`` after what was written before.
async function pace(open, ms) {
  const wait = open.saved + ms - Date.now();
  if (wait > 0) await new Promise((resolve) => setTimeout(resolve, Math.min(wait, ms)));
  open.saved = Date.now();
}

function itemPath(open, asked) {
  if (typeof asked.name !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(asked.name)) throw new Error("not_understood");
  return "/api/v1/apps/" + open.id + "/items/" + asked.name;
}

function estimatePath(open, asked) {
  const piece = Number.isSafeInteger(asked.piece) ? "&piece=" + asked.piece : "";
  return "/api/v1/apps/" + open.id + "/estimate?to=" + encodeURIComponent(asked.to) + "&size=" + asked.bytes + piece;
}

// A time as an operator says it: seconds up to a minute and a half, then minutes.
function lasting(seconds) {
  return seconds < 90 ? t("{n} {n|second|seconds}", { n: seconds }) : t("{n} {n|minute|minutes}", { n: Math.round(seconds / 60) });
}

function base64(data) {
  let text = "";
  for (let at = 0; at < data.length; at += 8192) text += String.fromCharCode(...data.subarray(at, at + 8192));
  return btoa(text);
}

const bytes = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

function sizeOf(n) {
  return n < 1000 ? t("{n} bytes", { n }) : t("{n} kB", { n: Math.ceil(n / 1000) });
}

// What an app may ask. Each gives what goes into the answer, or throws an error's name.
const ASKED = {
  async start(open) {
    const path = "/api/v1/apps/" + open.id;
    const [settings, sent] = [await api("GET", path + "/settings"), await api("GET", path + "/sent")];
    const beacon = await api("GET", "/api/v1/beacon"); // it says where this station is
    const map = await mapNow();
    if (settings.status !== 200 || sent.status !== 200) throw new Error("no_answer");
    const stations = stationsNow();
    open.stations = String(stations);
    const heard = heardNow();
    open.heard = JSON.stringify(heard);
    open.left = (apps.list.find((a) => a.id === open.id) || { air_left_s: 0 }).air_left_s;
    open.radio = state.place;
    open.started = true;
    open.last = 0;
    setTimeout(() => bringRecords(open)); // behind the answer
    return {
      callsign: state.callsign, locator: beacon.status === 200 ? beacon.data.locator : null, stations, heard, language: LANGUAGE, settings: settings.data.settings,
      air_left_s: open.left, frequency_hz: open.radio || null,
      map,
      sent: sent.data.map((s) => ({ key: s.key, to: s.to, state: s.state, reason: s.reason })),
    };
  },
  async send(open, asked) {
    const { to, key, data } = asked;
    if (typeof to !== "string" || typeof key !== "string" || !/^[\x21-\x7e]{1,128}$/.test(key)
      || !(data instanceof Uint8Array)) throw new Error("not_understood");
    if (data.length < 1 || data.length > 4000) throw new Error("record_size");
    const body = { to, data: base64(data) };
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
    await pace(open, SAVE_MS);
    const result = await api("PUT", "/api/v1/apps/" + open.id + "/settings", { settings: asked.settings });
    if (result.status >= 300) throw new Error(result.status === 503 ? appError(result) : "too_large");
    return {};
  },
  async estimate(open, asked) {
    if (typeof asked.to !== "string" || !Number.isSafeInteger(asked.bytes)) throw new Error("not_understood");
    const result = await api("GET", estimatePath(open, asked));
    if (result.status >= 300) throw new Error(appError(result));
    return result.data;
  },
  async tile(open, asked) {
    const at = [asked.z, asked.x, asked.y];
    if (!at.every((n) => Number.isSafeInteger(n) && n >= 0 && n < 2 ** 20)) throw new Error("not_understood");
    const result = await api("GET", "/api/v1/maps/" + at.join("/"));
    if (result.status >= 300) throw new Error(appError(result));
    return { data: result.data.data === null ? null : bytes(result.data.data) };
  },
  // Opens the place where the operator gets a map, and only after he has pressed something.
  async get_map(open, asked) {
    if (asked.locator !== undefined && !/^[A-R]{2}[0-9]{2}([A-X]{2})?$/.test(asked.locator)) throw new Error("not_understood");
    if (state.role !== "operator") throw new Error("not_operator");
    if (navigator.userActivation && !navigator.userActivation.isActive) throw new Error("declined");
    $("statusadvanced").open = true;
    chooseMaps(asked.locator);
    await showStatus();
    return {};
  },
  async end_transfer(open) {
    const result = await api("DELETE", "/api/v1/apps/" + open.id + "/transfer");
    if (result.status >= 300) throw new Error(appError(result));
    return {};
  },
  async cancel(open, asked) {
    if (typeof asked.key !== "string" || !/^[\x21-\x7e]{1,128}$/.test(asked.key)) throw new Error("not_understood");
    const result = await api("DELETE", "/api/v1/apps/" + open.id + "/sent", undefined, { "Idempotency-Key": asked.key });
    if (result.status >= 300) throw new Error(appError(result));
    return { state: result.data.state, reason: result.data.reason };
  },
  async items(open) {
    const result = await api("GET", "/api/v1/apps/" + open.id + "/items");
    if (result.status >= 300) throw new Error(appError(result));
    return { items: result.data };
  },
  async item(open, asked) {
    const result = await api("GET", itemPath(open, asked));
    if (result.status === 404) return { data: null };
    if (result.status >= 300) throw new Error(appError(result));
    return { data: bytes(result.data.data) };
  },
  async keep(open, asked) {
    const path = itemPath(open, asked);
    if (!(asked.data instanceof Uint8Array)) throw new Error("not_understood");
    if (asked.data.length > 48_000) throw new Error("too_large");
    await pace(open, ITEM_MS);
    const result = await api("PUT", path, { data: base64(asked.data) });
    if (result.status >= 300) throw new Error(appError(result));
    return {};
  },
  async forget(open, asked) {
    const path = itemPath(open, asked);
    await pace(open, ITEM_MS);
    const result = await api("DELETE", path);
    if (result.status >= 300) throw new Error(appError(result));
    return {};
  },
};

// These are answered by the operator, and hold up nothing else that the app asks.
const OPERATOR = {
  async file(open, asked) {
    const name = fileName(asked.name);
    if (!(asked.data instanceof Uint8Array)) throw new Error("not_understood");
    if (asked.data.length > FILE_MAX) throw new Error("too_large");
    const text = t("{app} has a file for this computer: {file}, {size}.", { app: open.name, file: name, size: sizeOf(asked.data.length) });
    if (!await askOperator(open, "file", text, t("Save the file"))) throw new Error("declined");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([asked.data], { type: "application/octet-stream" }));
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
    return {};
  },
  // More time than an app may use by itself, away from the calling frequencies (decision 0177).
  async transfer(open, asked) {
    const { to, bytes: size, piece } = asked;
    if (typeof to !== "string" || !Number.isSafeInteger(size) || !Number.isSafeInteger(piece)) throw new Error("not_understood");
    if (state.role !== "operator") throw new Error("not_operator");
    const now = await api("GET", estimatePath(open, asked));
    if (now.status >= 300) throw new Error(appError(now));
    if (now.data.calling) {
      open.said = t("This is a calling frequency: press {station}, choose another one and press QSY.", { station: to });
      loadApps();
      throw new Error("calling_frequency");
    }
    const what = { app: open.name, station: to, time: lasting(now.data.seconds) };
    const text = [
      t("{app} asks to transmit for about {time} to {station}. Repeats take longer.", what),
      now.data.seconds > 300 && t("The radio rests for a minute after every 5 minutes on the air."),
      now.data.calling === null && t("Pyrsos does not know the frequency: agree only if this is no calling frequency."),
    ].filter(Boolean).join(" ");
    const agreed = await askOperator(open, "transfer", text, t("Transmit"), now.data.seconds > 300 ? t("Transmit without resting") : "");
    if (!agreed) throw new Error("declined");
    const body = { to, size, piece, away: now.data.calling === null, rest: agreed !== "also" };
    const result = await api("POST", "/api/v1/apps/" + open.id + "/transfer", body);
    if (result.status >= 300) throw new Error(appError(result));
    open.said = "";
    return result.data;
  },
  async connect(open, asked) {
    const to = asked.to;
    if (typeof to !== "string" || !/^[A-Z0-9/]{1,12}$/.test(to)) throw new Error("not_understood");
    if (stationsNow().includes(to)) return {};
    if (state.role !== "operator") throw new Error("not_operator");
    const text = t("{app} asks you to call {station}.", { app: open.name, station: to });
    if (!await askOperator(open, "connect", text, t("Call"))) throw new Error("declined");
    if (!await connect(to)) throw new Error("refused");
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

async function answerOne(open, asked) {
  let answer;
  try {
    const known = [ASKED, OPERATOR].find((kind) => Object.hasOwn(kind, String(asked.ask)));
    if (typeof asked.ask !== "string" || !known) throw new Error("not_understood");
    if (asked.ask !== "start" && !open.started) throw new Error("not_started");
    answer = await known[asked.ask](open, asked);
  } catch (e) {
    answer = { error: /^[a-z_]+$/.test(e.message) ? e.message : "no_answer" };
  }
  tellApp(open, { answer: asked.id, ...answer });
}

async function answerApp(open) {
  if (open.busy) return;
  open.busy = true;
  while (open.asks.length && apps.open === open) {
    const asked = open.asks.shift();
    const answered = answerOne(open, asked);
    if (!Object.hasOwn(OPERATOR, asked.ask)) await answered;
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
  $("appaskyes").addEventListener("click", () => apps.open && answerQuestion(apps.open, true));
  $("appaskalso").addEventListener("click", () => apps.open && answerQuestion(apps.open, "also"));
  $("appaskno").addEventListener("click", () => apps.open && answerQuestion(apps.open, false));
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
