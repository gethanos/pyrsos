# SPDX-License-Identifier: AGPL-3.0-or-later
"""The languages of the web interface (decision 0143): each has every text of the page and of
the script, with the same values in it, and none that is no longer there."""

import json
import re
import shutil
import subprocess
import tomllib
from html.parser import HTMLParser
from importlib import resources
from pathlib import Path

import pytest

import pyrsos.gateway

UI = resources.files("pyrsos.gateway.ui")
PAGE = UI.joinpath("index.html").read_text(encoding="utf-8")
SCRIPT = "\n".join(UI.joinpath(n).read_text(encoding="utf-8") for n in ("app.js", "apps.js"))
LANGUAGE = UI.joinpath("language.js").read_text(encoding="utf-8")
CODES = sorted(
    set(re.findall(r'(\w\w): "', LANGUAGE.split("LANGUAGES = ")[1].split("}")[0])) - {"en"}
)
MARKUP = ("i", "b")
ATTRIBUTES = ("title", "placeholder", "aria-label")
VOID = ("meta", "link", "input", "br")
# Names, units and the transmitter's controls. A language may leave them as they are; every
# other text it has to have.
MAY_STAY = {
    "PTT", "SNR", "QSY", "W", "kHz", "Pyrsos-IM", "/dev/serial/by-id/...", "Pause", "Stop",
    "Recover", "Tune", "Status", "Set up", "Gateway", "Modem", "Tuner", "USB data mode",
    "mode {mode}", "Beacons", "KN10", "DL", "P", "25 km", "50 km", "100 km", "200 km",
}  # fmt: skip


class Texts(HTMLParser):
    """The texts as ``translate`` in language.js finds them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self._open: list[tuple[str, list[str], list[bool]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.found += [v for k, v in attrs if k in ATTRIBUTES and v]
        if self._open:
            _, pieces, whole = self._open[-1]
            if tag not in MARKUP:
                whole.append(False)
                pieces.append("\0")
        if tag not in VOID:
            self._open.append((tag, [], []))

    def handle_data(self, data: str) -> None:
        if self._open:
            self._open[-1][1].append(data)

    def handle_endtag(self, tag: str) -> None:
        name, pieces, whole = self._open.pop()
        assert name == tag
        text = "".join(pieces)
        if tag in MARKUP:
            self._open[-1][1].append(f"<{tag}>{text}</{tag}>")
        elif tag not in ("style", "script", "title"):
            parts = [text] if not whole else re.split(r"\0|<[ib]>.*?</[ib]>", text)
            self.found += [part.strip() for part in parts if part.strip()]


def texts_in(page: str) -> set[str]:
    texts = Texts()
    texts.feed(page)
    return {t for t in texts.found if re.search("[A-Za-z]", t)}


def page_texts() -> set[str]:
    return texts_in(PAGE)


def script_texts() -> set[str]:
    return {json.loads(f'"{t}"') for t in re.findall(r'\bt\("((?:[^"\\]|\\.)*)"', SCRIPT)}


def texts_of(code: str, part: str) -> dict[str, str]:
    text = UI.joinpath(f"text-{code}.js").read_text(encoding="utf-8")
    inside = text.split(f"\n  {part}: {{\n")[1].split("\n  },\n")[0]
    lines = [line.strip() for line in inside.splitlines()]
    found = [
        json.loads("{" + line.removesuffix(",") + "}") for line in lines if line.startswith('"')
    ]
    assert all(line.startswith(('"', "//")) or not line for line in lines)
    merged = {english: text for one in found for english, text in one.items()}
    assert len(merged) == len(found), "a text is there twice"
    return merged


def values_in(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)[|}]", text))


def test_the_languages_are_there() -> None:
    assert CODES == ["el", "es"]


@pytest.mark.parametrize("code", CODES)
def test_a_language_has_every_text_and_no_other(code: str) -> None:
    here, needed = set(texts_of(code, "page")), page_texts() | script_texts()
    assert needed - here <= MAY_STAY, "texts without a translation"
    assert here - needed == set(), "texts that are no longer on the page"


@pytest.mark.parametrize("code", CODES)
def test_a_text_keeps_its_values_and_its_markup(code: str) -> None:
    for part in ("page", "gateway"):
        for english, text in texts_of(code, part).items():
            assert values_in(text) == values_in(english), english
            for tag in MARKUP:
                assert text.count(f"<{tag}>") == text.count(f"</{tag}>"), english
            assert ("<" in text) == ("<" in english), english


@pytest.mark.parametrize("code", ["en", *CODES])
def test_what_the_help_names_is_on_the_page(code: str) -> None:
    """The help writes the name of a button, a switch or a list in italics. Each is there
    outside the help, by that name, in every language."""
    [inside] = re.findall('<dialog class="help" id="help".*?</dialog>', PAGE, flags=re.S)
    others = texts_in(PAGE.replace(inside, "")) | script_texts() | {"Pause", "Continue"}
    known = {} if code == "en" else texts_of(code, "page")
    names = {known.get(o, o).split(" {")[0] for o in others}
    named = [n for t in texts_in(inside) for n in re.findall("<i>(.*?)</i>", known.get(t, t))]
    assert len(named) > 40 and set(named) - names == set()


@pytest.mark.parametrize("code", CODES)
def test_the_gateway_says_what_a_language_translates(code: str) -> None:
    folder = Path(pyrsos.gateway.__file__).parent
    source = "\n".join(
        p.read_text(encoding="utf-8") for p in folder.rglob("*.*") if p.suffix in (".py", ".toml")
    )
    source = re.sub(r'"\s*\n\s*f?"', "", source)  # one sentence over several lines
    for english in texts_of(code, "gateway"):
        for piece in re.split(r"\{\w+\}", english):
            assert piece.rstrip(".") in source, english


def test_no_text_of_the_script_is_left_out() -> None:
    """A sentence in the script goes through ``t``, or is one of these."""
    code = re.sub(r"^\s*//.*$|\s//\s.*$", "", SCRIPT, flags=re.M)
    bare = re.findall(r'(?<!\bt\()"([A-Z][^"]*[a-z][^"]*)"', code)
    names = {"Pyrsos-IM", "Pyrsos gateway", "Pyrsos gateway setup", "Pause", "Continue"}
    names |= {
        "Station map",
        "EmComm",
        "EmComm Forms",
        "EmComm Map",
        "File Transfer",
        "Four in a row",
        "Weather report",
    }  # as the app itself says it
    machine = {
        "ArrowDown",
        "ArrowUp",
        "Bearer ",
        "Content-Type",
        "Escape",
        "Idempotency-Key",
        "Enter",
        "DOMContentLoaded",
    }
    assert set(bare) <= names | machine


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_sentence_of_the_gateway_is_found_with_what_is_in_it(tmp_path: Path) -> None:
    asked = (
        "Check that the Xiegu G90 is on and its CAT cable is in /dev/ttyUSB0, set to 19200 bps.",
        "Check that the Xiegu G90 is on and its CAT cable is in /dev/ttyUSB0.",
        "the sound card X (1.2) is in use by another program: close it, or, if it is the"
        " desktop's sound server (pipewire, wireplumber or pulseaudio), set this card to Off in"
        " the sound settings",
        "something nobody has translated",
    )
    script = (
        "globalThis.localStorage = { getItem: () => 'el' };"
        + LANGUAGE
        + UI.joinpath("text-el.js").read_text(encoding="utf-8")
        + f"console.log(JSON.stringify([...{json.dumps(asked)}.map(said),"
        "t('{n} min ago', { n: 1 }), t('{n} min ago', { n: 21 }), t('not there')]));"
    )
    path = tmp_path / "said.js"  # too long for a command line on Windows
    path.write_text(script, encoding="utf-8")
    run = subprocess.run(["node", str(path)], capture_output=True, encoding="utf-8", check=True)
    port, plain, held, unknown, one, more, missing = json.loads(run.stdout)
    assert "(Xiegu G90)" in port and "/dev/ttyUSB0" in port and "19200 bps" in port
    assert "/dev/ttyUSB0" in plain and "bps" not in plain
    assert "X (1.2)" in held and "άλλο πρόγραμμα" in held
    assert unknown == asked[-1] and missing == "not there"
    assert one == "πριν από 1 λεπτό" and more == "πριν από 21 λεπτά"


@pytest.mark.parametrize("code", CODES)
def test_the_settings_of_every_radio_are_translated(code: str) -> None:
    """All but those that are only names of the radio's menu."""
    known = [re.escape(e) for e in texts_of(code, "gateway")]
    known = [re.sub(r"\\\{\w+\\\}", ".+", e) for e in known]
    folder = Path(pyrsos.gateway.__file__).parent / "radio" / "profiles"
    for path in sorted(folder.glob("*.toml")):
        for line in tomllib.loads(path.read_text(encoding="utf-8"))["checklist"]:
            menu = re.fullmatch(r"(SET >|Menu [\d-]+) .*: [A-Z() ]+", line)
            assert menu or any(re.fullmatch(e, line) for e in known), (path.name, line)
