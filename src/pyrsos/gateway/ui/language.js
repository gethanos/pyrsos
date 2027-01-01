// SPDX-License-Identifier: AGPL-3.0-or-later
// The page's languages (decision 0143). English is written in the page and in the
// script. Another language is one file, text-CODE.js, that gives its texts by the
// English ones; what it does not have stays in English. The language is the one chosen
// on the page, or else the first of the browser's that is here.
"use strict";

const LANGUAGES = { en: "English", el: "Ελληνικά", es: "Español" };
const LANGUAGE_KEY = "pyrsos.language"; // the one thing that outlives the tab: no secret
const TEXTS = {}; // by language: {of the page: {English: text}, of the gateway: the same}

// The browser may refuse a page its store.
function kept() {
  try {
    return localStorage.getItem(LANGUAGE_KEY);
  } catch {
    return null;
  }
}

function chosenLanguage() {
  const wanted = [kept(), ...navigator.languages.map((l) => l.toLowerCase().split("-")[0])];
  return wanted.find((l) => Object.hasOwn(LANGUAGES, l)) || "en";
}

const LANGUAGE = chosenLanguage();

// "{n}" is a value; "{n|minute|minutes}" is the word that goes with it: for one, and for more.
function filled(text, values) {
  return values ? text.replace(/\{(\w+)(?:\|([^|}]*)\|([^}]*))?\}/g, (_, name, one, more) =>
    one === undefined ? values[name] : values[name] === 1 ? one : more) : text;
}

// A text of the page in its language, with ``values`` in the places of their {names}.
function t(english, values) {
  const texts = TEXTS[LANGUAGE] ? TEXTS[LANGUAGE].page : {};
  return filled(Object.hasOwn(texts, english) ? texts[english] : english, values);
}

// A sentence that the gateway wrote, with whatever it put into it.
function said(sentence) {
  for (const [english, text] of Object.entries(TEXTS[LANGUAGE] ? TEXTS[LANGUAGE].gateway : {})) {
    const names = [];
    const pattern = english.split(/\{(\w+)\}/).map((part, i) => {
      if (i % 2 === 0) return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      names.push(part);
      return "(.+)";
    }).join("");
    const found = new RegExp("^" + pattern + "$").exec(sentence);
    if (found) return filled(text, Object.fromEntries(names.map((name, i) => [name, said(found[i + 1])])));
  }
  return sentence;
}

// Italic and bold are all the markup a text has: "Press <i>Connect</i>".
function marked(element) {
  return [...element.childNodes].map((node) => node.nodeType === Node.TEXT_NODE ? node.data
    : "<" + node.localName + ">" + node.textContent + "</" + node.localName + ">").join("").trim();
}

function setMarked(element, text) {
  element.replaceChildren(...text.split(/(<([ib])>.*?<\/\2>)/).flatMap((part, i, parts) => {
    if (i % 3 === 0) return [part];
    if (i % 3 === 2) return [];
    const inner = document.createElement(parts[i + 1]);
    inner.textContent = part.slice(3, -4);
    return [inner];
  }));
}

function translate(element) {
  for (const name of ["title", "placeholder", "aria-label"]) {
    if (element.hasAttribute(name)) element.setAttribute(name, t(element.getAttribute(name)));
  }
  const inside = [...element.children];
  if (inside.every((e) => ["i", "b"].includes(e.localName))) {
    const english = marked(element);
    if (english && t(english) !== english) setMarked(element, t(english));
    return;
  }
  for (const node of element.childNodes) {
    if (node.nodeType !== Node.TEXT_NODE || !node.data.trim()) continue;
    node.data = node.data.replace(node.data.trim(), () => t(node.data.trim()));
  }
  inside.forEach(translate);
}

// The page as it was served, in the language chosen, and the choice.
function showLanguage() {
  const choice = document.getElementById("language");
  choice.replaceChildren(...Object.entries(LANGUAGES).map(([code, name]) => new Option(name, code)));
  choice.value = LANGUAGE;
  choice.addEventListener("change", () => {
    try {
      localStorage.setItem(LANGUAGE_KEY, choice.value);
    } catch {
      return; // it stays as it is
    }
    location.reload();
  });
  document.documentElement.lang = LANGUAGE;
  if (LANGUAGE !== "en") translate(document.body);
}
