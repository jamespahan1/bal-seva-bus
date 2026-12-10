"""Measure smoothness the way docs/PERFORMANCE.md describes: frames during real interactions, in Chrome.

    python scripts/perf_frames.py --base http://127.0.0.1:5050 [--palette bus] [--theme light] [--json out.json]

Profiles: desktop 1800 x 1050 at device scale 2 (the owner's Mac), and phone 412 x 915 at 2.625 with touch and
the CPU throttled 4x (a mid-range Android). Interactions: scroll the whole page down and up, collapse and open
the sidebar (the drawer on the phone), open the account menu and the Assistant panel, and click a sidebar link
to change page (click -> page loaded). A frame is "dropped" when the gap between two requestAnimationFrame
callbacks is over 1.5 x 16.7 ms. Also reports the paint + raster time Chrome spent (from a trace).
Demo data only.
"""
import argparse
import json

from playwright.sync_api import sync_playwright

PW = "Demo-pass-2026"
FRAMES_JS = """() => { window.__f = []; let last = performance.now(); const tick = t => { window.__f.push(t - last); last = t;
  if (window.__on) requestAnimationFrame(tick); }; window.__on = true; requestAnimationFrame(tick); }"""
STOP_JS = "() => { window.__on = false; const f = window.__f.slice(2); return {n: f.length, dropped: f.filter(x => x > 25).length, worst: Math.round(Math.max(0, ...f))}; }"


def measure(page, cdp, action):
    cdp.send("Tracing.start", {"categories": "devtools.timeline,disabled-by-default-devtools.timeline", "transferMode": "ReturnAsStream"})
    page.evaluate(FRAMES_JS)
    action()
    page.wait_for_timeout(150)
    res = page.evaluate(STOP_JS)
    done = []
    cdp.on("Tracing.tracingComplete", lambda e: done.append(e))
    cdp.send("Tracing.end")
    while not done:
        page.wait_for_timeout(50)
    stream = done[0]["stream"]
    chunks = []
    while True:
        r = cdp.send("IO.read", {"handle": stream})
        chunks.append(r["data"])
        if r.get("eof"):
            break
    cdp.send("IO.close", {"handle": stream})
    events = json.loads("".join(chunks))
    events = events["traceEvents"] if isinstance(events, dict) else events
    paint = sum(e.get("dur", 0) for e in events if e.get("name") in ("Paint", "PaintImage", "RasterTask", "Layerize", "UpdateLayerTree")) / 1000
    res["paint_raster_ms"] = round(paint, 1)
    return res


def scroll(page, phone):
    h = page.evaluate("document.documentElement.scrollHeight - innerHeight")
    step = 60 if not phone else 45
    for y in list(range(0, h, step)) + list(range(h, 0, -step)):
        page.mouse.wheel(0, step if y < h else -step) if not phone else page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(16)


def run(b, base, palette, theme, profile):
    phone = profile == "phone"
    kw = dict(viewport={"width": 412, "height": 915}, device_scale_factor=2.625, is_mobile=True, has_touch=True) if phone \
        else dict(viewport={"width": 1800, "height": 1050}, device_scale_factor=2)
    ctx = b.new_context(color_scheme=theme, **kw)
    ctx.add_init_script(f"try{{localStorage.setItem('palette','{palette}');localStorage.setItem('theme','{theme}');localStorage.setItem('sidebar-mini','0')}}catch(e){{}}")
    page = ctx.new_page()
    cdp = ctx.new_cdp_session(page)
    page.goto(base + "/login")
    page.fill("input[name=username]", "demo-admin"); page.fill("input[name=password]", PW)
    page.click("button[type=submit]"); page.wait_for_load_state("networkidle")
    # a palette saved on the login wins over localStorage: save the one being measured, and check it is on
    tok = page.eval_on_selector('meta[name="csrf-token"]', "m => m.content")
    page.request.post(base + "/prefs/palette", form={"palette": palette, "csrf_token": tok})
    page.request.post(base + "/prefs/theme", form={"theme": theme, "csrf_token": tok})
    page.reload(); page.wait_for_load_state("networkidle")
    shown = page.evaluate("() => [document.documentElement.dataset.palette, document.documentElement.dataset.theme]")
    assert shown == [palette, theme], f"measuring {palette}/{theme} but the page shows {shown}"
    if phone:
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
    out = {}
    for name, path in (("dashboard", "/dashboard"), ("students", "/students/"), ("payments", "/payments/"), ("collection", "/reports/collection")):
        page.goto(base + path); page.wait_for_load_state("networkidle"); page.wait_for_timeout(300)
        out[f"scroll {name}"] = measure(page, cdp, lambda: scroll(page, phone))
    page.goto(base + "/payments/"); page.wait_for_load_state("networkidle"); page.wait_for_timeout(300)

    def toggle():
        for _ in range(2):
            page.click("#sidebarToggle"); page.wait_for_timeout(450)
            if phone:
                page.click("#sidebarBackdrop" if page.query_selector("#sidebarBackdrop") else ".sidebar-backdrop", position={"x": 395, "y": 400}); page.wait_for_timeout(450)
    out["sidebar collapse/open" if not phone else "drawer open/close"] = measure(page, cdp, toggle)

    def menu():
        page.click(".user-btn"); page.wait_for_timeout(400); page.keyboard.press("Escape"); page.wait_for_timeout(300)
    out["account menu"] = measure(page, cdp, menu)
    if page.query_selector('[data-bs-target="#aiPanel"]'):
        def ai():
            page.click('[data-bs-target="#aiPanel"]'); page.wait_for_timeout(600); page.keyboard.press("Escape"); page.wait_for_timeout(500)
        out["assistant panel"] = measure(page, cdp, ai)
    if not phone:
        # accordion section open (new menu) or nothing on the old one
        sec = page.query_selector('.nav-sec:not(.open) .nav-sec-btn')
        if sec:
            out["menu section open"] = measure(page, cdp, lambda: (sec.click(), page.wait_for_timeout(400)))
        times = []
        for target in ("/students/", "/payments/collect", "/reports/collection", "/dashboard"):
            link = page.query_selector(f'#sidebar a[href="{target}"]')
            if not link:
                continue
            # New menu: open the link's section first (as a person would), so the link is visible.
            page.evaluate("a => { const s = a.closest('.nav-sec'); if (s && !s.classList.contains('open')) s.querySelector('.nav-sec-btn').click(); }", link)
            page.wait_for_timeout(250)
            link.hover(); page.wait_for_timeout(350)
            with page.expect_navigation(wait_until="load"):
                link.click()
            page.wait_for_timeout(100)
            times.append(page.evaluate("(() => { const n = performance.getEntriesByType('navigation')[0]; return Math.round(n.loadEventEnd - n.startTime); })()"))
        out["page change (click to load)"] = {"ms": times}
    ctx.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5050")
    ap.add_argument("--palette", default="bus")
    ap.add_argument("--theme", default="light")
    ap.add_argument("--json")
    a = ap.parse_args()
    res = {}
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome")
        for prof in ("desktop", "phone"):
            res[prof] = run(b, a.base, a.palette, a.theme, prof)
            for k, v in res[prof].items():
                print(f"{a.palette}/{a.theme} {prof:7} {k:28} {v}", flush=True)
        b.close()
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
