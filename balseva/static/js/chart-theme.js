/* Chart.js 4 theme. Reads colours from the CSS tokens so every chart matches the page, in every palette (School
   Bus, Monsoon, Clear Glass, Rose, Marigold, Sandstone), light and dark. Include once, after chart.umd.min.js. When the palette or theme
   changes (BalSevaTheme in _theme_head.html fires `themechange` on <html>), the defaults are re-read and every
   chart on the page is recoloured in place: a dataset colour that was a token becomes the same token in the new
   palette, and scriptable colours (functions reading BS_CHART) are simply re-evaluated.
   BS_CHART.bar(color) gives a flat bar colour (a colour or a function of the bar's context). */
(function () {
  if (!window.Chart) return;
  var C = window.Chart;
  var read = function () {
    var cs = getComputedStyle(document.documentElement);
    var v = function (n) { return cs.getPropertyValue(n).trim(); };
    return {
      series: [v('--chart-1'), v('--chart-2'), v('--chart-3'), v('--chart-4'), v('--chart-5')],
      muted: v('--chart-muted'), grid: v('--chart-grid'), axis: v('--chart-axis'), text: v('--text'), text2: v('--text-2'),
      success: v('--success-fill'), warning: v('--warning-fill'), danger: v('--danger-fill'), info: v('--info-fill'),
      tooltipBg: v('--chart-tooltip-bg'), tooltipBorder: v('--chart-tooltip-border'), arcBorder: v('--chart-arc-border'),
      now: v('--chart-now'), font: v('--font-sans'),
      barFill: v('--chart-bar'), barBorder: v('--chart-bar-border'), barMax: parseFloat(v('--chart-bar-max')) || 34
    };
  };
  var T = window.BS_CHART = read();
  T.inr = function (n) { return '₹' + Number(n).toLocaleString('en-IN'); };
  T.inrShort = function (n) { var L = window.I18N || {}; return n >= 100000 ? '₹' + (n / 100000).toFixed(1).replace(/\.0$/, '') + (L.lakh_short || 'L') : n >= 1000 ? '₹' + Math.round(n / 1000) + (L.thousand_short || 'k') : '₹' + n; };

  // Bar fill: the flat colour in every palette (no glossy gradients or shine lines). Kept as a function so
  // templates can pass a scriptable colour (e.g. the current month's bar).
  T.bar = function (color) {
    return function (c) { return typeof color === 'function' ? color(c) : color; };
  };

  var applyDefaults = function () {
    C.defaults.color = T.axis;
    C.defaults.borderColor = T.grid;
    C.defaults.elements.arc.borderColor = T.arcBorder;
    var tt = C.defaults.plugins.tooltip;
    tt.backgroundColor = T.tooltipBg;
    tt.titleColor = T.text; tt.bodyColor = T.text2; tt.footerColor = T.text2;
    tt.borderColor = T.tooltipBorder;
    C.defaults.scale.grid.color = T.grid;
    C.defaults.scale.ticks.color = T.axis;
  };
  C.defaults.font.family = T.font;
  C.defaults.font.size = 12;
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
  C.defaults.plugins.legend.display = false;
  C.defaults.plugins.legend.labels.usePointStyle = true;
  C.defaults.plugins.legend.labels.boxWidth = 8;
  var tt = C.defaults.plugins.tooltip;
  tt.borderWidth = 1;
  tt.padding = 10; tt.cornerRadius = 10; tt.boxPadding = 4; tt.usePointStyle = true;
  tt.titleFont = { weight: '600' }; tt.displayColors = true;
  C.defaults.scale.border.display = false;
  C.defaults.scale.ticks.padding = 8;
  applyDefaults();

  // Live switch: map every old token colour to the new one and recolour the charts already drawn.
  document.documentElement.addEventListener('themechange', function () {
    var old = T, next = read(), map = {};
    var oldMax = T.barMax;  // bar width is a number, not a colour: carried over separately
    Object.keys(next).forEach(function (k) {
      if (k === 'series') old.series.forEach(function (c, i) { map[c] = next.series[i]; });
      else if (typeof old[k] === 'string' && k !== 'barFill' && k !== 'barBorder') map[old[k]] = next[k];  // bar colours are read live by functions
    });
    Object.keys(next).forEach(function (k) { T[k] = next[k]; });
    applyDefaults();
    var swap = function (c) { return Array.isArray(c) ? c.map(swap) : (typeof c === 'string' && map[c] !== undefined ? map[c] : c); };
    Object.values(C.instances || {}).forEach(function (chart) {
      chart.data.datasets.forEach(function (ds) {
        if (ds.maxBarThickness === oldMax) ds.maxBarThickness = T.barMax;
        ['backgroundColor', 'borderColor', 'pointBackgroundColor', 'pointBorderColor', 'hoverBackgroundColor'].forEach(function (p) {
          if (ds[p] !== undefined) ds[p] = swap(ds[p]);
        });
      });
      var sc = chart.options.scales || {};
      Object.keys(sc).forEach(function (id) {
        if (sc[id].grid) sc[id].grid.color = T.grid;
        if (sc[id].ticks) sc[id].ticks.color = T.axis;
      });
      var t = chart.options.plugins && chart.options.plugins.tooltip;
      if (t) { t.backgroundColor = T.tooltipBg; t.titleColor = T.text; t.bodyColor = T.text2; t.footerColor = T.text2; t.borderColor = T.tooltipBorder; }
      chart.update('none');
    });
  });
})();
