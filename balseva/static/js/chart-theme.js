/* Porcelain Light — Chart.js 4 theme. Reads colours from CSS tokens so the
   app can include this once (after chart.umd.min.js) and every chart matches. */
(function () {
  if (!window.Chart) return;
  var cs = getComputedStyle(document.documentElement);
  var v = function (n) { return cs.getPropertyValue(n).trim(); };
  var C = window.Chart;
  window.BS_CHART = {
    series: [v('--chart-1'), v('--chart-2'), v('--chart-3'), v('--chart-4'), v('--chart-5')],
    muted: v('--chart-muted'), grid: v('--chart-grid'), axis: v('--chart-axis'), text: v('--text'),
    success: v('--success-fill'), warning: v('--warning-fill'), danger: v('--danger-fill'),
    inr: function (n) { return '₹' + Number(n).toLocaleString('en-IN'); },
    inrShort: function (n) { var L = window.I18N || {}; return n >= 100000 ? '₹' + (n / 100000).toFixed(1).replace(/\.0$/, '') + (L.lakh_short || 'L') : n >= 1000 ? '₹' + Math.round(n / 1000) + (L.thousand_short || 'k') : '₹' + n; }
  };
  var T = window.BS_CHART;
  C.defaults.font.family = v('--font-sans');
  C.defaults.font.size = 12;
  C.defaults.color = T.axis;
  C.defaults.borderColor = T.grid;
  C.defaults.maintainAspectRatio = false;
  // No draw-in or resize animation: charts appear fully drawn on load (the 500 ms draw-in ran while
  // the page was still settling and cost frames on phones). Tooltips still show on hover.
  C.defaults.animation = false;
  C.defaults.elements.bar.borderRadius = 6;
  C.defaults.elements.bar.borderSkipped = 'start';
  C.defaults.elements.line.borderWidth = 2;
  C.defaults.elements.line.tension = 0.35;
  C.defaults.elements.point.radius = 0;
  C.defaults.elements.point.hoverRadius = 5;
  C.defaults.elements.arc.borderWidth = 2;
  C.defaults.elements.arc.borderColor = '#ffffff';
  C.defaults.plugins.legend.display = false;
  C.defaults.plugins.legend.labels.usePointStyle = true;
  C.defaults.plugins.legend.labels.boxWidth = 8;
  var tt = C.defaults.plugins.tooltip;
  tt.backgroundColor = 'rgba(255,255,255,0.96)';
  tt.titleColor = T.text; tt.bodyColor = v('--text-2');
  tt.borderColor = 'rgba(15,35,75,0.10)'; tt.borderWidth = 1;
  tt.padding = 10; tt.cornerRadius = 10; tt.boxPadding = 4; tt.usePointStyle = true;
  tt.titleFont = { weight: '600' }; tt.displayColors = true;
  C.defaults.scale.grid.color = T.grid;
  C.defaults.scale.border.display = false;
  C.defaults.scale.ticks.padding = 8;
})();
