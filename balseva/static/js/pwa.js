/* Service worker registration, Android install prompt, and Web Push opt-in. */
(function () {
  const L = window.I18N || {};
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js', {scope: '/'}).catch(() => {}));
  }
  let deferred = null;
  const install = document.getElementById('installBtn');
  window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); deferred = e; if (install) install.classList.remove('d-none'); });
  if (install) install.addEventListener('click', async () => { if (!deferred) return; deferred.prompt(); await deferred.userChoice; deferred = null; install.classList.add('d-none'); });
  window.addEventListener('appinstalled', () => install && install.classList.add('d-none'));

  function b64ToBytes(b64) { const pad = '='.repeat((4 - b64.length % 4) % 4); const raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
    return Uint8Array.from(raw, c => c.charCodeAt(0)); }
  async function enablePush() {
    const msg = t => { const el = document.getElementById('pushStatus'); if (el) el.textContent = t; else alert(t); };
    if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
      msg(L.push_unsupported || 'This browser cannot show notifications. On iPhone, first add the app to the Home Screen (Share > Add to Home Screen).'); return;
    }
    const keyRes = await fetch('/push/key', {credentials: 'same-origin'}); const {publicKey} = await keyRes.json();
    if (!publicKey) { msg(L.push_not_setup || 'Notifications are not set up on the server yet.'); return; }
    const perm = await Notification.requestPermission(); if (perm !== 'granted') { msg(L.push_denied || 'Notifications were not allowed.'); return; }
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: b64ToBytes(publicKey)});
    const csrf = document.querySelector('meta[name=csrf-token]').content;
    const r = await fetch('/push/subscribe', {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf}, body: JSON.stringify(sub)});
    const out = await r.json(); msg(out.ok ? (L.push_on || 'Notifications are on for this device.') : (out.reason || L.push_failed || 'Could not turn on notifications.'));
    document.querySelectorAll('.push-card').forEach(c => c.classList.add('d-none'));
  }
  document.addEventListener('click', e => { if (e.target.closest('#pushBtn, .push-enable')) { e.preventDefault(); enablePush(); } });
  document.addEventListener('DOMContentLoaded', () => {
    if ('Notification' in window && Notification.permission === 'granted') document.querySelectorAll('.push-card').forEach(c => c.classList.add('d-none'));
  });
})();
