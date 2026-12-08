/* Chart.js 4 theme. Reads colours from the CSS tokens so every chart matches the page, in every palette (School
   Bus, Monsoon, Clear Glass), light and dark. Include once, after chart.umd.min.js. When the palette or theme
   changes (BalSevaTheme in _theme_head.html fires `themechange` on <html>), the defaults are re-read and every
   chart on the page is recoloured in place: a dataset colour that was a token becomes the same token in the new
   palette, and scriptable colours (functions reading BS_CHART) are simply re-evaluated.
   BS_CHART.bar(color) gives Monsoon's water-level bars (a glass tube gradient) and a flat colour elsewhere. */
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
      now: v('--chart-now'), style: v('--chart-style'), font: v('--font-sans')
    };
  };
  var T = window.BS_CHART = read();
  T.inr = function (n) { return '₹' + Number(n).toLocaleString('en-IN'); };
  T.inrShort = function (n) { var L = window.I18N || {}; return n >= 100000 ? '₹' + (n / 100000).toFixed(1).replace(/\.0$/, '') + (L.lakh_short || 'L') : n >= 1000 ? '₹' + Math.round(n / 1000) + (L.thousand_short || 'k') : '₹' + n; };

  // Bar fill: in Monsoon a vertical gradient (lighter at the meniscus), elsewhere the flat colour.
  T.bar = function (color) {
    return function (c) {
      var col = typeof color === 'function' ? color(c) : color;
      if (T.style !== 'tube' || !c.chart.chartArea) return col;
      var a = c.chart.chartArea, g = c.chart.ctx.createLinearGradient(0, a.bottom, 0, a.top);
      g.addColorStop(0, col); g.addColorStop(1, mixWhite(col, .28));
      return g;
    };
  };
  function mixWhite(hex, t) {
    var m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex.trim());
    if (!m) return hex;
    var c = [1, 2, 3].map(function (i) { return Math.round(parseInt(m[i], 16) * (1 - t) + 255 * t); });
    return 'rgb(' + c.join(',') + ')';
  }
  // Monsoon: a bright meniscus line on top of each vertical bar (the water level).
  C.register({ id: 'bsMeniscus', afterDatasetsDraw: function (chart) {
    if (T.style !== 'tube' || chart.config.type !== 'bar' || chart.options.indexAxis === 'y') return;
    var ctx = chart.ctx; ctx.save(); ctx.fillStyle = 'rgba(255,255,255,0.55)';
    chart.data.datasets.forEach(function (ds, i) {
      var meta = chart.getDatasetMeta(i);
      if (meta.type !== 'bar' || meta.hidden || ds.meniscus === false) return;
      meta.data.forEach(function (bar) { if (bar && bar.height > 6) ctx.fillRect(bar.x - bar.width / 2 + 3, bar.y + 2, bar.width - 6, 2); });
    });
    ctx.restore();
  } });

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
    Object.keys(next).forEach(function (k) {
      if (k === 'series') old.series.forEach(function (c, i) { map[c] = next.series[i]; });
      else if (typeof old[k] === 'string') map[old[k]] = next[k];
    });
    Object.keys(next).forEach(function (k) { T[k] = next[k]; });
    applyDefaults();
    var swap = function (c) { return Array.isArray(c) ? c.map(swap) : (typeof c === 'string' && map[c] !== undefined ? map[c] : c); };
    Object.values(C.instances || {}).forEach(function (chart) {
      chart.data.datasets.forEach(function (ds) {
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
