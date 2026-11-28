/* Verloop van CPU en RAM per node (uur, dag, week). Gedeeld door het overzicht en de nodepagina.
 *
 *   PFH.init('id', {server, node}, redraw)   één keer per kaart; params leeg = alle online nodes
 *   PFH.html('id', 'Titel')                  de kaart (met de grafiek van de laatste gegevens)
 *   PFH.load('id')                           gegevens ophalen en daarna redraw() aanroepen
 *
 * De pagina's tekenen zichzelf soms opnieuw (elke 10 seconden): de gegevens en de gekozen periode
 * blijven daarom in deze module bewaard.
 */
var PFH = (function () {
  var e = PF.esc;
  var PAL = ['#6CA6E8', '#4CC38A', '#E8A13A', '#C792EA', '#F06A5E', '#5FD3D3', '#E58BB0', '#B5C95A'];
  var TFS = [['hour', '1 uur'], ['day', '1 dag'], ['week', '1 week']];
  var MET = [['cpu', 'CPU'], ['mem', 'RAM']];
  var ML = 40, MR = 10, MT = 10, MB = 24;
  var widgets = {};

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function fmt(v) { return v === null || v === undefined ? '—' : v.toFixed(1).replace('.', ',') + '%'; }
  function clock(t, tf, full) {
    var d = new Date(t * 1000), hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
    if (tf === 'week') return d.getDate() + '/' + (d.getMonth() + 1) + (full ? ' ' + hm : '');
    return hm;
  }
  function lastVal(a) {
    for (var i = a.length - 1; i >= 0; i--) if (a[i] !== null && a[i] !== undefined) return a[i];
    return null;
  }
  function niceMax(m) {
    var steps = [8, 20, 40, 100];   // deelbaar door 4, dus ronde rasterlijnen
    for (var i = 0; i < steps.length; i++) if (m <= steps[i]) return steps[i];
    return 100;
  }

  function width() {   // breedte van de grafiek, zodat de tekst op elk scherm even groot blijft
    var h = document.querySelector('.hchart');
    if (h && h.clientWidth > 200) return h.clientWidth;
    var a = document.getElementById('app');
    return Math.max(320, Math.min(1000, (a ? a.clientWidth : 800) - 40));
  }

  function init(id, params, redraw) {
    if (!widgets[id]) widgets[id] = { tf: 'hour', metric: 'cpu', data: null, error: false, loading: false, at: {}, cache: {} };
    var w = widgets[id];
    w.params = params || {};
    w.redraw = redraw;
    return w;
  }

  function load(id, force) {
    var w = widgets[id];
    if (!w) return Promise.resolve();
    var hit = w.cache[w.tf];
    if (!force && hit && Date.now() - hit.at < 60000) { w.data = hit.data; w.error = false; return Promise.resolve(); }
    var tf = w.tf;
    var q = '/api/history?tf=' + tf + (w.params.server ? '&server=' + encodeURIComponent(w.params.server) : '') +
      (w.params.node ? '&node=' + encodeURIComponent(w.params.node) : '');
    w.loading = true;
    return PF.getJSON(q).then(function (d) {
      w.loading = false; w.error = false;
      w.cache[tf] = { at: Date.now(), data: d };
      if (w.tf === tf) w.data = d;
      if (w.redraw) w.redraw();
    }, function () {
      w.loading = false; w.error = true;
      if (w.redraw) w.redraw();
    });
  }

  function chart(w) {
    var d = w.data, ser = d && d.series || [];
    if (!ser.length) return '<div class="muted" style="padding:28px 4px;font-size:13px">' + (w.error ? 'Het verloop kon niet worden opgehaald.' : (w.loading || !d ? 'Verloop ophalen…' : 'Nog geen verloop beschikbaar.')) + '</div>';
    var m = w.metric, t0 = Infinity, t1 = -Infinity, vmax = 0, i, j;
    var W = Math.round(width()), H = Math.max(180, Math.min(300, Math.round(W * 0.34)));
    w.vw = W;
    ser.forEach(function (s) {
      if (s.t[0] < t0) t0 = s.t[0];
      if (s.t[s.t.length - 1] > t1) t1 = s.t[s.t.length - 1];
      s[m].forEach(function (v) { if (v !== null && v > vmax) vmax = v; });
    });
    var top = m === 'mem' ? 100 : niceMax(vmax), span = Math.max(1, t1 - t0);
    function X(t) { return ML + (t - t0) / span * (W - ML - MR); }
    function Y(v) { return MT + (1 - Math.min(v, top) / top) * (H - MT - MB); }
    var svg = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="' + (m === 'mem' ? 'RAM-verloop per node' : 'CPU-verloop per node') + '">';
    for (i = 0; i <= 4; i++) {
      var gv = top * i / 4, gy = Y(gv).toFixed(1);
      svg += '<line x1="' + ML + '" x2="' + (W - MR) + '" y1="' + gy + '" y2="' + gy + '" stroke="currentColor" stroke-opacity="' + (i ? '.12' : '.3') + '"></line>' +
        '<text x="' + (ML - 6) + '" y="' + (+gy + 4) + '" text-anchor="end" fill="currentColor" fill-opacity=".85" font-size="11">' + Math.round(gv) + '%</text>';
    }
    for (i = 0; i <= 4; i++) {
      var tt = t0 + span * i / 4;
      svg += '<text x="' + X(tt).toFixed(1) + '" y="' + (H - 6) + '" text-anchor="' + (i === 0 ? 'start' : (i === 4 ? 'end' : 'middle')) + '" fill="currentColor" fill-opacity=".85" font-size="11">' + clock(tt, d.tf) + '</text>';
    }
    ser.forEach(function (s, k) {
      var col = PAL[k % PAL.length], seg = [], paths = [];
      for (j = 0; j < s.t.length; j++) {
        var v = s[m][j];
        if (v === null || v === undefined) { if (seg.length) paths.push(seg); seg = []; continue; }
        seg.push(X(s.t[j]).toFixed(1) + ',' + Y(v).toFixed(1));
      }
      if (seg.length) paths.push(seg);
      paths.forEach(function (p) {
        svg += p.length > 1 ? '<polyline points="' + p.join(' ') + '" fill="none" stroke="' + col + '" stroke-width="1.8" stroke-linejoin="round"></polyline>'
          : '<circle cx="' + p[0].split(',')[0] + '" cy="' + p[0].split(',')[1] + '" r="2" fill="' + col + '"></circle>';
      });
    });
    svg += '<line class="hcur" x1="0" x2="0" y1="' + MT + '" y2="' + (H - MB) + '" stroke="currentColor" stroke-opacity=".5" visibility="hidden"></line></svg>';
    var leg = ser.map(function (s, k) {
      return '<span class="hleg"><i style="background:' + PAL[k % PAL.length] + '" aria-hidden="true"></i><span class="mono">' + e(s.node) + '</span> <b>' + fmt(lastVal(s[m])) + '</b></span>';
    }).join('');
    return '<div class="hchart">' + svg + '<div class="htip" hidden></div></div><div class="hlegs">' + leg + '</div>';
  }

  function html(id, title) {
    var w = widgets[id];
    if (!w) return '';
    var seg = function (list, cur, attr, label) {
      return '<div role="group" aria-label="' + label + '" class="hseg">' + list.map(function (x) {
        return '<button type="button" class="btn ' + (cur === x[0] ? '' : 'ghost') + '" ' + attr + '="' + x[0] + '" aria-pressed="' + (cur === x[0]) + '">' + x[1] + '</button>';
      }).join('') + '</div>';
    };
    return '<section class="card" data-hist="' + id + '"><div class="card-head"><h2>' + e(title) + '</h2><div class="end">' +
      seg(MET, w.metric, 'data-hist-metric', 'Grootheid') + seg(TFS, w.tf, 'data-hist-tf', 'Periode') + '</div></div>' +
      '<div class="pad" style="padding:12px 18px 16px">' + chart(w) + '</div></section>';
  }

  document.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-hist-tf],[data-hist-metric]');
    if (!b) return;
    var card = b.closest('[data-hist]'), w = card && widgets[card.getAttribute('data-hist')];
    if (!w) return;
    if (b.hasAttribute('data-hist-tf')) {
      w.tf = b.getAttribute('data-hist-tf');
      var hit = w.cache[w.tf];
      w.data = hit ? hit.data : null;
      if (w.redraw) w.redraw();
      load(card.getAttribute('data-hist'));
    } else { w.metric = b.getAttribute('data-hist-metric'); if (w.redraw) w.redraw(); }
  });

  // hover: de waarden van alle nodes op dat tijdstip
  document.addEventListener('mousemove', function (ev) {
    var host = ev.target.closest && ev.target.closest('.hchart');
    document.querySelectorAll('.hchart .htip:not([hidden])').forEach(function (n) { if (!host || n.parentNode !== host) { n.hidden = true; var c = n.parentNode.querySelector('.hcur'); if (c) c.setAttribute('visibility', 'hidden'); } });
    if (!host) return;
    var card = host.closest('[data-hist]'), w = card && widgets[card.getAttribute('data-hist')];
    if (!w || !w.data || !w.data.series.length) return;
    var svg = host.querySelector('svg'), r = svg.getBoundingClientRect();
    var W = w.vw, x = (ev.clientX - r.left) / r.width * W;
    var ser = w.data.series, t0 = Infinity, t1 = -Infinity;
    ser.forEach(function (s) { t0 = Math.min(t0, s.t[0]); t1 = Math.max(t1, s.t[s.t.length - 1]); });
    var f = Math.max(0, Math.min(1, (x - ML) / (W - ML - MR))), t = t0 + f * (t1 - t0);
    var lines = [], when = null;
    ser.forEach(function (s, k) {
      var best = 0, j;
      for (j = 1; j < s.t.length; j++) if (Math.abs(s.t[j] - t) < Math.abs(s.t[best] - t)) best = j;
      if (when === null) when = s.t[best];
      lines.push('<div><i style="background:' + PAL[k % PAL.length] + '"></i>' + e(s.node) + ' <b>' + fmt(s[w.metric][best]) + '</b></div>');
    });
    var tip = host.querySelector('.htip');
    tip.innerHTML = '<div class="muted">' + clock(when, w.data.tf, true) + '</div>' + lines.join('');
    tip.hidden = false;
    var hr = host.getBoundingClientRect(), left = ev.clientX - hr.left + 14;
    if (left + tip.offsetWidth > hr.width) left = ev.clientX - hr.left - tip.offsetWidth - 14;
    tip.style.left = Math.max(0, left) + 'px';
    tip.style.top = '8px';
    var cur = host.querySelector('.hcur');
    cur.setAttribute('x1', (ML + f * (W - ML - MR)).toFixed(1)); cur.setAttribute('x2', (ML + f * (W - ML - MR)).toFixed(1));
    cur.setAttribute('visibility', 'visible');
  });

  return { init: init, load: load, html: html };
})();
