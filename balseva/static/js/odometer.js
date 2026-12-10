/* Office Odometer readings page (item 22): photo lightbox with zoom, Correct and Add reading dialogs. Item 23: each
   bus shows its latest day; the month's history opens in place ("Show all days (N)" / "Hide history"), with an
   All days / Needs a look filter. Open or closed and the filter are remembered per bus in this browser.
   Native <dialog> + showModal: focus stays inside, Esc closes, the rest of the page is inert. Focus goes back to
   the button that opened the dialog. Forms post with fetch so a refusal stays in the dialog; on success the page
   reloads at the changed day's row (the server flashes the toast). Without fetch the forms post normally. */
(function () {
  'use strict';
  var T = {};
  try { T = JSON.parse(document.getElementById('odoText').textContent); } catch (e) {}
  function fill(s, map) { return String(s || '').replace(/\{(\w+)\}/g, function (_, k) { return map[k] != null ? map[k] : ''; }); }
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ------------------------------------------------------------ filter bar: apply on change
  var filter = document.querySelector('[data-odo-filter]');
  if (filter) {
    filter.classList.add('is-live');
    filter.addEventListener('change', function (e) {
      var t = e.target;
      if (t.name === 'month' && !t.value) return;
      if (filter.requestSubmit) filter.requestSubmit(); else filter.submit();
    });
  }

  // ------------------------------------------------------------ history per bus (item 23)
  var KEY = 'odo-history-';
  function store(bus, v) { try { if (v) localStorage.setItem(KEY + bus, v); else localStorage.removeItem(KEY + bus); } catch (e) {} }
  function stored(bus) { try { return localStorage.getItem(KEY + bus); } catch (e) { return null; } }
  function parts(bus) {
    var sec = document.querySelector('[data-odo-bus="' + bus + '"]');
    return sec && { sec: sec, hist: sec.querySelector('.odo-hist'), tog: sec.querySelector('[data-odo-toggle]') };
  }
  function setFilter(p, f) {
    if (!p.hist.querySelector('[data-odo-filter-btn]')) f = 'all';
    p.hist.setAttribute('data-filter', f);
    p.hist.querySelectorAll('[data-odo-filter-btn]').forEach(function (b) {
      var on = b.getAttribute('data-odo-filter-btn') === f;
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  function setOpen(p, open) {
    p.hist.hidden = !open;
    p.tog.setAttribute('aria-expanded', open ? 'true' : 'false');
    p.sec.classList.toggle('is-history-open', open);
    var t = p.tog.querySelector('[data-odo-toggle-text]');
    if (t) t.textContent = p.tog.getAttribute(open ? 'data-open-text' : 'data-closed-text');
  }
  function remember(bus, p) { store(bus, p.hist.hidden ? '' : p.hist.getAttribute('data-filter')); }
  var fromServer = /[?&]show=(all|problems)/.test(location.search);
  document.querySelectorAll('[data-odo-bus]').forEach(function (sec) {
    var bus = sec.getAttribute('data-odo-bus'), p = parts(bus);
    if (!p || !p.hist || !p.tog) return;
    p.tog.setAttribute('role', 'button');
    var saved = stored(bus);
    if (!fromServer && (saved === 'all' || saved === 'problems')) { setFilter(p, saved); setOpen(p, true); }
    else setOpen(p, !p.hist.hidden);
  });
  if (fromServer && history.replaceState) {  // the toggle works in place from here on: drop ?show= from the address
    var u0 = new URL(location.href); u0.searchParams.delete('show'); history.replaceState(null, '', u0.href);
  }
  function toggle(tog) {
    var bus = tog.closest('[data-odo-bus]').getAttribute('data-odo-bus'), p = parts(bus);
    var open = p.hist.hidden;
    if (open) setFilter(p, 'all');
    setOpen(p, open); remember(bus, p);
    if (!open) {  // closed from below: keep the button where the eye is
      var r = p.tog.getBoundingClientRect();
      if (r.top < 0 || r.bottom > innerHeight) p.tog.scrollIntoView({ block: 'center', behavior: reduce ? 'auto' : 'smooth' });
    }
  }
  document.addEventListener('click', function (e) {
    var tog = e.target.closest('[data-odo-toggle]');
    if (tog) { e.preventDefault(); return toggle(tog); }
    var hide = e.target.closest('[data-odo-hide]');
    if (hide) {
      var hp = parts(hide.closest('[data-odo-bus]').getAttribute('data-odo-bus'));
      toggle(hp.tog); try { hp.tog.focus({ preventScroll: true }); } catch (x) { hp.tog.focus(); }
      return;
    }
    var fb = e.target.closest('[data-odo-filter-btn]');
    if (fb) {
      var bus = fb.closest('[data-odo-bus]').getAttribute('data-odo-bus'), p = parts(bus);
      setFilter(p, fb.getAttribute('data-odo-filter-btn')); remember(bus, p); return;
    }
    var pr = e.target.closest('[data-odo-problems]');
    if (pr) {
      e.preventDefault();
      var b2 = pr.closest('[data-odo-bus]').getAttribute('data-odo-bus'), q = parts(b2);
      if (!q || !q.hist) return;
      setFilter(q, 'problems'); setOpen(q, true); remember(b2, q);
      q.hist.scrollIntoView({ block: 'start', behavior: reduce ? 'auto' : 'smooth' });
      try { q.hist.focus({ preventScroll: true }); } catch (x) { q.hist.focus(); }
    }
  });
  document.addEventListener('keydown', function (e) {  // a link acting as a button: Space works too
    if ((e.key === ' ' || e.key === 'Spacebar') && e.target.matches && e.target.matches('[data-odo-toggle]')) { e.preventDefault(); toggle(e.target); }
  });

  // ------------------------------------------------------------ dialogs
  var opener = null;
  function open(dlg, from) {
    opener = from || document.activeElement;
    dlg.classList.remove('is-closing');
    dlg.showModal();
  }
  function close(dlg) {
    if (!dlg.open || dlg.classList.contains('is-closing')) return;
    var done = function () {
      dlg.classList.remove('is-closing');
      dlg.close();
    };
    if (reduce) return done();
    dlg.classList.add('is-closing');
    setTimeout(done, 140);
  }
  document.querySelectorAll('dialog.odo-dlg').forEach(function (dlg) {
    dlg.addEventListener('cancel', function (e) { e.preventDefault(); close(dlg); });
    dlg.addEventListener('close', function () {
      if (dlg.id === 'odoPhoto') resetZoom();
      if (document.querySelector('dialog[open]')) return;  // handed over to another dialog: it returns focus later
      var back = opener; opener = null;
      if (back && document.contains(back)) {
        try { back.focus({ preventScroll: true }); } catch (e) { back.focus(); }
      }
    });
    dlg.addEventListener('click', function (e) {
      if (e.target === dlg) close(dlg);  // a click on the backdrop
      if (e.target.closest('[data-odo-close]')) close(dlg);
    });
  });
  function data(btn) { try { return JSON.parse(btn.getAttribute('data-r')); } catch (e) { return {}; } }
  function setText(root, name, value) { var el = root.querySelector('[data-f="' + name + '"]'); if (el) el.textContent = value || ''; }

  // ------------------------------------------------------------ photo lightbox
  var light = document.getElementById('odoPhoto');
  var stage = light && light.querySelector('[data-odo-stage]');
  var img = null, zoom = 1, tx = 0, ty = 0, current = null;
  var LEVELS = [1, 1.5, 2, 3, 4];
  function apply(animate) {
    if (!img) return;
    img.style.transition = animate && !reduce ? '' : 'none';
    img.style.transform = 'translate(' + tx + 'px,' + ty + 'px) scale(' + zoom + ')';
    var out = light.querySelector('[data-zoom-level]');
    if (out) out.textContent = fill(T.zoom_level || '{n}%', { n: Math.round(zoom * 100) });
    stage.classList.toggle('is-zoomed', zoom > 1);
  }
  function clamp() {
    if (!img) return;
    var r = stage.getBoundingClientRect(), w = img.offsetWidth * zoom, h = img.offsetHeight * zoom;
    var mx = Math.max(0, (w - r.width) / 2), my = Math.max(0, (h - r.height) / 2);
    tx = Math.min(mx, Math.max(-mx, tx)); ty = Math.min(my, Math.max(-my, ty));
  }
  function setZoom(z, animate, cx, cy) {
    var old = zoom;
    zoom = Math.min(4, Math.max(1, z));
    if (cx != null && img) {  // keep the point under the pointer still
      var r = stage.getBoundingClientRect(), px = cx - r.left - r.width / 2, py = cy - r.top - r.height / 2;
      tx = px - (px - tx) * (zoom / old); ty = py - (py - ty) * (zoom / old);
    }
    if (zoom === 1) { tx = 0; ty = 0; }
    clamp(); apply(animate);
  }
  function step(dir) {
    if (!dir) return setZoom(1, true);
    var i = LEVELS.indexOf(zoom);
    if (i < 0) i = LEVELS.findIndex(function (v) { return v > zoom; }) - (dir > 0 ? 1 : 0);
    setZoom(LEVELS[Math.min(LEVELS.length - 1, Math.max(0, i + dir))], true);
  }
  function resetZoom() { zoom = 1; tx = 0; ty = 0; apply(false); }
  function showPhoto(btn) {
    var r = data(btn); current = r;
    setText(light, 'title', r.kindLabel);
    setText(light, 'sub', r.bus + ' · ' + r.day);
    setText(light, 'km', r.km);
    setText(light, 'who', r.office ? fill(T.by_office, { name: r.who }) : (r.who || '—'));
    setText(light, 'time', r.time || '—');
    var note = r.corrected ? fill(T.corrected, { name: r.correctedBy, reason: r.corrected })
      : r.office && r.addedReason ? fill(T.added_note, { reason: r.addedReason }) : r.edited ? T.edited : '';
    setText(light, 'note', note);
    var nw = light.querySelector('[data-f-wrap="note"]'); if (nw) nw.hidden = !note;
    var link = light.querySelector('[data-f-href="photo"]'); if (link) link.href = r.photo;
    if (!img) { img = document.createElement('img'); img.draggable = false; img.decoding = 'async'; stage.appendChild(img); }
    img.alt = r.kindLabel + ', ' + r.day + ': ' + r.km + ' km';
    if (r.w && r.h) { img.width = r.w; img.height = r.h; stage.style.setProperty('--ar', r.w + ' / ' + r.h); }
    else { img.removeAttribute('width'); img.removeAttribute('height'); stage.style.removeProperty('--ar'); }
    stage.classList.add('is-loading');
    img.onload = img.onerror = function () { stage.classList.remove('is-loading'); };
    img.src = r.photo;
    resetZoom();
    open(light, btn);
    try { stage.focus({ preventScroll: true, focusVisible: false }); } catch (e) { stage.focus(); }
  }
  if (light) {
    light.querySelectorAll('[data-zoom]').forEach(function (b) {
      b.addEventListener('click', function () { step(parseInt(b.getAttribute('data-zoom'), 10)); });
    });
    // Click (not drag) toggles 1x / 2x at the point clicked; drag pans when zoomed; wheel / pinch zooms.
    var drag = null, pointers = new Map(), pinch = null;
    stage.addEventListener('pointerdown', function (e) {
      if (!img) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      stage.setPointerCapture(e.pointerId);
      if (pointers.size === 2) {
        var p = Array.from(pointers.values());
        pinch = { d: Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y), z: zoom };
        drag = null; return;
      }
      drag = { x: e.clientX, y: e.clientY, tx: tx, ty: ty, moved: false };
    });
    stage.addEventListener('pointermove', function (e) {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pinch && pointers.size === 2) {
        var p = Array.from(pointers.values());
        setZoom(pinch.z * Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y) / pinch.d, false, (p[0].x + p[1].x) / 2, (p[0].y + p[1].y) / 2);
        return;
      }
      if (!drag) return;
      var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
      if (zoom > 1 && drag.moved) { tx = drag.tx + dx; ty = drag.ty + dy; clamp(); apply(false); stage.classList.add('is-dragging'); }
    });
    function up(e) {
      var wasTap = drag && !drag.moved && pointers.size === 1;
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      stage.classList.remove('is-dragging');
      if (wasTap && e.type === 'pointerup') setZoom(zoom > 1 ? 1 : 2, true, e.clientX, e.clientY);
      drag = null;
    }
    stage.addEventListener('pointerup', up);
    stage.addEventListener('pointercancel', up);
    stage.addEventListener('wheel', function (e) {
      e.preventDefault();
      setZoom(zoom * Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.002)), false, e.clientX, e.clientY);
    }, { passive: false });
    // Keyboard: + / - zoom, 0 fits, arrows move. No animation on keys (they repeat).
    light.addEventListener('keydown', function (e) {
      if (e.target.closest('input, textarea, select')) return;
      if (e.key === '+' || e.key === '=') { e.preventDefault(); step(1); }
      else if (e.key === '-' || e.key === '_') { e.preventDefault(); step(-1); }
      else if (e.key === '0') { e.preventDefault(); step(0); }
      else if (zoom > 1 && document.activeElement === stage && /^Arrow/.test(e.key)) {
        e.preventDefault();
        var d = e.shiftKey ? 120 : 40;
        if (e.key === 'ArrowLeft') tx += d; if (e.key === 'ArrowRight') tx -= d;
        if (e.key === 'ArrowUp') ty += d; if (e.key === 'ArrowDown') ty -= d;
        clamp(); apply(false);
      }
    });
    var toCorrect = light.querySelector('[data-odo-to-correct]');
    if (toCorrect) toCorrect.addEventListener('click', function () {
      var btn = Array.from(document.querySelectorAll('[data-odo-correct]')).find(function (b) { return data(b).id === current.id; });
      var back = opener;
      light.close();
      if (btn) { showCorrect(btn); opener = back || btn; }
    });
  }

  // ------------------------------------------------------------ correct
  var corr = document.getElementById('odoCorrect');
  function num(v) { var n = parseFloat(String(v || '').replace(/[,\s]/g, '')); return isFinite(n) ? n : null; }
  function fmt(n) { return (Math.round(n * 10) / 10).toLocaleString('en-IN'); }
  function showCorrect(btn) {
    var r = data(btn), f = corr.querySelector('form');
    f.reset(); clearErr(f);
    f.action = r.action;
    f.dataset.current = r.raw;
    setText(corr, 'sub', r.bus + ' · ' + r.kindLabel + ' · ' + r.day);
    setText(corr, 'km', r.km);
    var see = corr.querySelector('[data-odo-see-photo]');
    see.hidden = !r.photo;
    see.onclick = function () { var back = opener; corr.close(); showPhoto(btn); opener = back || btn; };
    diff();
    open(corr, btn);
    var k = f.querySelector('[name=km]'); k.value = r.raw; k.focus(); k.select();
  }
  function diff() {
    var f = corr.querySelector('form'), out = corr.querySelector('[data-odo-diff]');
    var n = num(f.km.value), c = num(f.dataset.current);
    if (n == null || c == null) { out.textContent = ''; return; }
    var d = n - c;
    out.textContent = d === 0 ? T.same : fill(T.diff, { km: (d > 0 ? '+' : '−') + fmt(Math.abs(d)) });
  }
  if (corr) corr.querySelector('[name=km]').addEventListener('input', diff);

  // ------------------------------------------------------------ add a reading
  var add = document.getElementById('odoAdd');
  var readings = {};
  document.querySelectorAll('script.odo-readings').forEach(function (s) {
    try { readings[s.getAttribute('data-bus')] = JSON.parse(s.textContent); } catch (e) {}
  });
  function key(day, kind) { return day + (kind === 'start' ? '0' : '1'); }
  function hint() {
    var f = add.querySelector('form'), out = add.querySelector('[data-odo-hint]');
    var list = readings[f.bus_id.value] || [], day = f.day.value, kind = (f.querySelector('[name=kind]:checked') || {}).value;
    out.className = 'odo-hint';
    if (!day || !kind) { out.textContent = ''; return; }
    if (day > f.day.max) { out.textContent = T.future; out.classList.add('is-bad'); return; }
    var k = key(day, kind), prev = null, next = null, exists = false;
    list.forEach(function (r) {
      var rk = key(r.day, r.kind);
      if (rk === k) exists = true;
      else if (rk < k) prev = r;
      else if (!next) next = r;
    });
    if (exists) { out.textContent = T.exists; out.classList.add('is-bad'); return; }
    var when = function (r) { return (r.kind === 'start' ? T.start_l : T.end_l) + ', ' + r.label; };
    var lines = [[prev ? fill(T.prev, { km: fmt(num(prev.km)), when: when(prev) }) : T.none_before]];
    if (next) lines.push([fill(T.next, { km: fmt(num(next.km)), when: when(next) })]);
    var n = num(f.km.value);
    var pair = list.filter(function (r) { return r.day === day && r.kind !== kind; })[0];
    if (n != null && pair && (kind === 'end' ? n < num(pair.km) : n > num(pair.km))) {
      lines.push([fill(kind === 'end' ? T.end_below : T.start_above, { km: fmt(num(pair.km)) }), 2]);
    } else if (n != null && prev) {
      var d = n - num(prev.km);
      if (d < 0) lines.push([fill(T.below_prev, { km: fmt(-d) }), 1]);
      else if (d > 0 && kind === 'start') lines.push([fill(T.above_prev, { km: fmt(d) }), 1]);
    }
    if (n != null && next && n > num(next.km)) lines.push([T.above_next, 1]);
    out.textContent = '';
    lines.forEach(function (l) {
      var el = document.createElement('div');
      el.textContent = l[0];
      if (l[1]) el.className = l[1] === 2 ? 'is-bad' : 'is-warn';
      out.appendChild(el);
    });
  }
  function showAdd(btn) {
    var f = add.querySelector('form');
    f.reset(); clearErr(f);
    f.bus_id.value = btn.getAttribute('data-bus');
    setText(add, 'sub', btn.getAttribute('data-bus-name'));
    f.day.value = btn.getAttribute('data-day') || f.day.max;
    var kind = btn.getAttribute('data-kind');
    if (!kind) {  // the first empty slot of that day
      var list = readings[f.bus_id.value] || [];
      var has = function (k) { return list.some(function (r) { return r.day === f.day.value && r.kind === k; }); };
      kind = !has('start') ? 'start' : 'end';
    }
    f.querySelectorAll('[name=kind]').forEach(function (r) { r.checked = r.value === kind; });
    syncSeg(f);
    hint();
    open(add, btn);
    f.km.focus();
  }
  function syncSeg(f) { f.querySelectorAll('.odo-kind label').forEach(function (l) { l.classList.toggle('on', l.querySelector('input').checked); }); }
  if (add) {
    var af = add.querySelector('form');
    af.addEventListener('input', hint);
    af.addEventListener('change', function (e) { if (e.target.name === 'kind') syncSeg(af); hint(); });
  }

  // ------------------------------------------------------------ submit (both forms)
  function clearErr(f) {
    var e = f.querySelector('[data-odo-err]'); if (e) { e.hidden = true; e.textContent = ''; }
    f.querySelectorAll('.is-invalid').forEach(function (x) { x.classList.remove('is-invalid'); x.removeAttribute('aria-invalid'); });
  }
  function showErr(f, msg, field) {
    var e = f.querySelector('[data-odo-err]');
    e.textContent = msg; e.hidden = false;
    if (field) { field.classList.add('is-invalid'); field.setAttribute('aria-invalid', 'true'); field.focus(); }
  }
  function check(f) {
    if (f.day && !f.day.value) return [T.need_day, f.day];
    if (f.day && f.day.value > f.day.max) return [T.future, f.day];
    if (f.kind && !f.querySelector('[name=kind]:checked')) return [T.need_kind, f.querySelector('[name=kind]')];
    var n = num(f.km.value);
    if (n == null || n <= 0) return [T.need_km, f.km];
    if (!f.reason.value.trim()) return [T.need_reason, f.reason];
    return null;
  }
  document.querySelectorAll('[data-odo-form]').forEach(function (f) {
    f.addEventListener('submit', function (e) {
      clearErr(f);
      var bad = check(f);
      if (bad) { e.preventDefault(); showErr(f, bad[0], bad[1]); return; }
      if (!window.fetch || !window.FormData) return;
      e.preventDefault();
      var btn = f.querySelector('[type=submit]');
      btn.disabled = true; btn.classList.add('is-busy'); btn.setAttribute('aria-busy', 'true');
      fetch(f.action, { method: 'POST', body: new FormData(f), headers: { 'Accept': 'application/json' }, credentials: 'same-origin' })
        .then(function (res) { return res.json().catch(function () { return { ok: false, error: T.failed }; }); })
        .then(function (j) {
          if (j.ok) {
            var u = new URL(j.url, location.href);
            if (u.pathname + u.search === location.pathname + location.search) { history.replaceState(null, '', u.href); location.reload(); }
            else location.assign(u.href);
            return;
          }
          btn.disabled = false; btn.classList.remove('is-busy'); btn.removeAttribute('aria-busy');
          showErr(f, j.error || T.failed);
        })
        .catch(function () { btn.disabled = false; btn.classList.remove('is-busy'); btn.removeAttribute('aria-busy'); showErr(f, T.failed); });
    });
  });

  // ------------------------------------------------------------ openers
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-odo-photo]'); if (b && light) return showPhoto(b);
    b = e.target.closest('[data-odo-correct]'); if (b && corr) return showCorrect(b);
    b = e.target.closest('[data-odo-add]'); if (b && add) return showAdd(b);
  });

  // The row a change came back to: briefly marked so the eye finds it.
  // The latest day is shown above the history: a change to it comes back there, without opening the history.
  if (location.hash.indexOf('#odo-') === 0) {
    var row = document.getElementById(location.hash.slice(1));
    var m = location.hash.match(/^#odo-(\d+)-(\d{4}-\d{2}-\d{2})$/);
    var latest = m && document.getElementById('odo-latest-' + m[1]);
    var hist = row && row.closest('.odo-hist');
    if (latest && latest.getAttribute('data-day') === m[2]) row = latest;  // the latest day is only on its card
    else if (row && hist && hist.hidden) { var p2 = parts(m[1]); setFilter(p2, 'all'); setOpen(p2, true); }
    else if (row && hist && hist.getAttribute('data-filter') === 'problems' && !row.classList.contains('is-problem')) setFilter(parts(m[1]), 'all');
    if (row) {
      row.scrollIntoView({ block: 'center' });
      row.classList.add('is-just-changed'); setTimeout(function () { row.classList.remove('is-just-changed'); }, 2400);
    }
  }
})();
