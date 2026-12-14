(function () {
  var L = window.I18N || {};
  var root = document.documentElement, body = document.body;
  var desktop = window.matchMedia('(min-width: 992px)');

  // ---------------------------------------------------------------- Sidebar
  // Desktop: full menu or icon rail (remembered; the head script applies it before first paint).
  // Phone: an off-canvas drawer with the same grouped menu.
  var sidebar = document.getElementById('sidebar'), toggle = document.getElementById('sidebarToggle');
  var backdrop = document.getElementById('sidebarBackdrop'), fly = document.getElementById('navFly');
  var mini = function () { return desktop.matches && root.classList.contains('sidebar-mini'); };
  var setDrawer = function (open) {
    body.classList.toggle('sidebar-open', open);
    if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) { var a = sidebar.querySelector('.nav-link.active, .nav-top.active, .nav-sec-btn'); if (a) a.focus({ preventScroll: true }); }
  };
  if (toggle) {
    toggle.setAttribute('aria-expanded', desktop.matches ? String(!root.classList.contains('sidebar-mini')) : 'false');
    toggle.addEventListener('click', function () {
      if (!desktop.matches) { setDrawer(!body.classList.contains('sidebar-open')); return; }
      var on = root.classList.toggle('sidebar-mini');
      toggle.setAttribute('aria-expanded', on ? 'false' : 'true');
      closeFly();
      try { localStorage.setItem('sidebar-mini', on ? '1' : '0'); } catch (e) {}
    });
  }
  if (backdrop) backdrop.addEventListener('click', function () { setDrawer(false); });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    if (fly && !fly.hidden) { var b = flyFor; closeFly(); if (b) b.focus(); }
    else if (body.classList.contains('sidebar-open')) { setDrawer(false); if (toggle) toggle.focus(); }
  });

  // Sections open and close independently, each only by its own header, and stay as left in this browser
  // ('nav-open' in localStorage; base.html applies it before first paint). Only a click animates the opening.
  var secs = sidebar ? Array.prototype.slice.call(sidebar.querySelectorAll('.nav-sec')) : [];
  var setOpen = function (sec, open) {
    sec.classList.toggle('open', open);
    sec.classList.toggle('anim', open);
    sec.querySelector('.nav-sec-btn').setAttribute('aria-expanded', open ? 'true' : 'false');
    var st = {};
    try { st = JSON.parse(localStorage.getItem('nav-open') || '{}') || {}; } catch (e) {}
    st[sec.getAttribute('data-sec')] = open;
    try { localStorage.setItem('nav-open', JSON.stringify(st)); } catch (e) {}
  };
  secs.forEach(function (sec) {
    var btn = sec.querySelector('.nav-sec-btn');
    btn.addEventListener('click', function () {
      if (mini()) { flyFor === btn && !fly.hidden ? closeFly() : openFly(btn, true); return; }
      setOpen(sec, !sec.classList.contains('open'));
    });
    // Collapsed rail: hover (with a short intent delay) or keyboard opens the section's flyout.
    btn.addEventListener('mouseenter', function () { if (mini()) { clearTimeout(hideT); clearTimeout(showT); showT = setTimeout(function () { openFly(btn, false); }, fly.hidden ? 120 : 0); } });
    btn.addEventListener('mouseleave', function () { clearTimeout(showT); if (mini()) hideSoon(); });
    btn.addEventListener('keydown', function (e) {
      if (mini() && (e.key === 'ArrowRight' || e.key === 'ArrowDown')) { e.preventDefault(); openFly(btn, true); }
    });
  });
  // Keyboard: Up/Down move between the menu's section buttons and links.
  if (sidebar) sidebar.addEventListener('keydown', function (e) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    if (mini()) return;
    var items = Array.prototype.filter.call(sidebar.querySelectorAll('.nav-top, .nav-sec-btn, .nav-sec.open .nav-link'), function (el) { return el.offsetParent !== null; });
    var i = items.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    var n = items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length];
    if (n) n.focus();
  });

  // The flyout (collapsed rail only): a copy of the section's links in a small fixed glass panel.
  var flyFor = null, showT = 0, hideT = 0;
  function openFly(btn, focusFirst) {
    var sec = btn.closest('.nav-sec'), sub = sec.querySelector('.nav-sub');
    if (flyFor && flyFor !== btn) flyFor.setAttribute('aria-expanded', 'false');
    fly.innerHTML = '';
    var h = document.createElement('div'); h.className = 'fly-h'; h.textContent = btn.getAttribute('data-label');
    fly.appendChild(h);
    Array.prototype.forEach.call(sub.querySelectorAll('.nav-link'), function (a) {
      var c = a.cloneNode(true); c.setAttribute('role', 'menuitem'); fly.appendChild(c);
    });
    fly.setAttribute('aria-label', btn.getAttribute('data-label'));
    var r = btn.getBoundingClientRect();
    fly.hidden = false;
    var top = Math.max(8, Math.min(r.top - 6, window.innerHeight - fly.offsetHeight - 8));
    fly.style.left = (sidebar.getBoundingClientRect().right + 8) + 'px';
    fly.style.top = top + 'px';
    flyFor = btn; btn.setAttribute('aria-expanded', 'true');
    if (focusFirst) { var f = fly.querySelector('.nav-link'); if (f) f.focus(); }
  }
  function closeFly() {
    if (!fly || fly.hidden) return;
    fly.hidden = true;
    if (flyFor) flyFor.setAttribute('aria-expanded', flyFor.closest('.nav-sec').classList.contains('open') ? 'true' : 'false');
    flyFor = null;
  }
  function hideSoon() { clearTimeout(hideT); hideT = setTimeout(closeFly, 160); }
  if (fly) {
    fly.addEventListener('mouseenter', function () { clearTimeout(hideT); });
    fly.addEventListener('mouseleave', hideSoon);
    fly.addEventListener('keydown', function (e) {
      var links = Array.prototype.slice.call(fly.querySelectorAll('.nav-link')), i = links.indexOf(document.activeElement);
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); var n = links[(i + (e.key === 'ArrowDown' ? 1 : links.length - 1)) % links.length]; if (n) n.focus(); }
      if (e.key === 'ArrowLeft' || e.key === 'Tab') { var b = flyFor; closeFly(); if (b && e.key === 'ArrowLeft') { e.preventDefault(); b.focus(); } }
    });
    document.addEventListener('click', function (e) { if (!fly.hidden && !fly.contains(e.target) && !(flyFor && flyFor.contains(e.target))) closeFly(); });
  }
  desktop.addEventListener && desktop.addEventListener('change', function () { closeFly(); body.classList.remove('sidebar-open'); });

  // Topbar: near-opaque once content scrolls under it. An IntersectionObserver, no scroll listener.
  if ('IntersectionObserver' in window) {
    var mark = document.createElement('div');
    mark.setAttribute('aria-hidden', 'true');
    mark.style.cssText = 'position:absolute;top:0;left:0;width:1px;height:12px;pointer-events:none;visibility:hidden';
    body.prepend(mark);
    new IntersectionObserver(function (e) { body.classList.toggle('scrolled', !e[e.length - 1].isIntersecting); }).observe(mark);
  }

  // ---------------------------------------------------------------- Palette and theme
  // Applied at once by the head script's BalSevaTheme (charts follow via `themechange`), kept on this device
  // (localStorage) and, signed in, saved on the user so other devices follow.
  var csrf = function () { var m = document.querySelector('meta[name="csrf-token"]'); return m ? m.content : ''; };
  var save = function (url, field, value) {
    if (!url || !window.fetch) return;
    fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf(), 'Content-Type': 'application/x-www-form-urlencoded' },
      body: field + '=' + encodeURIComponent(value) }).catch(function () {});
  };
  var markSwitches = function () {
    var T = window.BalSevaTheme || { pref: 'system', palette: 'bus' };
    document.querySelectorAll('[data-theme-choice]').forEach(function (b) {
      var on = b.getAttribute('data-theme-choice') === T.pref;
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    document.querySelectorAll('[data-palette-choice]').forEach(function (b) {
      var on = b.getAttribute('data-palette-choice') === T.palette;
      b.classList.toggle('on', on); b.setAttribute(b.getAttribute('role') === 'radio' ? 'aria-checked' : 'aria-pressed', on ? 'true' : 'false');
    });
  };
  markSwitches();
  root.addEventListener('themechange', markSwitches);
  var themeUrl = (document.querySelector('[data-theme-url]') || {}).getAttribute ? document.querySelector('[data-theme-url]').getAttribute('data-theme-url') : null;
  var palUrl = (document.querySelector('[data-palette-url]') || {}).getAttribute ? document.querySelector('[data-palette-url]').getAttribute('data-palette-url') : null;
  document.addEventListener('click', function (e) {
    if (!window.BalSevaTheme || !e.target.closest) return;
    var b = e.target.closest('[data-theme-choice]');
    if (b) { e.preventDefault(); var p = b.getAttribute('data-theme-choice'); window.BalSevaTheme.set(p); save(themeUrl, 'theme', p); return; }
    b = e.target.closest('[data-palette-choice]');
    if (b) { e.preventDefault(); var pl = b.getAttribute('data-palette-choice'); window.BalSevaTheme.set(null, pl); save(palUrl, 'palette', pl); return; }
    if (e.target.closest('#themeQuick')) {
      var next = window.BalSevaTheme.theme === 'dark' ? 'light' : 'dark';
      window.BalSevaTheme.set(next); save(themeUrl, 'theme', next);
    }
  });

  // Phones: the account menu's Appearance row opens a bottom sheet. Close the menu as it opens; when it closes, focus
  // goes back to the avatar button (the row it came from is hidden with the menu).
  var sheet = document.getElementById('appearanceSheet');
  if (sheet) {
    var userBtn = document.querySelector('.user-btn');
    sheet.addEventListener('show.bs.offcanvas', function () {
      if (userBtn && window.bootstrap) { var dd = bootstrap.Dropdown.getInstance(userBtn); if (dd) dd.hide(); }
    });
    sheet.addEventListener('hidden.bs.offcanvas', function () { if (userBtn) userBtn.focus(); });
  }

  // "/" focuses the top bar search (unless typing in a field already).
  document.addEventListener('keydown', function (e) {
    if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
    var t = e.target, s = document.getElementById('topSearch');
    if (!s || (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)))) return;
    e.preventDefault(); s.focus();
  });

  // ---------------------------------------------------------------- Feedback
  // Flash toasts: success/info hide after 6 s; errors stay until dismissed.
  var wireToast = function (t) {
    var hide = function () { t.classList.add('hide'); setTimeout(function () { t.remove(); }, 260); };
    var x = t.querySelector('.x'); if (x) x.addEventListener('click', hide);
    if (t.getAttribute('data-autohide') === 'yes') setTimeout(hide, 6000);
  };
  document.querySelectorAll('.toast-x').forEach(wireToast);
  // The same toast from script (kind: ok | info | warn | err), for actions that save without a page load.
  window.BalSevaToast = function (msg, kind) {
    kind = kind || 'ok';
    var stack = document.querySelector('.toast-stack');
    if (!stack) {
      stack = document.createElement('div'); stack.className = 'toast-stack';
      stack.setAttribute('role', 'status'); stack.setAttribute('aria-live', 'polite');
      body.appendChild(stack);
    }
    var t = document.createElement('div');
    t.className = 'toast-x ' + kind; t.setAttribute('data-autohide', kind === 'err' ? 'no' : 'yes');
    t.innerHTML = '<span class="ti"><i class="bi ' + (kind === 'ok' ? 'bi-check-lg' : kind === 'info' ? 'bi-info-lg' : 'bi-exclamation-lg') +
      '"></i></span><div class="flex-grow-1"></div><button type="button" class="x">&times;</button>';
    t.querySelector('.flex-grow-1').textContent = msg;
    t.querySelector('.x').setAttribute('aria-label', L.dismiss || 'Dismiss');
    stack.appendChild(t); wireToast(t);
  };
  // CSRF header for HTMX requests.
  body.addEventListener('htmx:configRequest', function (evt) { evt.detail.headers['X-CSRFToken'] = csrf(); });
  // Prevent double submits on forms marked data-once.
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (f.hasAttribute('data-once')) {
      if (f.dataset.sent) { e.preventDefault(); return; }
      f.dataset.sent = '1';
      f.querySelectorAll('button[type=submit],button:not([type])').forEach(function (b) { b.disabled = true; b.dataset.orig = b.innerHTML; b.innerHTML = '<span class="spinner-border spinner-border-sm"></span> ' + (L.saving || 'Saving…'); });
    }
  });
  // Settings > Data reset: the button works only once the confirmation words are typed exactly (the server checks too).
  document.querySelectorAll('.dz-phrase-input').forEach(function (inp) {
    var btn = inp.form && inp.form.querySelector('button');
    if (!btn || btn.disabled) return;
    var sync = function () { btn.disabled = inp.value.replace(/\s+/g, ' ').trim() !== inp.getAttribute('data-phrase'); };
    inp.addEventListener('input', sync);
    sync();
  });
  // Confirm prompts.
  document.addEventListener('click', function (e) {
    var el = e.target.closest && e.target.closest('[data-confirm]');
    if (el && !confirm(el.getAttribute('data-confirm'))) e.preventDefault();
  });
  // Bulk grid keyboard navigation: Enter/ArrowDown = next row, ArrowUp = previous row.
  document.addEventListener('keydown', function (e) {
    var inp = e.target;
    if (!inp.classList || !inp.classList.contains('grid-input')) return;
    var cell = inp.closest('td'), row = inp.closest('tr');
    if (!cell || !row) return;
    var idx = Array.prototype.indexOf.call(row.children, cell), target = null;
    if (e.key === 'Enter' || e.key === 'ArrowDown') target = row.nextElementSibling;
    else if (e.key === 'ArrowUp') target = row.previousElementSibling;
    if (!target && e.key !== 'Enter') return;
    if (e.key === 'Enter' || e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      inp.dispatchEvent(new Event('change', { bubbles: true }));
      if (target) { var next = target.children[idx] && target.children[idx].querySelector('input'); if (next) { next.focus(); next.select(); } }
    }
  });
  // ---------------------------------------------------------------- Photo fields (macro photo_pick)
  // "Take photo" (camera) and "Choose from gallery" (library / files). Only the gallery input has the field name;
  // a camera shot is copied into it (added to the list for a multi-file field) so one field is sent as before.
  // Status line: file name (or count) and size, like the old single input.
  document.querySelectorAll('[data-photo-pick]').forEach(function (box) {
    var main = box.querySelector('input[name]'), cam = box.querySelector('[data-pp-camera]');
    var status = box.querySelector('[data-pp-status]');
    if (!main) return;
    var fieldName = main.name;
    function show() {
      var src = box.querySelector('input[name]') || main, fs = src.files || [], bytes = 0;
      for (var i = 0; i < fs.length; i++) bytes += fs[i].size;
      box.classList.toggle('has-file', fs.length > 0);
      if (!status) return;
      status.textContent = !fs.length ? (status.getAttribute('data-hint') || '')
        : (fs.length === 1 ? fs[0].name : (L.n_files || '{n} files').replace('{n}', fs.length)) + ' · ' + Math.round(bytes / 1024) + ' ' + (L.kb || 'KB');
    }
    main.addEventListener('change', function () {
      if (cam && cam.name) { cam.removeAttribute('name'); cam.value = ''; main.name = fieldName; }  // see the fallback below
      show();
    });
    if (cam) cam.addEventListener('change', function () {
      if (!cam.files || !cam.files.length) return;
      try {
        var dt = new DataTransfer(), i;
        if (main.multiple) for (i = 0; i < main.files.length; i++) dt.items.add(main.files[i]);
        for (i = 0; i < cam.files.length; i++) dt.items.add(cam.files[i]);
        main.files = dt.files;
        cam.value = '';
        main.dispatchEvent(new Event('change', { bubbles: true }));
      } catch (e) {  // no DataTransfer (old browser): send the camera input itself under the field name
        main.value = ''; main.removeAttribute('name'); cam.name = fieldName;
        if (main.required) { main.required = false; cam.required = true; }
        show();
      }
    });
    var form = box.closest('form');
    if (form) form.addEventListener('reset', function () { setTimeout(show, 0); });
  });
})();
