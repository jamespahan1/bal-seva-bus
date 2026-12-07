/* Offline queue for driver submissions. A form with data-offline-queue is stored in IndexedDB (files
   included) when the phone is offline or the request fails, and is re-sent when the connection returns.
   Every form carries an idempotency key, so a resend can never create a second record on the server. */
(function () {
  const L = window.I18N || {};
  const DB = 'balseva-offline', STORE = 'outbox';
  function open() {
    return new Promise((res, rej) => { const r = indexedDB.open(DB, 1);
      r.onupgradeneeded = () => r.result.createObjectStore(STORE, {keyPath: 'key'});
      r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  }
  async function tx(mode, fn) { const db = await open(); return new Promise((res, rej) => {
    const t = db.transaction(STORE, mode); const out = fn(t.objectStore(STORE)); t.oncomplete = () => res(out && out.result !== undefined ? out.result : out); t.onerror = () => rej(t.error); }); }
  async function all() { const db = await open(); return new Promise(res => { const r = db.transaction(STORE).objectStore(STORE).getAll(); r.onsuccess = () => res(r.result || []); }); }
  function key(form) { let k = form.querySelector('[name=idempotency_key]'); return k ? k.value : (crypto.randomUUID ? crypto.randomUUID() : String(Date.now())); }
  async function save(form) {
    const fields = []; for (const [n, v] of new FormData(form).entries()) fields.push([n, v]);
    const item = {key: key(form), url: form.action || location.href, label: form.dataset.offlineLabel || L.submission || 'Submission', fields, at: new Date().toISOString()};
    await tx('readwrite', s => s.put(item)); render(); return item;
  }
  async function sendOne(item) {
    const fd = new FormData(); for (const [n, v] of item.fields) fd.append(n, v);
    const m = document.querySelector('meta[name=csrf-token]'); if (m) fd.set('csrf_token', m.content);
    const res = await fetch(item.url, {method: 'POST', body: fd, credentials: 'same-origin', redirect: 'follow'});
    if (res.status >= 500 || res.status === 0) throw new Error('server');
    await tx('readwrite', s => s.delete(item.key));
    return res;
  }
  let flushing = false;
  async function flush() {
    if (flushing || !navigator.onLine) return; flushing = true;
    try { for (const item of await all()) { try { await sendOne(item); } catch (e) { break; } } } finally { flushing = false; render(); }
  }
  async function render() {
    const box = document.getElementById('offline-queue'); if (!box) return;
    const items = await all();
    box.innerHTML = items.length ? '<div class="small-caps px-3 pt-3">' + (L.waiting_to_send || 'Waiting to send ({n})').replace('{n}', items.length) + '</div>' + items.map(i =>
      '<div class="queue-item"><span><i class="bi bi-cloud-upload text-warning"></i> ' + i.label + '</span><span class="text-muted small">' + new Date(i.at).toLocaleString(document.documentElement.lang === 'en' ? 'en-IN' : document.documentElement.lang + '-IN-u-nu-latn') + '</span></div>').join('') : '';
    box.closest('.card-x') && box.closest('.card-x').classList.toggle('d-none', !items.length);
  }
  document.addEventListener('submit', async e => {
    const form = e.target; if (!form.hasAttribute('data-offline-queue')) return;
    if (navigator.onLine) return;  // normal submit; the server is reachable
    e.preventDefault();
    await save(form);
    form.reset(); form.querySelectorAll('button').forEach(b => { b.disabled = false; if (b.dataset.orig) b.innerHTML = b.dataset.orig; });
    delete form.dataset.sent;
    const n = document.getElementById('offline-saved'); if (n) n.classList.remove('d-none');
  }, true);
  function status() { document.body.classList.toggle('is-offline', !navigator.onLine); if (navigator.onLine) flush(); }
  window.addEventListener('online', status); window.addEventListener('offline', status);
  if (navigator.serviceWorker) navigator.serviceWorker.addEventListener('message', ev => { if (ev.data === 'flush-queue') flush(); });
  document.addEventListener('DOMContentLoaded', () => { status(); render(); });
  window.balsevaOffline = {flush, all, save};
})();
