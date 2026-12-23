/* Updates in VM's & containers (pakketten en app-versies), op de pagina Updates. */
(function () {
  var e = PF.esc;
  var root = document.getElementById('ctupd');
  var data = null, onlyUpd = true;
  try { onlyUpd = localStorage.getItem('pvef_ctupd_all') !== '1'; } catch (x) { /* niets */ }

  function dockUpd(x) { return (x.docker || []).filter(function (d) { return d.update; }); }
  function isWin(x) { return /windows/i.test(x.os || ''); }
  function hasUpd(x) { return (x.count || 0) > 0 || (x.apps || []).some(function (a) { return a.update; }) || dockUpd(x).length > 0; }
  function mainApp(x) { var a = (x.apps || []).filter(function (a) { return a.update; })[0] || (x.apps || []).filter(function (a) { return a.main; })[0]; return a || (x.apps || [])[0] || null; }
  function g(x) { return { server: x.server, node: x.node, type: x.type || 'lxc', vmid: x.vmid, name: x.name, status: x.status }; }

  function pkgCell(x) {
    if (x.error) return '<span class="small c-warn" title="' + e(x.error) + '">fout</span>';
    if (x.count === null || x.count === undefined) return '<span class="muted small" title="Geen bekende pakketbeheerder">—</span>';
    if (!x.count) return '<span class="c-ok small">✓ bijgewerkt</span>';
    return '<span class="c-warn">' + x.count + '</span>' + (x.security ? ' <span class="c-crit small">(' + x.security + ' security)</span>' : '');
  }
  function dockCell(x) {
    var u = dockUpd(x), all = x.docker || [];
    if (!all.length) return '';
    var tip = all.map(function (d) { return d.image + (d.update ? ' (nieuwere image beschikbaar)' : (d.note ? ' (' + d.note + ')' : '')); }).join('\n');
    return u.length ? ' <span class="pill c-info" style="border-color:currentColor;padding:1px 7px;font-size:11.5px" title="' + e(tip) + '">Docker ↑' + u.length + '</span>'
      : ' <span class="small muted" title="' + e(tip) + '">Docker ✓</span>';
  }
  function appCell(x) {
    var d = dockCell(x);
    var a = mainApp(x);
    if (!a) return d ? d : '<span class="muted small">—</span>';
    var more = (x.apps || []).length > 1 ? ' <span class="small muted" title="' + e(x.apps.map(function (y) { return y.name + ' ' + (y.installed || '?') + (y.latest ? ' → ' + y.latest : ''); }).join('\n')) + '">+' + (x.apps.length - 1) + '</span>' : '';
    if (a.update) return '<span class="mono small">' + e(a.name) + '</span> <span class="c-warn mono small">' + e(a.installed || '?') + ' → ' + e(a.latest) + '</span>' + more + d;
    if (a.latest === null || a.latest === undefined) return '<span class="mono small">' + e(a.name) + ' ' + e(a.installed || '') + '</span> <span class="muted small" title="Kon de nieuwste versie niet ophalen bij GitHub (private repository? zet github_token in config.yml; of er is nog geen release of tag)">?</span>' + more + d;
    return '<span class="mono small">' + e(a.name) + ' ' + e(a.installed || '') + '</span> <span class="c-ok small">✓</span>' + more + d;
  }

  // Tijdstip van de laatste controle: vandaag "om 18:12", anders met datum
  function checkedText(t) {
    var d = new Date(t * 1000), now = new Date(), hm = ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
    if (d.toDateString() === now.toDateString()) return 'om ' + hm;
    var y = new Date(now); y.setDate(now.getDate() - 1);
    if (d.toDateString() === y.toDateString()) return 'gisteren om ' + hm;
    return d.getDate() + ' ' + ['jan', 'feb', 'mrt', 'apr', 'mei', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'][d.getMonth()] + ' om ' + hm;
  }
  function etaText(p) {
    if (!p.done || !p.total || p.done >= p.total || p.phase !== 'containers') return '';
    var per = ((p.now || Date.now() / 1000) - p.started) / p.done, left = Math.round(per * (p.total - p.done));
    return ' <span class="ctp-dot">·</span> nog ± ' + (left < 60 ? 'minder dan een minuut' : Math.round(left / 60) + ' min');
  }
  function progressBlock(p) {
    var pct = p && p.total ? Math.round(100 * p.done / p.total) : 0;
    var now = !p ? 'Voorbereiden…'
      : p.phase === 'apps' ? 'App-versies vergelijken met GitHub…'
      : p.current ? 'Nu bezig: <b>' + e(p.current.name) + '</b> <span class="mono">' + p.current.vmid + '</span> op <span class="mono">' + e(p.current.node) + '</span> — pakketlijst ophalen'
      : (p.done ? 'Volgende container…' : 'Verbinden met de node…');
    return '<div class="ctp-bar' + (p && p.total ? '' : ' indet') + '"><i style="width:' + (p && p.total ? pct : 30) + '%"></i></div>' +
      '<div class="ctp-now small muted">' + now + '</div>';
  }

  function serverBlock(name, s) {
    var guests = Object.keys(data.guests).map(function (k) { return data.guests[k]; }).filter(function (x) { return x.server === name; });
    var nodeErr = Object.keys(s.nodes || {}).filter(function (n) { return !s.nodes[n].ok; }).map(function (n) {
      return '<div class="small c-warn" style="margin-top:4px"><span class="mono">' + e(n) + '</span>: ' + e(s.nodes[n].error) + '</div>';
    }).join('') + Object.keys(s.nodes || {}).filter(function (n) { return s.nodes[n].ok && s.nodes[n].outdated; }).map(function (n) {
      return '<div class="small c-warn" style="margin-top:4px"><span class="mono">' + e(n) + '</span>: het controlescript op deze node is verouderd. Plak het installatiecommando opnieuw (Instellingen), anders kan een container de uitslag van andere containers vervalsen.</div>';
    }).join('');
    var list = guests.filter(function (x) { return !onlyUpd || hasUpd(x); }).sort(function (a, b) { return (hasUpd(b) ? 1 : 0) - (hasUpd(a) ? 1 : 0) || a.vmid - b.vmid; });
    var n = guests.filter(hasUpd).length;
    var p = s.checking ? s.progress : null;
    var bad = (s.errors || 0) + Object.keys(s.nodes || {}).filter(function (k) { return !s.nodes[k].ok; }).length;
    var dot = ' <span class="ctp-dot">·</span> ';
    var status = s.checking
      ? '<span class="ctp-pill"><span class="spinner" aria-hidden="true"></span>Controleren' + (p && p.total ? ' · ' + Math.min(p.done + (p.current ? 1 : 0), p.total) + ' van ' + p.total : '…') + '</span>'
      : (s.checked ? '<span class="c-ok">✓ Gecontroleerd ' + e(checkedText(s.checked)) + '</span>' : '<span class="muted">Nog niet gecontroleerd</span>');
    var head = '<div class="card-head' + (s.checking ? ' ctp-head' : '') + '"><h2>' + e(s.group) + '</h2><span class="small muted ctp-meta">' + status + dot +
      guests.length + (s.vms ? ' VM\'s & containers' : ' containers') + (n ? dot + '<span class="c-warn">' + n + ' met updates</span>' : '') +
      (!s.checking && bad ? dot + '<span class="c-crit">' + bad + ' niet bereikbaar</span>' : '') +
      (p ? etaText(p) : '') + '</span>' +
      '<div class="end"><button type="button" class="btn ghost" data-ct="check" data-s="' + e(name) + '"' + (s.checking ? ' disabled' : '') + '>' + (s.checking ? 'Bezig…' : 'Nu controleren') + '</button>' +
      '<button type="button" class="btn ghost" data-ct="setup" data-s="' + e(name) + '">Instellingen</button></div></div>' +
      (s.checking ? progressBlock(p) : '');
    var oldNote = s.script_old ? '<div class="small c-warn" style="padding:8px 18px 0">Voor de Docker-controle in containers is een nieuwer controlescript nodig: klik op Instellingen en plak het installatiecommando opnieuw in de shell van een node. VM\'s werken al.</div>' : '';
    var vmNote = oldNote + (s.vm_error ? '<div class="small c-warn" style="padding:8px 18px 0">VM\'s niet gecontroleerd: ' + e(s.vm_error) + '. Zie Instellingen › Rechten, onderdeel &ldquo;Updates in VM\'s&rdquo;.</div>' : '');
    var rows = list.map(function (x) {
      var a = mainApp(x);
      return '<tr><td><a href="' + PF.guestUrl(x.server, x.node, x.type || 'lxc', x.vmid) + '" style="font-weight:500">' + e(x.name) + '</a> <span class="mono muted small">' + x.vmid + '</span>' +
        (x.type === 'qemu' ? ' <span class="typebadge">VM</span>' : '') +
        (x.stale ? '<div class="small muted">gestopt · laatst bekend</div>' : '') + '</td>' +
        '<td class="mono small">' + e(x.node) + '</td><td class="small muted">' + e(x.os || '—') + '</td>' +
        '<td>' + pkgCell(x) + '</td><td>' + appCell(x) + '</td>' +
        '<td><div class="rowacts">' +
        (x.type === 'qemu' ? (x.status === 'running' && !isWin(x) ? '<button type="button" class="btn ghost" data-ct="ssh" data-k="' + e(x.server + '/' + x.vmid) + '" title="Toon het SSH-commando voor deze VM">SSH</button>' : '') :
          ((x.count || 0) > 0 && x.status === 'running' ? '<button type="button" class="btn primary" data-ct="os" data-k="' + e(x.server + '/' + x.vmid) + '">Bijwerken</button>' : '')) +
        (x.type !== 'qemu' && a && a.update && x.status === 'running' ? '<button type="button" class="btn blue" data-ct="app" data-k="' + e(x.server + '/' + x.vmid) + '">App bijwerken</button>' : '') +
        (data.admin && dockUpd(x).length && x.status === 'running' && !isWin(x) ? '<button type="button" class="btn blue" data-ct="docker" data-k="' + e(x.server + '/' + x.vmid) + '" title="Docker-images bijwerken (docker compose pull en up -d)">Docker bijwerken</button>' : '') +
        '</div></td></tr>';
    }).join('');
    var body = list.length ? '<div class="tablewrap"><table class="tbl" style="min-width:860px"><thead><tr><th>VM / container</th><th>Node</th><th>Systeem</th><th>Pakketten</th><th>App</th><th class="r"><span class="sr">Acties</span></th></tr></thead><tbody>' + rows + '</tbody></table></div>'
      : '<div class="small muted" style="padding:12px 18px">' + (guests.length ? 'Alles is bijgewerkt.' : (s.checking ? 'Bezig…' : 'Nog geen uitslag.')) + '</div>';
    return '<section class="card" style="overflow:hidden">' + head + (nodeErr ? '<div style="padding:8px 18px 0">' + nodeErr + '</div>' : '') + vmNote + body + '</section>';
  }

  function render(d) {
    data = d;
    var names = Object.keys(d.servers);
    var on = names.filter(function (n) { return d.servers[n].enabled; });
    var off = names.filter(function (n) { return !d.servers[n].enabled; });
    var html = '<div class="pagehead" style="margin-top:10px"><div><h2 style="font-size:20px">Updates in VM\'s &amp; containers</h2>' +
      '<p class="muted" style="margin:4px 0 0">Pakketupdates in de containers (en, als je dat aanzet, in Linux-VM\'s) en nieuwe versies van de apps (community-scripts): <span>' + schedText(d) + '</span>' +
      (d.next ? ' <span class="small">(volgende: ' + e(PF.when(d.next)) + ')</span>' : '') + '.' +
      (d.admin ? ' <a href="#" data-ct="schedule">Wijzigen</a>' : '') + '</p></div>' +
      (on.length ? '<div class="end" style="flex-wrap:wrap;gap:8px">' + bulkButtons(d) + '<label class="check" style="margin:0"><input type="checkbox" id="ct-only"' + (onlyUpd ? ' checked' : '') + '>Alleen met updates</label></div>' : '') + '</div>';
    html += on.map(function (n) { return serverBlock(n, d.servers[n]); }).join('');
    if (off.length) {
      html += '<section class="card pad"><h2 class="small-title">' + (on.length ? 'Nog niet ingesteld' : 'Eenmalig instellen') + '</h2>' +
        '<p class="muted" style="margin:0 0 10px;line-height:1.55">Proxmox weet niet wat er in een container geïnstalleerd is. PVE Fleet kijkt daarom via SSH op de nodes, met een sleutel die alleen één controlescript mag starten. Dat script installeert niets: het kijkt alleen wat er bijgewerkt kan worden.</p>' +
        '<div class="list">' + off.map(function (n) {
          return '<div class="row"><span>' + e(d.servers[n].group) + ' <span class="small muted">' + (d.servers[n].kind === 'cluster' ? 'cluster' : 'losse node') + '</span></span><button type="button" class="btn primary" data-ct="setup" data-s="' + e(n) + '">Instellen</button></div>';
        }).join('') + '</div></section>';
    }
    html += '<p class="small muted" style="margin:0">VM\'s controleert PVE Fleet alleen als je dat per server aanzet (Instellingen). Pakketten bijwerken in een VM doe je zelf, via SSH of de console. Docker-images in een VM of container controleert PVE Fleet alleen als je dat aanzet (Instellingen).</p>';
    root.innerHTML = '<div style="display:flex;flex-direction:column;gap:16px;margin-top:6px">' + html + '</div>';
  }
  var bulkRunning = false, dockRunning = false;
  function load() {
    return PF.getJSON('/api/guest-updates').then(function (d) {
      render(d);
      if (d.admin) PF.getJSON('/api/guest-updates/upgrade-all').then(function (r) {
        var run = !!(r.job && r.job.status === 'running');
        if (run !== bulkRunning) { bulkRunning = run; render(data); }
      }, function () {});
      if (d.admin) PF.getJSON('/api/guest-updates/docker-update').then(function (r) {
        var run = !!(r.job && r.job.status === 'running');
        if (run !== dockRunning) { dockRunning = run; render(data); }
      }, function () {});
    }, function () {});
  }

  // ------------------------------------------------------------ alles bijwerken
  function pkgTargets(d) {
    return Object.keys(d.guests).map(function (k) { return d.guests[k]; }).filter(function (x) {
      return (x.count || 0) > 0 && x.type !== 'qemu' && x.status === 'running' && d.servers[x.server] && d.servers[x.server].enabled;
    }).sort(function (a, b) { return a.vmid - b.vmid; });
  }
  function appTargets(d) {
    return Object.keys(d.guests).map(function (k) { return d.guests[k]; }).filter(function (x) {
      var m = mainApp(x);
      return m && m.update && x.type !== 'qemu' && x.status === 'running' && d.servers[x.server] && d.servers[x.server].enabled;
    }).sort(function (a, b) { return a.vmid - b.vmid; });
  }
  function dockTargets(d) {
    return Object.keys(d.guests).map(function (k) { return d.guests[k]; }).filter(function (x) {
      return dockUpd(x).length > 0 && x.status === 'running' && !isWin(x) && !x.stale && d.servers[x.server] && d.servers[x.server].enabled;
    }).sort(function (a, b) { return a.vmid - b.vmid; });
  }
  function bulkButtons(d) {
    if (!d.admin) return '';
    var spin = '<span class="spinner" style="display:inline-block;width:11px;height:11px;vertical-align:-1px;margin-right:6px"></span>';
    if (bulkRunning) return '<button type="button" class="btn primary" data-ct="bulkview">' + spin + 'Containers worden bijgewerkt · bekijken</button>';
    if (dockRunning) return '<button type="button" class="btn primary" data-ct="dockview">' + spin + 'Docker wordt bijgewerkt · bekijken</button>';
    var p = pkgTargets(d).length, a = appTargets(d).length, dk = dockTargets(d).length;
    return (dk ? '<button type="button" class="btn blue" data-ct="alldocker">Alle Docker-images bijwerken (' + dk + ')</button>' : '') + (p ? '<button type="button" class="btn primary" data-ct="allpkg">Alle containers bijwerken (' + p + ')</button>' : '') +
      (a ? '<button type="button" class="btn blue" data-ct="allapps">Alle apps bijwerken (' + a + ')</button>' : '');
  }
  function allPackages() {
    var list = pkgTargets(data);
    if (!list.length) return;
    var rows = list.map(function (x) {
      return '<label class="check" style="margin:0 0 6px"><input type="checkbox" data-bulk="' + e(x.server + '/' + x.vmid) + '" checked>' +
        '<span><span class="mono">' + x.vmid + '</span> ' + e(x.name) + ' <span class="small muted">· ' + x.count + ' pakket' + (x.count === 1 ? '' : 'ten') +
        (x.security ? ', ' + x.security + ' security' : '') + '</span></span></label>';
    }).join('');
    PFA.modal({ title: 'Alle containers bijwerken', wide: true,
      body: '<p style="margin:0 0 8px;line-height:1.55">PVE Fleet werkt deze containers één voor één bij, zonder console: <span class="mono">apt-get dist-upgrade</span> (of apk/dnf). Je eigen configuratiebestanden blijven staan. Vink uit wat je wilt overslaan.</p>' +
        '<div style="max-height:260px;overflow:auto;padding:4px 2px;margin-bottom:6px">' + rows + '</div>' +
        '<p class="small muted" style="margin:0">Hiervoor gebruikt PVE Fleet de app-sleutel (pagina Apps). App-updates zitten hier niet in: die stellen soms vragen; gebruik daarvoor <em>Alle apps bijwerken</em>.</p>',
      fields: [{ name: 'snap', label: 'Per container eerst een snapshot maken (aanbevolen)', type: 'checkbox', value: true }],
      confirm: 'Bijwerken', kind: 'primary',
      validate: function () { return document.querySelectorAll('.modal [data-bulk]:checked').length ? null : 'Kies minstens één container'; },
      submit: function (v) {
        var targets = Array.prototype.map.call(document.querySelectorAll('.modal [data-bulk]:checked'), function (c) {
          var p = c.getAttribute('data-bulk').split('/'); return { server: p[0], vmid: +p[1] };
        });
        return PF.postJSON('/api/guest-updates/upgrade-all', { targets: targets, snapshot: v.snap }).then(function () {
          setTimeout(followBulk, 50);
        });
      } });
  }
  var BSTATE = { wait: 'wacht', busy: 'bezig…', ok: 'gelukt', fail: 'mislukt', skip: 'overgeslagen' };
  var FOLLOW = {
    pkg: { url: '/api/guest-updates/upgrade-all', title: 'Containers bijwerken', done: ' bijgewerkt', end: ' PVE Fleet kijkt nu opnieuw welke updates er nog zijn.', run: 'het bijwerken gaat door' },
    docker: { url: '/api/guest-updates/docker-update', title: 'Docker bijwerken', done: ' gelukt', end: ' PVE Fleet kijkt nu opnieuw welke Docker-updates er nog zijn.', run: 'het bijwerken gaat door' }
  };
  function followBulk(kind) {
    var timer = null, F = FOLLOW[kind || 'pkg'];
    PFA.modal({ title: F.title, wide: true,
      body: '<div id="bk-items" class="list" style="margin-bottom:8px"></div><pre class="log" id="bk-log" style="max-height:40vh">Bezig…</pre><div id="bk-st" class="small" style="margin-top:8px"></div>',
      confirm: null, cancelLabel: 'Sluiten',
      onRender: function () {
        function tick() {
          PF.getJSON(F.url).then(function (r) {
            var j = r.job, el = document.getElementById('bk-log');
            if (!el || !j) { clearInterval(timer); return; }
            document.getElementById('bk-items').innerHTML = j.items.map(function (i) {
              var cls = i.state === 'ok' ? 'c-ok' : (i.state === 'fail' ? 'c-crit' : (i.state === 'busy' ? '' : 'muted'));
              return '<div class="row"><span><span class="mono">' + i.vmid + '</span> ' + e(i.name || '') + '</span><span class="small ' + cls + '">' +
                '<span>' + e(BSTATE[i.state] || i.state) + '</span>' + (i.msg && (i.state !== 'ok' || kind === 'docker') ? ': <span>' + e(i.msg) + '</span>' : (i.reboot ? ' · herstart nodig' : '')) + '</span></div>';
            }).join('');
            var atEnd = el.scrollTop + el.clientHeight >= el.scrollHeight - 20;
            el.textContent = (j.log || []).join('\n');
            if (atEnd) el.scrollTop = el.scrollHeight;
            var st = document.getElementById('bk-st');
            if (j.status === 'running') st.innerHTML = '<span class="spinner" style="display:inline-block;vertical-align:-3px"></span> Bezig. Je mag dit venster sluiten; ' + F.run + '.';
            else {
              clearInterval(timer);
              var ok = j.items.filter(function (i) { return i.state === 'ok'; }).length, bad = j.items.filter(function (i) { return i.state === 'fail'; }).length;
              st.innerHTML = '<span class="' + (bad ? 'c-warn' : 'c-ok') + '">Klaar: ' + ok + F.done + (bad ? ', ' + bad + ' mislukt' : '') + '.</span>' + F.end;
              setTimeout(load, 2500);
            }
          }, function () {});
        }
        tick(); timer = setInterval(tick, 1500);
      } }).then(function () { clearInterval(timer); load(); });
  }
  function allDocker(only) {
    var list = only || dockTargets(data);
    if (!list.length) return;
    var rows = list.map(function (x) {
      var imgs = dockUpd(x).map(function (d) { return d.image; });
      return '<label class="check" style="margin:0 0 6px"><input type="checkbox" data-dock="' + e(x.server + '/' + x.vmid) + '" checked>' +
        '<span><span class="mono">' + x.vmid + '</span> ' + e(x.name) + (x.type === 'qemu' ? ' <span class="typebadge">VM</span>' : '') +
        ' <span class="small muted">· ' + e(imgs.join(', ')) + '</span></span></label>';
    }).join('');
    var anyVm = list.some(function (x) { return x.type === 'qemu'; });
    PFA.modal({ title: only ? 'Docker bijwerken' : 'Alle Docker-images bijwerken', wide: true,
      body: '<p style="margin:0 0 8px;line-height:1.55">PVE Fleet werkt per VM of container de Docker Compose-projecten bij: <span class="mono">docker compose pull</span>, en alleen als er echt iets nieuws is <span class="mono">docker compose up -d</span>. Start een project daarna niet goed op, dan draait PVE Fleet de vorige images terug.</p>' +
        '<div style="max-height:260px;overflow:auto;padding:4px 2px;margin-bottom:6px">' + rows + '</div>' +
        '<ul class="small muted" style="margin:0;padding-left:18px;line-height:1.6">' +
        '<li>Alleen projecten die met <span class="mono">docker compose</span> zijn gestart. Containers uit <span class="mono">docker run</span> worden overgeslagen en gemeld.</li>' +
        '<li><strong>De gegevens van de app worden niet teruggedraaid.</strong> Een nieuwe versie kan zijn database al hebben aangepast voordat hij faalt. Heb je een back-up van wat belangrijk is?</li>' +
        '<li>Een tag zoals <span class="mono">:main</span> of <span class="mono">:latest</span> kan flinke sprongen maken. Oude images blijven op schijf staan.</li>' +
        (anyVm ? '<li>VM\'s gaan via de guest agent: het token heeft het recht VM.GuestAgent.Unrestricted (Proxmox 9) of VM.Monitor (Proxmox 8) nodig. De uitvoer van een VM verschijnt pas als het klaar is.</li>' : '') +
        '</ul>',
      fields: [{ name: 'snap', label: 'Per VM of container eerst een snapshot maken (aanbevolen)', type: 'checkbox', value: true,
        hint: 'Op opslag zonder snapshots (gewoon LVM of een map) lukt dit niet; die gast wordt dan niet bijgewerkt. Zet de snapshot dan uit en maak eerst een back-up.' }],
      confirm: 'Bijwerken', kind: 'primary',
      validate: function () { return document.querySelectorAll('.modal [data-dock]:checked').length ? null : 'Kies minstens één VM of container'; },
      submit: function (v) {
        var targets = Array.prototype.map.call(document.querySelectorAll('.modal [data-dock]:checked'), function (c) {
          var p = c.getAttribute('data-dock').split('/'); return { server: p[0], vmid: +p[1] };
        });
        return PF.postJSON('/api/guest-updates/docker-update', { targets: targets, snapshot: v.snap }).then(function () {
          dockRunning = true; setTimeout(function () { followBulk('docker'); }, 50);
        });
      } });
  }
  function allApps() {
    var all = appTargets(data), list = [];
    if (!all.length) return;
    PFA.modal({ title: 'Alle apps bijwerken', wide: true,
      body: '<p style="margin:0 0 8px;line-height:1.55">De update-scripts van community-scripts stellen soms vragen; daarom gaan deze één voor één, elk in een eigen console. PVE Fleet voert <span class="mono">update</span> vanzelf in. Sluit je een console, dan volgt de volgende app; die kun je ook overslaan. Vink uit wat je nu niet wilt bijwerken.</p>' +
        all.map(function (x, i) {
          var m = mainApp(x);
          return '<label class="check" style="margin:0 0 6px"><input type="checkbox" data-app="' + i + '" checked><span><span class="mono">' + x.vmid + '</span> ' + e(x.name) + ': ' + e(m.name) + ' ' + e(m.installed || '') + ' → ' + e(m.latest || '') + '</span></label>';
        }).join(''),
      confirm: 'Beginnen', kind: 'primary',
      validate: function () { return document.querySelectorAll('.modal [data-app]:checked').length ? null : 'Kies minstens één app'; },
      submit: function () {
        list = Array.prototype.map.call(document.querySelectorAll('.modal [data-app]:checked'), function (c) { return all[+c.getAttribute('data-app')]; });
        return Promise.resolve();
      } }).then(function (ok) {
      if (!ok || !list.length) return;
      var i = 0;
      (function next() {
        if (i >= list.length) { PFA.toast('Alle apps zijn langsgeweest'); load(); return; }
        var x = list[i++], m = mainApp(x);
        PFA.guestUpdate(g(x), 'app', { app: m && m.name, installed: m && m.installed, latest: m && m.latest, queueText: 'App ' + i + ' van ' + list.length, onSkip: function () { setTimeout(next, 300); } }, function () {
          PF.postJSON('/api/guest-updates/' + encodeURIComponent(x.server) + '/check').then(function () {}, function () {});
          setTimeout(next, 600);
        });
      })();
    });
  }
  function schedText(d) {
    var sc = d.schedule || { mode: 'interval', hours: d.hours };
    var t = sc.mode === 'daily' ? 'elke dag om ' + sc.at + ' gecontroleerd' : (sc.hours === 1 ? 'elk uur gecontroleerd' : 'elke ' + sc.hours + ' uur gecontroleerd');
    return t;
  }
  function scheduleModal() {
    var sc = (data && data.schedule) || { mode: 'interval', hours: 6 };
    var hrs = [1, 2, 3, 6, 12, 24].map(function (h) { return { value: String(h), label: h === 1 ? 'elk uur' : 'elke ' + h + ' uur' }; });
    PFA.modal({ title: 'Hoe vaak controleren?', body: '<p class="muted" style="margin:0;line-height:1.55">Zo vaak kijkt PVE Fleet in de containers welke updates er klaarstaan. Met <strong>Nu controleren</strong> kan het altijd tussendoor.</p>',
      fields: [
        { name: 'mode', label: 'Wanneer', type: 'radio', value: sc.mode === 'daily' ? 'daily' : 'interval', options: [{ value: 'daily', label: 'Elke dag op een vast tijdstip' }, { value: 'interval', label: 'Om de zoveel uur' }] },
        { name: 'at', label: 'Tijdstip (elke dag)', type: 'time', value: sc.at || '05:00' },
        { name: 'hours', label: 'Om de zoveel uur', type: 'select', value: String(sc.hours || 6), options: hrs }
      ],
      confirm: 'Opslaan', kind: 'primary',
      submit: function (v) {
        return PF.postJSON('/api/guest-updates/schedule', v.mode === 'daily' ? { mode: 'daily', at: v.at } : { mode: 'interval', hours: +v.hours }).then(function () { PFA.toast('Opgeslagen'); load(); });
      } });
  }

  function setup(server) {
    var s = data.servers[server];
    return PF.getJSON('/api/guest-updates/setup').then(function (r) {
      var body = '<ol style="margin:0 0 10px;padding-left:20px;line-height:1.7">' +
        '<li>Open in Proxmox de shell van <strong>één node</strong> van ' + e(s.group) + ' (als root).</li>' +
        '<li>Plak dit commando. Het zet het controlescript in <span class="mono">/etc/pve/pvefleet/</span> (gedeeld in het cluster) en voegt de sleutel van PVE Fleet toe, beperkt tot dat script.</li></ol>' +
        '<pre class="log" style="max-height:200px;user-select:all" id="ct-cmd">' + e(r.command) + '</pre>' +
        '<button type="button" class="btn ghost" data-ctcopy="ct-cmd" style="margin:6px 0 10px">Kopiëren</button>' +
        '<p class="small muted" style="margin:0 0 6px">Het eindigt met <span class="mono">PVE Fleet UPDATECONTROLE: klaar op &lt;node&gt;</span>. Voor <strong>Docker bijwerken</strong> is een ander commando nodig: dat van de pagina Apps. Klik daarna op <strong>Inschakelen en testen</strong>. PVE Fleet maakt verbinding met elke node. Weigert een node de sleutel, plak het commando dan ook in de shell van die node.</p>' +
        (s.enabled ? '<details style="margin-top:8px"><summary class="small" style="cursor:pointer">Uitzetten en sleutel verwijderen</summary><p class="small muted" style="margin:6px 0">Klik op <strong>Uitzetten</strong> en plak dit op elke node:</p><pre class="log" style="user-select:all">' + e(r.remove) + '</pre></details>' : '');
      var extra = s.enabled ? [{ label: 'Uitzetten', onClick: function () {
        PF.postJSON('/api/guest-updates/' + encodeURIComponent(server) + '/settings', { enabled: false }).then(function () { PFA.toast('Uitgezet'); load(); });
      } }] : [];
      return PFA.modal({ title: 'Commando UPDATECONTROLE · ' + s.group, wide: true, body: body,
        fields: [{ name: 'port', label: 'SSH-poort van de nodes', value: '22', mono: true },
          { name: 'vms', type: 'checkbox', label: 'Ook Linux-VM\'s controleren (via de QEMU guest agent)', value: !!s.vms,
            hint: 'Alleen lezen: in de VM draait hetzelfde controlescript, dat niets installeert (het ververst hooguit de pakketlijsten). Vereist de guest agent in de VM en het recht VM.GuestAgent.Unrestricted (Proxmox 9) of VM.Monitor (Proxmox 8) voor het token; zie Instellingen › Rechten.' },
          { name: 'windows', type: 'checkbox', label: 'Ook Windows-VM\'s tellen (experimenteel)', value: !!s.windows,
            hint: 'Alleen lezen: PowerShell vraagt Windows Update hoeveel updates er klaarstaan en toont alleen dat aantal. Installeren doe je zelf in Windows. Werkt alleen met de guest agent en de optie hierboven.' },
          { name: 'docker', type: 'checkbox', label: 'Ook Docker-images in VM\'s en containers controleren', value: !!s.docker,
            hint: 'Alleen lezen: PVE Fleet vraagt bij Docker Hub, GitHub (ghcr.io), Quay of Google (gcr.io) of de tag een nieuwere image heeft dan die in de VM of container draait. Eigen registers en vastgepinde images worden overgeslagen. Bijwerken kan vanaf de pagina Updates (Docker bijwerken); daarvoor is de app-sleutel van de pagina Apps nodig.' }],
        extra: extra, confirm: 'Inschakelen en testen', kind: 'primary',
        submit: function (v) {
          return PF.postJSON('/api/guest-updates/' + encodeURIComponent(server) + '/settings', { enabled: true, port: v.port, vms: !!v.vms, windows: !!v.windows, docker: !!v.docker }).then(function () {
            PFA.toast('Ingeschakeld; PVE Fleet controleert nu de containers'); setTimeout(load, 800);
          });
        } });
    }, function (err) { PFA.toast(err.message, true); });
  }

  root.addEventListener('click', function (ev) {
    var b = ev.target.closest ? ev.target.closest('[data-ct]') : null;
    if (!b || !data) return;
    var a = b.getAttribute('data-ct');
    if (a === 'schedule') { ev.preventDefault(); return scheduleModal(); }
    if (a === 'allpkg') return allPackages();
    if (a === 'bulkview') return followBulk('pkg');
    if (a === 'dockview') return followBulk('docker');
    if (a === 'alldocker') return allDocker();
    if (a === 'allapps') return allApps();
    if (a === 'setup') return setup(b.getAttribute('data-s'));
    if (a === 'check') {
      b.disabled = true;
      return PF.postJSON('/api/guest-updates/' + encodeURIComponent(b.getAttribute('data-s')) + '/check').then(function () { PFA.toast('Controle gestart'); setTimeout(load, 500); },
        function (err) { b.disabled = false; PFA.toast(err.message, true); });
    }
    var x = data.guests[b.getAttribute('data-k')];
    if (!x) return;
    if (a === 'docker') return allDocker([x]);
    if (a === 'ssh') {
      var ipsOf = function (y) { return y.ips && y.ips.length ? y.ips : (y.ip ? [y.ip] : []); };
      if (ipsOf(x).length) return PFA.ssh(g(x), ipsOf(x), x.pm);
      // het IP-adres komt later binnen dan de uitslag: even vers ophalen voor we 'onbekend' zeggen
      return PF.getJSON('/api/guest-updates').then(function (d) { var y = d.guests[b.getAttribute('data-k')] || x; PFA.ssh(g(y), ipsOf(y), y.pm); }, function () { PFA.ssh(g(x), [], x.pm); });
    }
    var m = mainApp(x);
    var after = function () { PF.postJSON('/api/guest-updates/' + encodeURIComponent(x.server) + '/check').then(function () { setTimeout(load, 1500); }, function () {}); };
    if (a === 'os') PFA.guestUpdate(g(x), 'os', { pm: x.pm, count: x.count, security: x.security }, after);
    if (a === 'app') PFA.guestUpdate(g(x), 'app', { app: m && m.name, installed: m && m.installed, latest: m && m.latest }, after);
  });
  root.addEventListener('change', function (ev) {
    if (ev.target.id !== 'ct-only') return;
    onlyUpd = ev.target.checked;
    try { localStorage.setItem('pvef_ctupd_all', onlyUpd ? '0' : '1'); } catch (x) { /* niets */ }
    render(data);
  });
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest ? ev.target.closest('[data-ctcopy]') : null;
    if (!b) return;
    var text = document.getElementById(b.getAttribute('data-ctcopy')).textContent;
    var done = function (ok) { b.textContent = ok ? 'Gekopieerd ✓' : 'Selecteer en kopieer met Ctrl+C'; setTimeout(function () { b.textContent = 'Kopiëren'; }, 2500); };
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); }); return; }
    var ta = document.createElement('textarea'); ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    var ok = false; try { ok = document.execCommand('copy'); } catch (x) { ok = false; }
    document.body.removeChild(ta); done(ok);
  });
  load();
  // Tijdens een controle elke 2 seconden verversen (voortgang), anders elke 10 seconden
  var lastSlow = 0;
  setInterval(function () {
    if (window.PFA_MODAL_OPEN) return;
    var busy = data && Object.keys(data.servers).some(function (k) { return data.servers[k].checking; });
    if (busy || Date.now() - lastSlow > 10000) { lastSlow = Date.now(); load(); }
  }, 2000);
})();
