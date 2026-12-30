// SPDX-License-Identifier: AGPL-3.0-or-later
// An app that sends short texts and shows what comes.
let n = 0;
const waiting = new Map();
const ask = (what, more) => new Promise((resolve) => {
  waiting.set(++n, resolve);
  parent.postMessage({ ask: what, id: n, ...more }, "*");
});
const line = (text) => {
  const p = document.createElement("p");
  p.textContent = text;
  document.body.append(p);
};
addEventListener("message", ({ data: m }) => {
  if (m.answer) waiting.get(m.answer)(m);
  if (m.tell === "stations") line("stations: " + m.stations.join());
  if (m.tell === "record") {
    line("from " + m.from + ": " + new TextDecoder().decode(m.data));
    if (window.keeps) return;
    ask("finished", { record: m.id }).then((a) => line("finished " + (a.error || "ok")));
  }
  if (m.tell === "result") line("result " + m.key + ": " + m.state + " " + m.reason);
});
window.tryAll = async () => {
  line("early: " + (await ask("save", { settings: "" })).error);
  const s = await ask("start");
  line("I am " + s.callsign + ", settings [" + s.settings + "], stations [" + s.stations + "]");
  line("token: " + (await ask("token")).error);
  line("odd: " + (await ask("send", { to: 5, key: "x", data: "text" })).error);
  line("nobody: " + (await ask("send", { to: "Q9ZZ", key: "z", data: new Uint8Array(3) })).error);
  line("saved " + ((await ask("save", { settings: "metric" })).error || "ok"));
};
window.sendNote = async (to, key, text) => {
  const a = await ask("send", { to, key, data: new TextEncoder().encode(text) });
  line("sent " + key + ": " + (a.error || "ok"));
};
tryAll();
