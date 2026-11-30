/* Mockup-only helper: injects the admin sidebar + topbar (mirrors base.html)
   or the driver phone chrome, so each screen file holds only its content. */
(function () {
  var b = document.body, q = new URLSearchParams(location.search);
  if (q.get('mini') === '1') b.classList.add('sidebar-mini');
  var active = b.dataset.active || '', title = b.dataset.title || '', crumb = b.dataset.crumb || '';
  function link(key, icon, label, count) {
    return '<a class="side-link' + (key === active ? ' active' : '') + '" href="#"><i class="bi bi-' + icon + '"></i><span>' + label + '</span>' +
      (count ? '<span class="count">' + count + '</span>' : '') + '</a>';
  }
  function group(t, links) { return '<div class="nav-group"><div class="nav-group-title">' + t + '</div>' + links.join('') + '</div>'; }
  if (b.dataset.shell === 'admin') {
    var side = '<aside class="sidebar" id="sidebar">' +
      '<div class="brand"><div class="brand-mark"><i class="bi bi-bus-front-fill"></i></div><div class="brand-text"><strong>Bal Seva</strong><span>Bus Management &amp; Accounts</span></div></div>' +
      group('Overview', [link('dashboard', 'grid-1x2', 'Dashboard')]) +
      group('Fees', [link('collect', 'cash-coin', 'Collect fee'), link('approvals', 'patch-check', 'Approvals', 3), link('payments', 'receipt', 'Payments'), link('statement', 'bar-chart-line', 'Collection statement')]) +
      group('Fleet costs &amp; accounts', [link('fuel', 'fuel-pump', 'Fuel', 1), link('expenses', 'wallet2', 'Expenses'), link('accounts', 'bank', 'Accounts &amp; reports')]) +
      group('Students', [link('students', 'people', 'Students'), link('bulk', 'table', 'Bulk details entry')]) +
      group('Fleet &amp; setup', [link('buses', 'bus-front', 'Buses'), link('drivers', 'person-badge', 'Drivers'), link('routes', 'signpost-split', 'Routes &amp; stops')]) +
      '<div class="sidebar-foot"><span class="avatar sm">RK</span><div><b>Rekha Kulkarni</b><small>Accounts admin</small></div></div>' +
      '</aside>';
    var top = '<header class="topbar">' +
      '<button class="icon-btn" aria-label="Toggle sidebar" onclick="document.body.classList.toggle(\'sidebar-mini\')"><i class="bi bi-layout-sidebar"></i></button>' +
      (crumb ? '<span class="crumb">' + crumb + '</span>' : '') + '<h1>' + title + '</h1>' +
      '<div class="searchbox ms-auto desktop-only"><i class="bi bi-search"></i>Search students, receipts…<kbd>⌘K</kbd></div>' +
      '<span class="chip desktop-only"><span class="dot"></span>Session 2026–27</span>' +
      '<button class="icon-btn" aria-label="Notifications"><i class="bi bi-bell"></i><span class="pip"></span></button>' +
      '<span class="user-btn"><span class="avatar sm">RK</span>Rekha<i class="bi bi-chevron-down" style="font-size:11px;color:var(--text-3)"></i></span>' +
      '</header>';
    var main = document.querySelector('main.content');
    var app = document.createElement('div'); app.className = 'app';
    app.innerHTML = side + '<div class="main">' + top + '</div>';
    b.insertBefore(app, b.firstChild);
    app.querySelector('.main').appendChild(main);
  } else if (b.dataset.shell === 'driver') {
    var tabs = [['home', 'house', 'Home'], ['students', 'people', 'Students'], ['collect', 'plus-circle-fill', 'Collect'], ['fuel', 'fuel-pump', 'Fuel'], ['bills', 'wrench', 'Bills']];
    var nav = '<nav class="bottom-nav">' + tabs.map(function (t) {
      return '<a href="#" class="' + (t[0] === active ? 'active' : '') + '"><i class="bi bi-' + t[1] + '"></i>' + t[2] + '</a>';
    }).join('') + '</nav>';
    var topd = '<header class="topbar">' + (b.dataset.back ? '<a class="btn-plain btn btn-sm" style="margin-left:-8px"><i class="bi bi-chevron-left"></i>' + b.dataset.back + '</a>' : '') +
      '<h1 style="' + (b.dataset.back ? 'position:absolute;left:50%;transform:translateX(-50%)' : '') + '">' + title + '</h1>' +
      '<span class="ms-auto avatar sm">SP</span></header>';
    b.insertAdjacentHTML('afterbegin', topd);
    b.insertAdjacentHTML('beforeend', nav);
  }
})();
