"""Crawl every admin and driver page in a browser and report layout and contrast problems.

    python scripts/ui_crawl.py --base http://127.0.0.1:5050 --langs en,hi,bn --palettes bus --themes light,dark

Needs a demo database (flask seed-demo; logins demo-admin / demo-driver) and Playwright with Chrome. For each
palette x theme x language x width (desktop 1440, phone 390) it opens every page it can reach from the menu and
the links on those pages (GET only; exports, PDFs, uploads and sign-out are skipped) and reports:
  * HTTP 500 (or any 5xx) and JS errors;
  * horizontal page scroll (the page is wider than the window);
  * text below WCAG AA contrast against its painted background (translucent layers composited);
  * clipped text: a box that cuts its own text off without an ellipsis.
Exit code 1 if anything was found. Demo data only: never run it against the live site with real data.
"""
import argparse
import json
import sys
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

PW = "Demo-pass-2026"
SKIP = ("/logout", "/static/", "/files/", "/webhooks/", ".pdf", ".xlsx", ".csv", "export", "/sw.js", "/manifest",
        "/offline", "/prefs/theme", "/prefs/palette", "/language", "/push/", "toggle", "/reverse", "/approve", "/reject")

CHECK_JS = r"""
() => {
  const out = {hscroll: null, contrast: [], clipped: []};
  const doc = document.documentElement;
  if (doc.scrollWidth > window.innerWidth + 1) out.hscroll = doc.scrollWidth - window.innerWidth;
  const parse = c => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const over = (t, b) => [t[0]*t[3] + b[0]*(1-t[3]), t[1]*t[3] + b[1]*(1-t[3]), t[2]*t[3] + b[2]*(1-t[3]), 1];
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const base = parse(getComputedStyle(document.body).backgroundColor) || [255, 255, 255, 1];
  const bgOf = el => {
    const layers = [];
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.backgroundImage && cs.backgroundImage !== 'none' && !/url\(/.test(cs.backgroundImage)) return null; // gradient: unknown
      const c = parse(cs.backgroundColor); if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; }
      if (parseFloat(cs.opacity) < 1) return null;
    }
    let bg = [base[0], base[1], base[2], 1];
    for (let i = layers.length - 1; i >= 0; i--) bg = over(layers[i], bg);
    return bg;
  };
  const visible = el => { const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false;
    const cs = getComputedStyle(el); return cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0.1; };
  const els = document.querySelectorAll('body *:not(script):not(style):not(svg):not(path):not(option)');
  let n = 0;
  for (const el of els) {
    const own = Array.from(el.childNodes).some(t => t.nodeType === 3 && t.textContent.trim().length > 1);
    if (!own || !visible(el)) continue;
    if (el.closest('[hidden], .visually-hidden, .visually-hidden-focusable, .d-none, [aria-hidden=true], .offcanvas:not(.show), .dropdown-menu:not(.show), .nav-fly, canvas, .swatch, .btn:disabled, .disabled, :disabled')) continue;
    const cs = getComputedStyle(el);
    const fg = parse(cs.color); const bg = bgOf(el);
    if (fg && bg) {
      const size = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight) >= 700;
      const need = (size >= 24 || (bold && size >= 18.66)) ? 3 : 4.5;
      const r = ratio(fg[3] < 1 ? over(fg, bg) : fg, bg);
      if (r < need - 0.05 && n < 30) { n++; out.contrast.push({text: el.textContent.trim().slice(0, 40), ratio: +r.toFixed(2), need, cls: el.className.toString().slice(0, 50)}); }
    }
    // Clipped: the element (or its overflow-hidden parent) cuts the text without an ellipsis.
    for (const box of [el, el.parentElement]) {
      if (!box) continue;
      const bcs = getComputedStyle(box);
      if (!/(hidden|clip)/.test(bcs.overflowX + bcs.overflowY) || bcs.textOverflow === 'ellipsis' || box.closest('.table-wrap, .side-scroll')) continue;
      if (box.scrollWidth > box.clientWidth + 2 || box.scrollHeight > box.clientHeight + 3) {
        if (box.matches('.card-x, .chart-box, .meter, .app, .main, body, html, .sheet, .modal-content, .auth-wrap, .avatar, .bottom-nav')) continue;
        out.clipped.push({text: el.textContent.trim().slice(0, 40), cls: box.className.toString().slice(0, 50), sw: box.scrollWidth, cw: box.clientWidth, sh: box.scrollHeight, ch: box.clientHeight});
        break;
      }
    }
  }
  out.clipped = out.clipped.slice(0, 20);
  return out;
}
"""


def crawl(b, base, user, start, lang, palette, theme, width, max_pages):
    phone = width < 600
    ctx = b.new_context(viewport={"width": width, "height": 900 if not phone else 844}, color_scheme=theme,
                        device_scale_factor=1, is_mobile=phone, has_touch=phone, reduced_motion="reduce")
    ctx.add_init_script(f"try{{localStorage.setItem('palette','{palette}');localStorage.setItem('theme','{theme}')}}catch(e){{}}")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)[:120]))
    page.goto(base + "/login")
    page.fill("input[name=username]", user)
    page.fill("input[name=password]", PW)
    page.click("button[type=submit]")
    page.wait_for_load_state("networkidle")
    # language: the login cookie/user setting is changed through the switch form
    page.context.add_cookies([{"name": "lang", "value": lang, "url": base}])
    tok = page.eval_on_selector('meta[name="csrf-token"]', "m => m.content")
    page.request.post(base + "/language", form={"lang": lang, "csrf_token": tok, "next": "/"})
    # palette and theme: a choice saved on the user wins over localStorage, so save them on the user too
    page.request.post(base + "/prefs/palette", form={"palette": palette, "csrf_token": tok})
    page.request.post(base + "/prefs/theme", form={"theme": theme, "csrf_token": tok})
    seen, queue, report = set(), [start], []
    host = urlparse(base).netloc
    while queue and len(seen) < max_pages:
        url = queue.pop(0)
        path = urlparse(url).path + ("?" + urlparse(url).query if urlparse(url).query else "")
        key = urlparse(url).path
        if key in seen or any(s in url for s in SKIP):
            continue
        seen.add(key)
        errors.clear()
        try:
            r = page.goto(urljoin(base, path), wait_until="networkidle", timeout=20000)
        except Exception as e:  # noqa: BLE001
            report.append({"url": path, "problem": "load", "detail": str(e)[:100]}); continue
        status = r.status if r else 0
        if status >= 500:
            report.append({"url": path, "problem": "http", "detail": status}); continue
        if status >= 400:
            continue
        shown = page.evaluate("() => [document.documentElement.dataset.palette, document.documentElement.dataset.theme]")
        if shown != [palette, theme]:  # the run must really be in the palette and theme it reports
            report.append({"url": path, "problem": "palette", "detail": f"showing {shown[0]}/{shown[1]}"})
        res = page.evaluate(CHECK_JS)
        if res["hscroll"]:
            report.append({"url": path, "problem": "hscroll", "detail": res["hscroll"]})
        for c in res["contrast"]:
            report.append({"url": path, "problem": "contrast", "detail": c})
        for c in res["clipped"]:
            report.append({"url": path, "problem": "clipped", "detail": c})
        for e in errors:
            report.append({"url": path, "problem": "js", "detail": e})
        for href in page.eval_on_selector_all("a[href]", "as => as.map(a => a.href)"):
            u = urlparse(href)
            if u.netloc == host and not any(s in href for s in SKIP) and u.path not in seen:
                queue.append(href)
    ctx.close()
    return len(seen), report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5050")
    ap.add_argument("--langs", default="en")
    ap.add_argument("--palettes", default="bus")
    ap.add_argument("--themes", default="light,dark")
    ap.add_argument("--widths", default="1440,390")
    ap.add_argument("--max-pages", type=int, default=160)
    ap.add_argument("--json")
    a = ap.parse_args()
    allr = []
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome")
        for pal in a.palettes.split(","):
            for theme in a.themes.split(","):
                for lang in a.langs.split(","):
                    for w in map(int, a.widths.split(",")):
                        for user, start in (("demo-admin", "/dashboard"), ("demo-driver", "/driver/")):
                            n, rep = crawl(b, a.base, user, a.base + start, lang, pal, theme, w, a.max_pages)
                            tag = f"{pal}/{theme}/{lang}/{w}/{user}"
                            print(f"{tag}: {n} pages, {len(rep)} findings", flush=True)
                            for r in rep:
                                r["combo"] = tag
                            allr += rep
        b.close()
    if a.json:
        json.dump(allr, open(a.json, "w"), ensure_ascii=False, indent=1)
    for r in allr[:200]:
        print(r["combo"], r["url"], r["problem"], json.dumps(r["detail"], ensure_ascii=False))
    sys.exit(1 if allr else 0)


if __name__ == "__main__":
    main()
