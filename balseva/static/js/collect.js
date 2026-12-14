/* Students list: Collect from the row (item 26).
   A row's Collect link opens the counter collect form for that student in a native <dialog> (showModal: focus stays
   inside, Esc closes, the list behind is inert). The form and the saved receipt come from payments.collect?embed=1,
   so saving goes through the one payment path. After saving, the dialog shows the receipt (print, download, share),
   the row is replaced in place with its new due, and a toast confirms. Without <dialog> or fetch the link opens the
   Collect fee page, which links back to the list with its filters. */
(function () {
  'use strict';
  var dlg = document.getElementById('collectDlg');
  if (!dlg || typeof dlg.showModal !== 'function' || !window.fetch || !window.FormData) return;
  var box = dlg.querySelector('[data-collect-body]');
  var T = {};
  try { T = JSON.parse(document.getElementById('collectText').textContent); } catch (e) {}
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  var opener = null, studentId = null, busy = false, toast = null;
  var csrf = function () { var m = document.querySelector('meta[name="csrf-token"]'); return m ? m.content : ''; };
  var hdrs = function () { return { 'HX-Request': 'true', 'X-CSRFToken': csrf() }; };

  function loading() {
    box.innerHTML = '<div class="collect-loading" role="status"><span class="spinner-border spinner-border-sm" aria-hidden="true"></span> </div>';
    box.firstChild.appendChild(document.createTextNode(T.loading || ''));
  }
  function problem(msg) {
    box.innerHTML = '<div data-collect-view="error"><div class="odo-dlg-head"><div><h3 id="collectDlgTitle"></h3></div>' +
      '<button type="button" class="btn-close" data-collect-close></button></div>' +
      '<div class="odo-dlg-body"><div class="odo-err" role="alert"></div></div>' +
      '<div class="odo-dlg-foot"><button type="button" class="btn btn-ghost" data-collect-close></button></div></div>';
    box.querySelector('h3').textContent = T.title || '';
    box.querySelector('.btn-close').setAttribute('aria-label', T.close || 'Close');
    box.querySelector('.odo-dlg-foot .btn').textContent = T.close || 'Close';
    box.querySelector('.odo-err').textContent = msg || T.error || '';
    box.querySelector('.odo-dlg-foot .btn').focus();
  }

  function show(html, status) {
    if (html.indexOf('data-collect-view') < 0) {  // the app's guard (plain text) or an unexpected page
      var plain = html.length < 400 && html.indexOf('<') < 0;
      return problem(plain ? html : (status >= 500 || status === 0 ? T.error : (T.error || '')));
    }
    box.innerHTML = html;
    var view = box.querySelector('[data-collect-view]');
    if (view.getAttribute('data-collect-view') === 'done') return done(view);
    var amt = box.querySelector('#cdAmt');  // errors are role=alert, so they are read out while focus is here
    if (amt) { amt.focus(); if (amt.select) amt.select(); }
    else { var c = box.querySelector('.odo-dlg-foot [data-collect-close]'); if (c) c.focus(); }
  }

  function done(view) {
    var tpl = view.querySelector('template[data-collect-row]');
    var row = document.getElementById('stu-' + view.getAttribute('data-student'));
    if (tpl && row) {
      var tmp = document.createElement('tbody');
      tmp.innerHTML = tpl.innerHTML.trim();
      var fresh = tmp.querySelector('tr');
      if (fresh) {
        row.replaceWith(fresh);
        fresh.classList.add('is-just-changed');
        setTimeout(function () { fresh.classList.remove('is-just-changed'); }, reduce ? 0 : 2400);
      }
    }
    // The toast shows as the dialog closes: while it is open the modal layer would cover it.
    var kind = view.getAttribute('data-toast-kind');
    toast = [view.getAttribute('data-toast'), kind === 'success' ? 'ok' : (kind || 'ok')];
    var first = view.querySelector('[data-collect-first]') || view.querySelector('h3');
    if (first) first.focus();
  }

  function open(link) {
    opener = link; busy = false; toast = null;
    studentId = (link.closest('tr') || {}).getAttribute ? link.closest('tr').getAttribute('data-student') : null;
    loading();
    dlg.classList.remove('is-closing');
    dlg.showModal();
    var url = link.getAttribute('data-collect') + '&back=' + encodeURIComponent(location.pathname + location.search);
    fetch(url, { credentials: 'same-origin', headers: hdrs() })
      .then(function (r) { return r.text().then(function (t) { show(t, r.status); }); })
      .catch(function () { problem(T.error); });
  }

  function close() {
    if (!dlg.open || dlg.classList.contains('is-closing')) return;
    var finish = function () {
      dlg.classList.remove('is-closing');
      dlg.close();
      box.innerHTML = '';
      // Focus goes back to the row the dialog came from (a fresh row after saving).
      var target = opener && document.body.contains(opener) ? opener : null;
      if (!target && studentId) {
        var row = document.getElementById('stu-' + studentId);
        if (row) target = row.querySelector('.collect-btn') || row.querySelector('a');
      }
      if (target) { try { target.focus({ preventScroll: true }); } catch (e) { target.focus(); } }
      if (toast && window.BalSevaToast) window.BalSevaToast(toast[0], toast[1]);
      toast = null;
    };
    if (reduce) return finish();
    dlg.classList.add('is-closing');
    setTimeout(finish, 200);
  }

  document.addEventListener('click', function (e) {
    var link = e.target.closest && e.target.closest('a[data-collect]');
    if (!link || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    open(link);
  });
  dlg.addEventListener('click', function (e) {
    if (e.target.closest('[data-collect-close]')) { e.preventDefault(); close(); return; }
    // A click on the backdrop closes the dialog only once nothing can be lost (receipt shown or an error).
    if (e.target === dlg && !box.querySelector('[data-collect-form]')) close();
  });
  dlg.addEventListener('cancel', function (e) { e.preventDefault(); if (!busy) close(); });

  dlg.addEventListener('submit', function (e) {
    var form = e.target.closest('[data-collect-form]');
    if (!form) return;
    e.preventDefault();
    if (busy) return;
    busy = true;
    var btn = form.querySelector('button[type=submit]');
    if (btn) { btn.disabled = true; btn.classList.add('is-busy'); btn.setAttribute('aria-busy', 'true'); }
    fetch(form.getAttribute('action'), { method: 'POST', credentials: 'same-origin', headers: hdrs(), body: new FormData(form) })
      .then(function (r) { return r.text().then(function (t) { busy = false; show(t, r.status); }); })
      .catch(function () {
        busy = false;
        if (btn) { btn.disabled = false; btn.classList.remove('is-busy'); btn.removeAttribute('aria-busy'); }
        var err = form.querySelector('[data-collect-net]');
        if (!err) {
          err = document.createElement('div'); err.className = 'odo-err'; err.setAttribute('role', 'alert'); err.setAttribute('data-collect-net', '');
          form.querySelector('.odo-dlg-body').appendChild(err);
        }
        err.textContent = T.error || '';
      });
  });
})();
