/* Notification centre, live (item 21): the top-bar bell and the Notifications page.
   Short polling, not Server-Sent Events: GET /notifications/feed (one small query) every 20 s while the tab is
   visible, never while hidden, at once when the tab comes back, and at once when the service worker receives a
   push (it posts {type: 'notify'} to open pages). No connection is held open on the 1 vCPU server. */
(function () {
  const bell = document.getElementById('bell');
  const page = document.querySelector('[data-live-page]');
  if (!bell && !page) return;
  const POLL_MS = 20000;
  const csrf = (document.querySelector('meta[name=csrf-token]') || {}).content;
  const feedUrl = (bell && bell.dataset.feed) || '/notifications/feed';
  let latest = +((bell && bell.dataset.latest) || (document.getElementById('notifList') || {dataset: {}}).dataset.latest || 0);
  let timer = null, busy = false, panelLoaded = false;

  function setCount(n) {
    if (!bell) return;
    const badge = bell.querySelector('.bell-count'), btn = bell.querySelector('button');
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.hidden = !n;
    btn.setAttribute('aria-label', n ? btn.dataset.labelN.replace('{n}', n) : btn.dataset.label0);
  }

  async function loadPanel() {
    const body = bell.querySelector('.bell-body');
    try {
      const r = await fetch(bell.dataset.panel, {credentials: 'same-origin', headers: {'X-Requested-With': 'fetch'}});
      if (r.ok) { body.innerHTML = await r.text(); panelLoaded = true; }
    } catch (e) { /* offline: keep what is shown */ }
  }

  async function refreshPage(force) {
    if (!page) return;
    const atTop = window.scrollY < 120;
    const params = new URLSearchParams(location.search);
    if (params.get('before')) return;  // an older page: leave it alone
    if (!force && !atTop) { document.getElementById('notifNew').hidden = false; return; }
    params.set('part', 'list');
    const [list, today] = await Promise.all([
      fetch(location.pathname + '?' + params, {credentials: 'same-origin'}).then(r => r.ok ? r.text() : null),
      fetch(location.pathname + '?part=today', {credentials: 'same-origin'}).then(r => r.ok ? r.text() : null)]);
    if (list) document.getElementById('notifList').outerHTML = list;
    if (today) document.getElementById('notifToday').outerHTML = today;
    document.getElementById('notifNew').hidden = true;
  }

  async function poll() {
    if (busy || document.visibilityState !== 'visible') return;
    busy = true;
    try {
      const r = await fetch(feedUrl, {credentials: 'same-origin', cache: 'no-store'});
      if (r.ok) {
        const d = await r.json();
        setCount(d.unread);
        if (d.latest > latest) {
          latest = d.latest;
          if (bell && bell.querySelector('.bell-panel.show')) loadPanel(); else panelLoaded = false;
          refreshPage(false);
        }
      }
    } catch (e) { /* offline or signed out: try again later */ }
    busy = false;
  }

  function schedule() {
    clearInterval(timer);
    if (document.visibilityState === 'visible') timer = setInterval(poll, POLL_MS);
  }
  document.addEventListener('visibilitychange', () => { schedule(); if (document.visibilityState === 'visible') poll(); });
  schedule();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('message', e => { if (e.data && e.data.type === 'notify') poll(); });
  }

  if (bell) bell.addEventListener('show.bs.dropdown', () => { if (!panelLoaded) loadPanel(); });

  const post = url => fetch(url, {method: 'POST', credentials: 'same-origin',
    headers: {'X-CSRFToken': csrf, 'X-Requested-With': 'fetch'}}).then(r => r.ok ? r.json() : null);

  document.addEventListener('click', async e => {
    const one = e.target.closest('[data-read]');
    if (one) {
      e.preventDefault();
      const d = await post(one.dataset.read);
      if (d) {
        const id = one.closest('.nitem').dataset.id;
        document.querySelectorAll('.nitem[data-id="' + id + '"]').forEach(li => {
          li.classList.remove('unread'); const b = li.querySelector('[data-read]'); if (b) b.remove(); });
        setCount(d.unread);
      }
      return;
    }
    const all = e.target.closest('[data-read-all]');
    if (all) {
      e.preventDefault();
      const d = await post(all.dataset.readAll);
      if (d) {
        document.querySelectorAll('.nitem.unread').forEach(li => { li.classList.remove('unread'); const b = li.querySelector('[data-read]'); if (b) b.remove(); });
        setCount(0); all.remove();
      }
      return;
    }
    if (e.target.closest('#notifNew')) { await refreshPage(true); window.scrollTo({top: 0, behavior: 'smooth'}); }
  });

  // Settings > Notifications: a category switched off greys out its events; iPhone/iPad hint outside the Home Screen app.
  document.querySelectorAll('.ns-cat').forEach(fs => {
    const sw = fs.querySelector('legend input');
    const sync = () => fs.classList.toggle('off', !sw.checked);
    sw.addEventListener('change', sync); sync();
  });
  const hint = document.querySelector('.ios-hint');
  if (hint) {
    const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const standalone = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
    hint.hidden = !(ios && !standalone);
  }
})();
