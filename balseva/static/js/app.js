(function () {
  var L = window.I18N || {};
  // Sidebar: collapsible on desktop (remembered), off-canvas on mobile.
  var body = document.body;
  try { if (localStorage.getItem('sidebar-mini') === '1') body.classList.add('sidebar-mini'); } catch (e) {}
  var t = document.getElementById('sidebarToggle');
  if (t) t.addEventListener('click', function () {
    if (window.matchMedia('(max-width: 991.98px)').matches) { body.classList.toggle('sidebar-open'); return; }
    body.classList.toggle('sidebar-mini');
    try { localStorage.setItem('sidebar-mini', body.classList.contains('sidebar-mini') ? '1' : '0'); } catch (e) {}
  });
  // Topbar: near-opaque once content scrolls under it (replaces a costly backdrop blur).
  // An IntersectionObserver on a marker at the top of the page: no scroll listener at all.
  if ('IntersectionObserver' in window) {
    var mark = document.createElement('div');
    mark.setAttribute('aria-hidden', 'true');
    mark.style.cssText = 'position:absolute;top:0;left:0;width:1px;height:12px;pointer-events:none;visibility:hidden';
    body.prepend(mark);
    new IntersectionObserver(function (e) { body.classList.toggle('scrolled', !e[e.length - 1].isIntersecting); }).observe(mark);
  }
  // Theme switch (Light / Dark / System): applied at once by the head script's BalSevaTheme, kept on this
  // device (localStorage) and, signed in, saved on the user so other devices follow.
  var markTheme = function () {
    var p = window.BalSevaTheme ? window.BalSevaTheme.pref : 'system';
    document.querySelectorAll('[data-theme-choice]').forEach(function (b) {
      var on = b.getAttribute('data-theme-choice') === p;
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  };
  markTheme();
  document.documentElement.addEventListener('themechange', markTheme);
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-theme-choice]');
    if (!b || !window.BalSevaTheme) return;
    var p = b.getAttribute('data-theme-choice'), box = b.closest('[data-theme-url]');
    window.BalSevaTheme.set(p);
    var m = document.querySelector('meta[name="csrf-token"]');
    if (box && m && window.fetch) fetch(box.getAttribute('data-theme-url'), {
      method: 'POST', credentials: 'same-origin',
      headers: { 'X-CSRFToken': m.content, 'Content-Type': 'application/x-www-form-urlencoded' },
      body: 'theme=' + encodeURIComponent(p)
    }).catch(function () {});
  });
  // Flash toasts: success/info hide after 6 s; errors stay until dismissed.
  document.querySelectorAll('.toast-x[data-autohide="yes"]').forEach(function (t) {
    setTimeout(function () { t.classList.add('hide'); setTimeout(function () { t.remove(); }, 260); }, 6000);
  });
  // CSRF header for HTMX requests.
  document.body.addEventListener('htmx:configRequest', function (evt) {
    var m = document.querySelector('meta[name="csrf-token"]');
    if (m) evt.detail.headers['X-CSRFToken'] = m.content;
  });
  // Prevent double submits on forms marked data-once.
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (f.hasAttribute('data-once')) {
      if (f.dataset.sent) { e.preventDefault(); return; }
      f.dataset.sent = '1';
      f.querySelectorAll('button[type=submit],button:not([type])').forEach(function (b) { b.disabled = true; b.dataset.orig = b.innerHTML; b.innerHTML = '<span class="spinner-border spinner-border-sm"></span> ' + (L.saving || 'Saving…'); });
    }
  });
  // Confirm prompts.
  document.addEventListener('click', function (e) {
    var el = e.target.closest('[data-confirm]');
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
})();
