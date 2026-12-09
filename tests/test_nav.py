"""The grouped sidebar menu (balseva/nav.py): nothing that was in the old flat menu became unreachable, the current
page's section opens by itself, the current page is marked for screen readers, and the driver menu stays small."""
import re

from .conftest import login

# Every link of the menu before the redesign (admin side), as path prefixes. Conductors left the menu on purpose
# (item 18: replaced by Service & maintenance; the records are kept, see tests/test_documents_service.py).
OLD_MENU = ["/dashboard", "/payments/collect", "/approvals/", "/payments/", "/reports/collection", "/payments/needs-mode",
            "/fees/held-credit", "/whatsapp/", "/ai/", "/fuel/", "/fuel/mileage", "/expenses/", "/accounts/",
            "/students/", "/bulk/", "/masters/buses", "/masters/drivers", "/masters/routes",
            "/fees/stops", "/masters/sessions", "/admin/users", "/admin/audit", "/ai/audit"]
OLD_DRIVER_MENU = ["/driver/", "/driver/students", "/driver/collect", "/driver/submissions", "/driver/fuel",
                   "/driver/expenses", "/ai/"]


def _menu_links(html):
    side = html[html.index('id="navTree"'):html.index('class="sidebar-foot"')]
    return set(re.findall(r'href="([^"]+)"', side))


def test_superadmin_menu_keeps_every_old_page(world, client):
    login(client, "root")
    links = _menu_links(client.get("/dashboard").get_data(as_text=True))
    missing = [u for u in OLD_MENU if not any(link.split("?")[0].rstrip("/") == u.rstrip("/") for link in links)]
    assert not missing, missing
    # Every report is one click away under Reports, and Settings > Appearance exists.
    for name in ("income", "expenses", "cashflow", "monthly", "buspnl", "yearly", "modes"):
        assert f"/accounts/reports/{name}" in links
    assert "/prefs/appearance" in links
    assert "/documents/" in links and "/service/" in links and "/masters/conductors" not in links


def test_every_menu_link_opens(world, client):
    login(client, "root")
    for url in sorted(_menu_links(client.get("/dashboard").get_data(as_text=True))):
        assert client.get(url).status_code == 200, url


def test_current_section_opens_and_page_is_marked(world, client):
    login(client, "office")
    html = client.get("/payments/").get_data(as_text=True)
    sec = re.search(r'<li class="nav-sec open current" data-sec="(\w+)">', html)
    assert sec and sec.group(1) == "fees"
    assert html.count('class="nav-sec open') == 1  # server: only the current one (the browser restores others)
    assert re.search(r'class="nav-link active" href="/payments/" aria-current=page', html)
    assert 'aria-expanded="true" aria-controls="sub-fees"' in html
    # A bus edit page highlights Buses (not Routes or Drivers) under Drivers & buses.
    html = client.get("/masters/buses").get_data(as_text=True)
    assert re.search(r'data-sec="fleet"', html) and 'class="nav-sec open current" data-sec="fleet"' in html
    assert re.search(r'class="nav-link active" href="/masters/buses"', html)
    assert not re.search(r'class="nav-link active" href="/masters/routes"', html)


def test_driver_menu(world, client):
    login(client, "driver1")
    html = client.get("/driver/").get_data(as_text=True)
    links = _menu_links(html)
    for u in OLD_DRIVER_MENU:
        assert u in links, u
    assert "/students/" not in links and "/dashboard" not in links
    assert 'class="bottom-nav"' in html  # the phone tab bar (shown only below 992 px by CSS)


def test_tab_bar_is_phone_only():
    css = open("balseva/static/css/glass.css").read()
    assert ".bottom-nav { display: none; }" in css
    phone = css[css.index("@media (max-width: 991.98px)"):]
    assert ".driver-ui .bottom-nav { display: flex; }" in phone
