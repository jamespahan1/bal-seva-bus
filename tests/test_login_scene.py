"""Login scene (item 25): the moving school bus is decoration. The form comes first, works without it, and the scene
never takes focus, hard-codes a colour or appears on other pages."""
import re
from pathlib import Path

from .conftest import login

STATIC = Path(__file__).resolve().parents[1] / "balseva" / "static"


def _scene(html):
    i = html.index("data-bus-scene")
    start = html.rindex("<div", 0, i)
    return html[start:html.index("<script", start)]   # the scene is the last thing in the page before its script


def test_login_renders_scene_after_the_form(client, world):
    html = client.get("/login").get_data(as_text=True)
    # The form is complete and comes before the scene, so it paints and works first.
    form = html.index('<form method="post" data-once')
    assert form < html.index("data-bus-scene")
    for field in ('name="username"', 'name="password"', 'name="csrf_token"', 'type="submit"', 'class="lang-switch"'):
        assert form < html.index(field) < html.index("data-bus-scene")
    assert "autofocus" in html
    # Decorative, styled and moved by files that only the login page loads; the script never blocks parsing.
    assert re.search(r'<div class="bus-scene" aria-hidden="true" data-bus-scene>', html)
    assert 'class="auth-wrap has-scene"' in html
    assert re.search(r'<script defer src="[^"]*js/bus-scene\.js', html)
    assert re.search(r'<link rel="stylesheet" href="[^"]*css/scene\.css', html)
    scene = _scene(html)
    for part in ("sc-bus", "sc-wheel-a", "sc-wheel-b", "sc-stop", "sc-kid", "sc-road", "sc-mid", "sc-far", "sc-clouds"):
        assert part in scene
    # Nothing in it can take focus, and every colour is a token (scene.css), never a literal.
    assert not re.search(r"<(a|button|input|select|textarea)\b|tabindex|href=\"http", scene)
    assert not re.search(r'fill="#|stroke="#|style="', scene)


def test_form_works_without_the_scene(client, world):
    # No JavaScript runs here at all: the plain form posts and signs in, and a wrong password still shows the error.
    r = client.post("/login", data={"username": "office", "password": "wrong"}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "alert-danger" in page and "data-bus-scene" in page
    r = login(client, "office")
    assert r.status_code == 302 and "/login" not in r.headers["Location"]


def test_scene_only_on_the_login_page(client, world):
    for url in ("/no-such-page",):
        page = client.get(url).get_data(as_text=True)
        assert "data-bus-scene" not in page and "bus-scene.js" not in page


def test_scene_assets_are_light_and_composite_only():
    js = (STATIC / "js" / "bus-scene.js").read_text()
    css = (STATIC / "css" / "scene.css").read_text()
    assert "prefers-reduced-motion" in js and "visibilitychange" in js and "IntersectionObserver" in js
    # Per frame the script writes only transform and opacity (no layout properties).
    written = set(re.findall(r'put\([^,]+, "(\w+)"', js))
    assert written == {"transform", "opacity"}
    assert not re.search(r"\.style\.(left|top|width|height|margin)", js)
    # Flat colours from tokens only: no gradients, glows or literal colours (the card uses the neutral shadow tokens).
    assert not re.search(r"gradient|drop-shadow|box-shadow: (?!var\(--shadow-)|filter:|#[0-9a-fA-F]{3,6}\b|rgba?\(", css)
    assert len(js) < 12_000 and len(css) < 10_000


def test_scene_is_a_full_screen_background_behind_the_card():
    css = (STATIC / "css" / "scene.css").read_text()
    scene = re.search(r"\.bus-scene \{([^}]*)\}", css).group(1)
    assert "position: fixed" in scene and "inset: 0" in scene and "z-index: 0" in scene
    # The page layer lets taps through to the scene except on the card, the language switch and the footer.
    assert re.search(r"\.auth-wrap\.has-scene \{[^}]*pointer-events: none", css)
    assert re.search(r"\.has-scene \.auth-main, \.has-scene \.auth-foot, \.has-scene \.bus-scene \{ pointer-events: auto; \}", css)
    # The card is solid in front of the moving picture: no blur, no glow.
    card = re.search(r"\.has-scene \.auth-card \{([^}]*)\}", css).group(1)
    assert "var(--overlay-bg)" in card and "backdrop-filter" not in card
