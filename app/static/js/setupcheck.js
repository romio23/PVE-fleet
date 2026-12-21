/* Installatie-check: per server en per node wat klaar staat en wat nog ontbreekt. */
(function () {
  var e = PF.esc;
  var $ = function (id) { return document.getElementById(id); };
  var sel = $('sc-server'), body = $('sc-body'), sum = $('sc-sum');
  var state = { server: null, serverRows: [], nodes: [], nodeRows: {}, nodeErr: {}, open: {} };
  var seq = 0;
  var ICON = { ok: '✓', warn: '!', crit: '✕', info: 'i' };
  var WHERE = { node: 'Plak dit in de shell van een Proxmox-node (Node › Shell).', shell: 'Plak dit in de shell van deze node (Node › Shell).' };

  function copy(text, btn) {
    var label = btn.textContent;
    var done = function (ok) { btn.textContent = ok ? 'Gekopieerd ✓' : 'Selecteer en kopieer met Ctrl+C'; setTimeout(function () { btn.textContent = label; }, 2500); };
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); }); return; }
    var ta = document.createElement('textarea'); ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    var ok = false; try { ok = document.execCommand('copy'); } catch (x) { ok = false; }
    document.body.removeChild(ta); done(ok);
  }

  function actionHtml(r, key) {
    var a = r.action;
    if (!a) return '';
    var id = 'sc-' + key + '-' + r.id;
    if (a.kind === 'command') {
      return '<div class="sc-more" id="' + id + '"' + (state.open[id] ? '' : ' hidden') + '>' + (a.where ? '<p class="small muted">' + e(WHERE[a.where] || '') + '</p>' : '') +
        '<pre class="log sc-cmd" style="max-height:220px">' + e(a.text) + '</pre>' +
        '<button type="button" class="btn" data-copy="' + id + '">Kopiëren</button></div>';
    }
    if (a.kind === 'trust') {
      return '<div class="sc-more" id="' + id + '">' +
        '<p class="small" style="margin:0 0 6px">Vingerafdruk uit PVE Fleet: <span class="mono sc-fp">' + e(a.fp || 'onbekend') + '</span></p>' +
        '<p class="small muted" style="margin:0 0 6px">Vergelijk die teken voor teken met de uitvoer van dit commando, op de node zelf: <span class="mono sc-fp">' + e(a.verify) + '</span></p>' +
        (a.fp ? '<button type="button" class="btn primary" data-trust="' + e(a.host) + '" data-fp="' + e(a.fp) + '">Vertrouwen</button>' : '<span class="small muted">Klik op Opnieuw controleren om de vingerafdruk op te halen.</span>') + '</div>';
    }
    return '<div class="sc-more" id="' + id + '"' + (state.open[id] ? '' : ' hidden') + '><p class="small" style="margin:0">' + e(a.text || '') + '</p></div>';
  }

  function rowHtml(r, key) {
    var a = r.action, btn = '';
    var bid = 'sc-' + key + '-' + r.id;
    if (a && a.kind === 'command') btn = '<button type="button" class="btn" data-toggle="' + e(bid) + '" aria-expanded="' + (state.open[bid] ? 'true' : 'false') + '">' + (state.open[bid] ? 'Verberg commando' : 'Toon commando') + '</button>';
    if (a && a.kind === 'info') btn = '<button type="button" class="btn ghost" data-toggle="' + e(bid) + '" aria-expanded="' + (state.open[bid] ? 'true' : 'false') + '">' + (state.open[bid] ? 'Verberg uitleg' : 'Uitleg') + '</button>';
    return '<div class="sc-row lvl-' + e(r.level) + '" data-row="' + e(r.id) + '"><span class="sc-ico" aria-hidden="true">' + (ICON[r.level] || 'i') + '</span>' +
      '<div class="sc-main"><div class="sc-t">' + e(r.title) + '<span class="sr"> (' + e({ ok: 'in orde', warn: 'nog te doen', crit: 'let op', info: 'ter info' }[r.level] || '') + ')</span></div>' +
      '<div class="sc-d">' + e(r.detail || '') + '</div>' + actionHtml(r, key) + '</div>' +
      (btn ? '<div class="sc-act">' + btn + '</div>' : '') + '</div>';
  }

  function section(title, sub, rows, key, loading, err) {
    var inner;
    if (err) inner = '<div class="sc-row lvl-warn"><span class="sc-ico" aria-hidden="true">!</span><div class="sc-main"><div class="sc-t">Controle mislukt</div><div class="sc-d">' + e(err) + '</div></div></div>';
    else if (loading) inner = '<div class="sc-row"><div class="sc-main muted">Controleren…</div></div>';
    else inner = rows.map(function (r) { return rowHtml(r, key); }).join('');
    return '<section class="card sc-card"><div class="card-head"><h2>' + title + '</h2>' + (sub ? '<span class="muted small mono">' + sub + '</span>' : '') + '</div>' + inner + '</section>';
  }

  function allRows() {
    var out = state.serverRows.slice();
    Object.keys(state.nodeRows).forEach(function (k) { out = out.concat(state.nodeRows[k]); });
    return out;
  }

  function render() {
    var parts = [section('<span>Server</span> <span class="mono">' + e(state.server || '') + '</span>', '', state.serverRows, 's', !state.serverRows.length, null)];
    state.nodes.forEach(function (n, i) {
      var k = 'n' + i;
      parts.push(section('<span>Node</span> <span class="mono">' + e(n.name) + '</span>', e(n.ip || ''), state.nodeRows[n.name] || [], k, !state.nodeRows[n.name] && !state.nodeErr[n.name] && n.status === 'online',
        state.nodeErr[n.name] || (n.status !== 'online' ? 'De node is offline; niet gecontroleerd.' : null)));
    });
    body.innerHTML = parts.join('');
    var c = { ok: 0, warn: 0, crit: 0 };
    allRows().forEach(function (r) { if (c[r.level] !== undefined) c[r.level]++; });
    sum.innerHTML = '<span class="sc-pill ok"><b>' + c.ok + '</b> in orde</span><span class="sc-pill warn"><b>' + c.warn + '</b> nog te doen</span><span class="sc-pill crit"><b>' + c.crit + '</b> let op</span>';
  }

  function loadNode(n, my) {
    if (n.status !== 'online') { render(); return; }
    PF.postJSON('/api/setupcheck/node', { server: state.server, node: n.name }).then(function (d) {
      if (my !== seq) return;
      state.nodeRows[n.name] = d.rows; delete state.nodeErr[n.name]; render();
    }, function (err) {
      if (my !== seq) return;
      state.nodeErr[n.name] = err && err.message ? err.message : 'onbekende fout'; render();
    });
  }

  function load(server) {
    var my = ++seq;
    state.nodeRows = {}; state.nodeErr = {}; state.serverRows = []; state.nodes = [];
    render();
    PF.getJSON('/api/setupcheck' + (server ? '?server=' + encodeURIComponent(server) : '')).then(function (d) {
      if (my !== seq) return;
      sel.innerHTML = (d.servers || []).map(function (s) { return '<option>' + e(s) + '</option>'; }).join('');
      if (!d.server) { body.innerHTML = '<div class="empty">Nog geen servers. Voeg er een toe bij <a href="/servers">Servers &amp; verbinding</a>.</div>'; sum.innerHTML = ''; return; }
      sel.value = d.server; state.server = d.server; state.serverRows = d.rows; state.nodes = d.nodes;
      render();
      d.nodes.forEach(function (n) { loadNode(n, my); });
    }, function (err) { body.innerHTML = '<div class="errbox">' + e(err && err.message || 'Laden mislukt') + '</div>'; });
  }

  body.addEventListener('click', function (ev) {
    var b = ev.target.closest('button');
    if (!b) return;
    var t = b.getAttribute('data-toggle');
    if (t) { state.open[t] = !state.open[t]; render(); var again = body.querySelector('[data-toggle="' + t + '"]'); if (again) again.focus(); return; }
    var c = b.getAttribute('data-copy');
    if (c) { copy($(c).querySelector('.sc-cmd').textContent, b); return; }
    var host = b.getAttribute('data-trust');
    if (host) {
      b.disabled = true;
      PF.postJSON('/api/ssh/trust', { host: host, fingerprint: b.getAttribute('data-fp') }).then(function () {
        if (window.PFA) PFA.toast('SSH-hostsleutel vertrouwd');
        load(state.server);
      }, function (err) { b.disabled = false; if (window.PFA) PFA.toast(err.message, true); });
    }
  });
  sel.addEventListener('change', function () { load(sel.value); });
  $('sc-reload').addEventListener('click', function () { load(state.server); });
  load(null);
})();
