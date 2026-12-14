/* Students list: Collect from the row (items 26, 27).
   A row's Collect link opens the Collect fee page itself (payments.collect?embed=1: the same page on a frame without
   the menu) for that student, in a large native <dialog> over the list; on phones a full-screen sheet. showModal keeps
   focus inside and makes the list inert. Esc, the close button and a click outside close it, asking first only when
   the form has input that was not saved. After saving, the page shows the receipt; Done closes the window, the row is
   replaced in place with its new due, a toast confirms and focus goes back to the row's button. Without <dialog> the
   link opens the Collect fee page, which links back to the list with its filters. */
(function () {
  'use strict';
  var dlg = document.getElementById('collectDlg');
  if (!dlg || typeof dlg.showModal !== 'function') return;
  var frame = dlg.querySelector('[data-collect-frame]'), spin = dlg.querySelector('[data-collect-loading]');
  var T = {};
  try { T = JSON.parse(document.getElementById('collectText').textContent); } catch (e) {}
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  var opener = null, studentId = null, busy = false, toast = null;

  function doc() { try { return frame.contentDocument; } catch (e) { return null; } }
  function loading(on) { spin.hidden = !on; frame.classList.toggle('is-loading', on); }

  // Input not yet saved: a field changed from what the page showed, or a page shown again after a refused save
  // (an error or the duplicate warning), whose fields hold what was typed.
  function unsaved() {
    var d = doc();
    if (!d || d.querySelector('[data-collect-view="done"]')) return false;
    if (d.querySelector('[data-collect-unsaved]')) return true;
    var f = d.getElementById('collectForm');
    if (!f) return false;
    return Array.prototype.some.call(f.elements, function (el) {
      if (el.type === 'hidden' || !el.name) return false;
      if (el.type === 'radio' || el.type === 'checkbox') return el.checked !== el.defaultChecked;
      return 'defaultValue' in el && el.value !== el.defaultValue;
    });
  }

  function focusIn(el) {
    try { frame.contentWindow.focus(); } catch (e) {}
    try { el.focus({ preventScroll: false }); } catch (e) { el.focus(); }
  }

  function done(d, view) {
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
    // The toast shows as the window closes: while it is open the modal layer would cover it.
    var kind = view.getAttribute('data-toast-kind');
    toast = [view.getAttribute('data-toast'), kind === 'success' ? 'ok' : (kind || 'ok')];
    var first = view.querySelector('[data-collect-first]') || d.getElementById('collectDoneTitle');
    if (first) focusIn(first);
  }

  frame.addEventListener('load', function () {
    if (!dlg.open) return;
    busy = false;
    var d = doc();
    loading(false);
    if (!d || !d.body) return;  // a browser error page (offline): it says so itself; Close still works
    d.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); requestClose(); }
    });
    d.addEventListener('click', function (e) {
      if (e.target.closest && e.target.closest('[data-collect-close]')) { e.preventDefault(); close(); }
    });
    d.addEventListener('submit', function (e) {
      if (e.defaultPrevented) return;
      busy = true;  // saving: the window stays open until the answer is shown
    });
    var view = d.querySelector('[data-collect-view]');
    var kind = view ? view.getAttribute('data-collect-view') : '';
    if (kind === 'done') return done(d, view);
    var amt = d.getElementById('amt');
    if (amt) { focusIn(amt); if (amt.select) amt.select(); return; }
    var search = d.getElementById('studentSearch');
    if (search) focusIn(search);
  });

  function open(link) {
    opener = link; busy = false; toast = null;
    var tr = link.closest('tr');
    studentId = tr ? tr.getAttribute('data-student') : null;
    loading(true);
    dlg.classList.remove('is-closing');
    frame.src = link.getAttribute('data-collect') + '&back=' + encodeURIComponent(location.pathname + location.search);
    dlg.showModal();
  }

  function requestClose() {
    if (busy || !dlg.open) return;
    if (unsaved() && !window.confirm(T.discard || '')) return;
    close();
  }

  function close() {
    if (!dlg.open || dlg.classList.contains('is-closing')) return;
    var finish = function () {
      dlg.classList.remove('is-closing');
      dlg.close();
      frame.removeAttribute('src');
      try { frame.contentWindow.location.replace('about:blank'); } catch (e) {}
      // Focus goes back to the row the window came from (a fresh row after saving).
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
    if (e.target.closest('[data-collect-close]')) { e.preventDefault(); requestClose(); return; }
    if (e.target === dlg) requestClose();  // the backdrop (the dialog box itself is filled by its bar and frame)
  });
  dlg.addEventListener('cancel', function (e) { e.preventDefault(); requestClose(); });
})();
