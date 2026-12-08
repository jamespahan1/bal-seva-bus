"""The sidebar in a real browser: sections open and close independently and stay as the user left them across pages,
and the collapsed rail stays collapsed across pages and flyout clicks. Skipped when Playwright or Chrome is missing."""
import threading

import pytest
from werkzeug.serving import make_server

from .conftest import PASSWORD

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def live(world, app):
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def page(live):
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="chrome")
        except Exception:  # noqa: BLE001
            try:
                browser = pw.chromium.launch()
            except Exception as e:  # noqa: BLE001
                pytest.skip(f"no browser: {e}")
        p = browser.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        p.goto(live + "/login")
        p.fill("input[name=username]", "office")
        p.fill("input[name=password]", PASSWORD)
        p.click("button[type=submit]")
        p.wait_for_load_state("networkidle")
        p.base = live
        yield p
        browser.close()


def _state(p):
    return p.evaluate("""() => Object.fromEntries([...document.querySelectorAll('#navTree .nav-sec')].map(s =>
        [s.dataset.sec, [s.classList.contains('open'), s.querySelector('.nav-sec-btn').getAttribute('aria-expanded')]]))""")


def test_sections_are_independent_and_remembered(page):
    page.goto(page.base + "/dashboard")
    assert not any(o for o, _ in _state(page).values())  # the dashboard is in no section
    page.click('[data-sec="fees"] .nav-sec-btn')
    page.click('[data-sec="accounts"] .nav-sec-btn')
    st = _state(page)
    assert st["fees"] == [True, "true"] and st["accounts"] == [True, "true"]  # opening one does not close another
    # A link in one section: the next page keeps both open, with no opening animation.
    page.click('#sub-fees .nav-link[href="/payments/"]')
    page.wait_for_load_state("networkidle")
    st = _state(page)
    assert st["fees"] == [True, "true"] and st["accounts"] == [True, "true"]
    assert page.evaluate("getComputedStyle(document.querySelector('#sub-accounts')).animationName") == "none"
    # Only its own header closes a section; the current page's section reopens itself, others stay closed.
    page.click('[data-sec="accounts"] .nav-sec-btn')
    page.click('[data-sec="fees"] .nav-sec-btn')
    assert _state(page)["fees"] == [False, "false"]
    page.goto(page.base + "/payments/")
    st = _state(page)
    assert st["fees"] == [True, "true"] and st["accounts"] == [False, "false"]
    page.goto(page.base + "/dashboard")
    assert _state(page)["fees"] == [True, "true"]


def test_collapsed_rail_stays_collapsed(page):
    page.goto(page.base + "/dashboard")
    page.click("#sidebarToggle")
    mini = "document.documentElement.classList.contains('sidebar-mini')"
    assert page.evaluate(mini)
    page.goto(page.base + "/students/")
    assert page.evaluate(mini)
    assert page.get_attribute("#sidebarToggle", "aria-expanded") == "false"
    page.click('[data-sec="fees"] .nav-sec-btn')  # opens the flyout
    page.click('#navFly .nav-link[href="/payments/"]')
    page.wait_for_load_state("networkidle")
    assert page.url.endswith("/payments/") and page.evaluate(mini)
    page.click("#sidebarToggle")
    page.goto(page.base + "/dashboard")
    assert not page.evaluate(mini)
