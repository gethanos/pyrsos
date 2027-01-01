# SPDX-License-Identifier: AGPL-3.0-or-later
"""The web interface in Greek, in a real browser, against the running demo (decision 0143)."""

import re

from tests.e2e.test_ui_browser import demo, launch, sign_in, sync_api

__all__ = ["demo"]


def test_two_stations_talk_in_greek(demo) -> None:  # type: ignore[no-untyped-def]
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        pages = []
        for at in (port, port + 1):
            page = browser.new_context(locale="el-GR").new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            sign_in(page, at)
            assert page.locator("html").get_attribute("lang") == "el"
            pages.append(page)
        a, b = pages
        other = b.locator("#call").inner_text()
        a.fill("#connectpeer", other)
        a.click("#connectform button")
        a.locator("#peerstate", has_text="Σε σύνδεση").wait_for(timeout=60_000)
        a.fill("#text", "Καλημέρα <b>σας</b> {peer}")
        a.click("#compose button")
        a.locator("#msgs .st", has_text="Παραδόθηκε").wait_for(timeout=60_000)
        b.locator("#peers li").first.click(timeout=10_000)
        said = b.locator("#msgs .msg.in span").first
        said.wait_for(timeout=10_000)
        assert said.inner_text() == "Καλημέρα <b>σας</b> {peer}"  # another's words stay as they are
        a.click("#helpbutton")
        assert a.locator("#helptopics h3:visible").inner_text() == "Μηνύματα"  # a talk is open
        text = ""
        for topic in a.locator("#helpmenu button:visible").all():
            topic.click()
            text += a.locator("#help").inner_text()
        assert "Αναπάντητες κλήσεις" in text and "<i>" not in text
        assert not re.search(r"\b(the|station|when|not|is|to)\b", text)
        assert a.locator("#help p i").count() > 10  # the names of the buttons stand out
        a.click("#helpclose")
        a.click("#statusbutton")
        a.locator("#statuslist dt", has_text="Ασύρματος").wait_for(timeout=10_000)
        a.click("#statusclose")
        english = r"\b(the|station|message|session|radio|when|not|is|to)\b"
        for page in pages:
            assert not re.search(english, page.locator("body").inner_text())
        browser.close()
    assert errors == []


def test_the_language_is_chosen_and_kept(demo) -> None:  # type: ignore[no-untyped-def]
    port, (token, _) = demo
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        away = browser.new_context(locale="de-DE")  # as another device, which has to sign in
        away.route("**/api/v1/local", lambda route: route.fulfill(status=403, json={}))
        page = away.new_page()
        page.goto(f"http://127.0.0.1:{port}/")
        heading = page.locator("#login h1")
        assert heading.inner_text() == "Sign in to this gateway"  # no German: English
        page.fill("#token", token)
        page.click("#loginform button")
        page.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
        page.select_option("#language", "el")
        page.locator("#transmit", has_text="Έτοιμο για εκπομπή").wait_for(timeout=10_000)
        assert page.locator("#signout").inner_text() == "Αποσύνδεση"  # still signed in
        page.reload()
        page.locator("#transmit", has_text="Έτοιμο για εκπομπή").wait_for(timeout=10_000)
        page.click("#signout")
        assert heading.inner_text() == "Σύνδεση σε αυτό το Gateway"
        page.fill("#token", token)
        page.click("#loginform button")
        page.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
        page.select_option("#language", "en")
        page.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        browser.close()


def test_no_words_are_in_the_font_of_callsigns(demo) -> None:  # type: ignore[no-untyped-def]
    """That font has no Greek letters: the browser would take them from another one."""
    port, _ = demo
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_context(locale="el").new_page()
        sign_in(page, port)
        sync_api.expect(page.locator("#statusbutton")).to_have_text("Κατάσταση")
        page.click("#appstab")
        page.locator("#applist li", has_text="Χάρτης").first.wait_for(timeout=10_000)
        wrong = page.evaluate("""() => {
          const greek = /[\\u0370-\\u03ff]/, mono = (e, part) =>
            getComputedStyle(e, part).fontFamily.includes("Mono");
          return [...document.querySelectorAll("body *")].filter((e) =>
            (mono(e) && [...e.childNodes].some((n) => n.nodeType === 3 && greek.test(n.data))) ||
            (greek.test(e.placeholder || "") && mono(e, "::placeholder"))
          ).map((e) => e.textContent || e.placeholder);
        }""")
        assert wrong == []
        browser.close()
