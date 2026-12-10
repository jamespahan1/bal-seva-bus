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


def _enclosing_block(text, pos):
    """The header of the innermost block that contains `pos` ("" at top level)."""
    depth, i = 0, pos
    while i > 0:
        i -= 1
        if text[i] == "}":
            depth += 1
        elif text[i] == "{":
            if depth == 0:
                return re.sub(r"/\*.*?\*/", "", text[:i], flags=re.S).rstrip().splitlines()[-1].strip()
            depth -= 1
    return ""


def test_theme_color_matches_tokens():
    """The head script's browser-bar colours (per palette and theme) are the --theme-color tokens."""
    import json
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from build_tokens import theme_colors
    head = (Path(__file__).resolve().parents[1] / "balseva" / "templates" / "_theme_head.html").read_text()
    tc = json.loads(re.search(r"TC = (\{.*?\}\});", head).group(1))
    assert tc == theme_colors()
    tokens = (STATIC / "css" / "tokens.css").read_text()
    values = set(re.findall(r"--theme-color:\s*(#[0-9a-f]{6})", tokens))
    assert values == {c for p in tc.values() for c in p.values()}


def test_dark_tokens_are_screen_only_so_print_stays_light():
    tokens = (STATIC / "css" / "tokens.css").read_text()
    sels = [m.start() for m in re.finditer(r':root[^{]*\[data-theme="dark"\] \{|:root:not\(\[data-theme\]\) \{', tokens)]
    assert len(sels) == 7  # six palettes + the no-JS system copy
    for pos in sels:
        assert _enclosing_block(tokens, pos).startswith("@media screen"), tokens[pos:pos + 60]
    for css in ("glass.css", "app.css"):
        text = (STATIC / "css" / css).read_text()
        for m in re.finditer(r'\[data-theme="dark"\]', text):
            assert _enclosing_block(text, m.start()).startswith("@media screen"), css


def test_palette_saved_per_user(world, db, client):
    login(client, "office")
    assert client.post("/prefs/palette", data={"palette": "monsoon"}).status_code == 204
    assert db.session.scalar(db.select(User).where(User.username == "office")).palette == "monsoon"
    assert client.post("/prefs/palette", data={"palette": "purple"}).status_code == 400
    html = client.get("/prefs/appearance").get_data(as_text=True)
    for key in ("bus", "monsoon", "clear", "rose", "marigold", "stone"):
        assert f'data-palette-choice="{key}"' in html
    assert '"monsoon"' in client.get("/dashboard").get_data(as_text=True)  # head script starts in the saved palette
    r = client.post("/prefs/palette", data={"palette": "clear", "back": "1"})  # no-JS button on the Appearance page
    assert r.status_code == 302 and r.headers["Location"].endswith("/prefs/appearance")


def test_driver_can_switch_palette(world, db, client):
    login(client, "driver1")
    assert client.get("/prefs/appearance").status_code == 200
    assert client.post("/prefs/palette", data={"palette": "clear"}).status_code == 204
    assert 'data-palette-choice="bus"' in client.get("/driver/").get_data(as_text=True)


def test_phone_appearance_lives_in_account_menu(world, db, client):
    """Phones: no colour/theme controls on the page body or the top bar; the account menu has one Appearance row
    that opens a bottom sheet with the palette and Light / Dark / System. Desktop keeps them inline in the menu."""
    login(client, "driver1")
    html = client.get("/driver/").get_data(as_text=True)
    main = html.split('id="main"', 1)[1].split("</main>", 1)[0]
    assert "data-palette-choice" not in main and "data-theme-choice" not in main
    assert 'class="icon-btn desktop-only" type="button" id="themeQuick"' in html
    assert 'class="dropdown-item appearance-open"' in html and 'data-bs-target="#appearanceSheet"' in html
    sheet = html.split('id="appearanceSheet"', 1)[1].split("<script", 1)[0]
    for key in ("bus", "monsoon", "clear", "rose", "marigold", "stone"):
        assert f'data-palette-choice="{key}"' in sheet
    for key in ("light", "dark", "system"):
        assert f'data-theme-choice="{key}"' in sheet
    menu = html.split('class="dropdown-menu dropdown-menu-end"', 1)[1].split("</ul>", 1)[0]
    assert 'data-palette-choice="monsoon"' in menu and 'data-theme-choice="dark"' in menu  # desktop: inline in the menu
    assert menu.count('<li class="desktop-only">') == 3  # palette, theme, Appearance page link: hidden on phones


def test_phone_menu_surface_is_solid():
    """Phones drop the blur under menus, so their surface must be opaque and must come after the base (90 %)
    .dropdown-menu rule, or page text shows through the account menu."""
    css = (STATIC / "css" / "glass.css").read_text()
    base = css.index("\n.dropdown-menu {")
    phone = css.index("@media (max-width: 991.98px) { .dropdown-menu { background: var(--overlay-bg); } }")
    assert phone > base
    tokens = (STATIC / "css" / "tokens.css").read_text()
    values = re.findall(r"--overlay-bg:\s*([^;]+);", tokens)
    assert values and all(re.fullmatch(r"#[0-9a-fA-F]{6}", v.strip()) for v in values)


def test_palette_keys_fit_the_column():
    """users.palette is VARCHAR(8): PostgreSQL rejects a longer key (SQLite would not notice)."""
    from balseva.blueprints.prefs import PALETTES
    assert all(len(k) <= User.__table__.c.palette.type.length for k in PALETTES)
