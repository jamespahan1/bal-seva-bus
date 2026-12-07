"""Light / Dark / System theme: saved per user, applied before first paint on every page, print stays light."""
import re
from pathlib import Path

from balseva.models import User

from .conftest import login

STATIC = Path(__file__).resolve().parents[1] / "balseva" / "static"


def _head_ok(html):
    """The theme script runs in <head> before any stylesheet, so the first paint already has the right colours."""
    i = html.index("window.BalSevaTheme")
    assert i < html.index("<body")
    assert i < html.index('rel="stylesheet"')
    assert '<meta name="color-scheme" content="light dark">' in html
    assert 'data-bs-theme="light"' not in html  # set on <html> by the script instead


def test_theme_saved_per_user(world, db, client):
    login(client, "office")
    assert client.post("/prefs/theme", data={"theme": "dark"}).status_code == 204
    assert db.session.scalar(db.select(User).where(User.username == "office")).theme == "dark"
    html = client.get("/dashboard").get_data(as_text=True)
    _head_ok(html)
    assert 'saved = "dark"' in html               # server choice wins over this device's localStorage
    assert 'data-theme-choice="system"' in html   # switch in the user menu
    assert client.post("/prefs/theme", data={"theme": "purple"}).status_code == 400
    assert client.post("/prefs/theme", data={"theme": "system"}).status_code == 204
    assert 'saved = "system"' in client.get("/dashboard").get_data(as_text=True)


def test_theme_endpoint_needs_login(client, world):
    r = client.post("/prefs/theme", data={"theme": "dark"})
    assert r.status_code in (302, 401)


def test_driver_home_has_theme_switch(world, client):
    login(client, "driver1")
    html = client.get("/driver/").get_data(as_text=True)
    _head_ok(html)
    assert html.count('data-theme-choice="dark"') == 2  # user menu + card on the phone home screen
    assert client.post("/prefs/theme", data={"theme": "dark"}).status_code == 204  # not blocked by the driver guard


def test_every_kind_of_page_starts_in_the_right_theme(app, world, db, client):
    @app.route("/boom-for-test")
    def boom():
        raise RuntimeError("boom")
    app.config["PROPAGATE_EXCEPTIONS"] = False
    _head_ok(client.get("/login").get_data(as_text=True))
    login(client, "office")
    db.session.scalar(db.select(User).where(User.username == "office")).theme = "dark"
    db.session.commit()
    _head_ok(client.get("/no-such-page").get_data(as_text=True))
    offline = client.get("/offline").get_data(as_text=True)
    _head_ok(offline)
    assert "saved = null" in offline  # the cached offline copy never bakes in one user's theme
    r = client.get("/boom-for-test")
    assert r.status_code == 500
    _head_ok(r.get_data(as_text=True))


def test_theme_color_matches_tokens():
    tokens = (STATIC / "css" / "tokens.css").read_text()
    head = (Path(__file__).resolve().parents[1] / "balseva" / "templates" / "_theme_head.html").read_text()
    values = re.findall(r"--theme-color:\s*(#[0-9a-f]{6})", tokens)
    assert len(values) == 3  # light, dark, dark (system copy)
    assert f"t === 'dark' ? '{values[1]}' : '{values[0]}'" in head


def test_dark_tokens_are_screen_only_so_print_stays_light():
    tokens = (STATIC / "css" / "tokens.css").read_text()
    for sel in (':root[data-theme="dark"] {', ":root:not([data-theme]) {"):
        before = tokens[:tokens.index(sel)].rstrip()
        assert before.splitlines()[-1].startswith("@media screen")
    for css in ("porcelain.css", "app.css"):
        text = (STATIC / "css" / css).read_text()
        for m in re.finditer(r'\[data-theme="dark"\]', text):
            # the innermost open block around each dark rule is an @media screen block
            depth, i = 0, m.start()
            while i > 0:
                i -= 1
                if text[i] == "}":
                    depth += 1
                elif text[i] == "{":
                    if depth == 0:
                        break
                    depth -= 1
            assert text[:i].rstrip().splitlines()[-1].strip().startswith("@media screen"), css
