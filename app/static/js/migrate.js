/* VM/CT verhuizen naar een ander cluster of een andere server: afsluiten, back-up, terugzetten, starten op het doel. */
(function () {
  'use strict';
  var e = PF.esc;
  function typeName(t) { return t === 'qemu' ? 'VM' : 'CT'; }
  function opts(list, value) {
    return list.map(function (o) { return '<option value="' + e(o.value) + '"' + (String(o.value) === String(value) ? ' selected' : '') + '>' + e(o.label) + '</option>'; }).join('');
  }
  function setOptions(sel, list, value) { sel.innerHTML = opts(list, value); }

  function nicRow(n, bridges) {
    var have = bridges && bridges.indexOf(n.bridge) >= 0, sel;
    if (bridges) {
      var o = [];
      if (!have) o.push('<option value="">— kies een bridge —</option>');
      bridges.forEach(function (b) { o.push('<option value="' + e(b) + '"' + (b === n.bridge ? ' selected' : '') + '>' + e(b) + '</option>'); });
      sel = '<select class="input nic-br" data-nic="' + e(n.key) + '" aria-label="Bridge voor ' + e(n.key) + '">' + o.join('') + '</select>';
    } else {
      sel = '<input class="input mono nic-br" data-nic="' + e(n.key) + '" value="' + e(n.bridge) + '" aria-label="Bridge voor ' + e(n.key) + '" autocomplete="off">';
    }
    var facts = [];
    if (n.name) facts.push(e(n.name));
    if (n.ip) facts.push('IP ' + e(n.ip));
    if (n.mac) facts.push('MAC ' + e(n.mac));
    return '<div style="display:grid;grid-template-columns:minmax(0,1fr) 120px;gap:8px;align-items:end;margin-bottom:10px">' +
      '<div><div class="small" style="margin-bottom:4px"><span class="mono">' + e(n.key) + '</span> <span class="muted">' + facts.join(' · ') + '</span></div>' + sel +
      (bridges && !have ? '<div class="small c-warn" style="margin-top:4px"><span>De bridge</span> <span class="mono">' + e(n.bridge || '—') + '</span> <span>bestaat niet op deze node</span></div>' : '') + '</div>' +
      '<div><div class="small muted" style="margin-bottom:4px">VLAN-tag</div><input class="input mono nic-tag" data-nic="' + e(n.key) + '" data-orig="' + e(n.tag) + '" value="' + e(n.tag) + '" placeholder="geen" aria-label="VLAN-tag voor ' + e(n.key) + '" autocomplete="off"></div></div>';
  }

  /* g: { server, node, type, vmid, name, status } */
  window.PFM = { open: function (g) {
    PF.getJSON('/api/restore/targets').then(function (d) {
      var avail = (d.targets || []).filter(function (t) { return t.server !== g.server && t.reachable && t.nodes.length; });
      if (!avail.length) { PFA.toast('Er is geen andere server of cluster met een online node om naar te verhuizen', true); return; }
      show(g, avail);
    }, function (err) { PFA.toast(err.message, true); });
  } };

  function show(g, avail) {
    var first = avail[0], ctx = { prep: null, seq: 0, touched: {} };
    var tn = typeName(g.type);
    var fields = [
      { name: 'target', label: 'Verhuizen naar', type: 'select', value: first.server, options: avail.map(function (t) { return { value: t.server, label: t.name + (t.kind === 'cluster' ? ' (cluster)' : '') }; }) },
      { name: 'node', label: 'Node', type: 'select', value: first.nodes[0], options: first.nodes.map(function (n) { return { value: n, label: n }; }) },
      { name: 'new_vmid', label: 'ID op het doel', type: 'number', value: g.vmid, hint: 'moet vrij zijn' },
      { name: 'storage', label: 'Opslag voor de schijven (doel)', type: 'select', value: '', options: [{ value: '', label: 'Laden…' }] },
      { name: 'backup_storage', label: 'Back-upopslag voor de overdracht', type: 'select', value: '', options: [{ value: '', label: 'Laden…' }],
        hint: 'Moet op beide kanten dezelfde NFS/SMB-share of Proxmox Backup Server zijn' },
      { name: 'start', label: 'Starten op het doel na het terugzetten', type: 'checkbox', value: true },
      { name: 'unique', label: 'Nieuw MAC-adres geven', type: 'checkbox', value: false,
        hint: 'Laat dit uit als de VM/CT hetzelfde MAC-adres en IP-adres moet houden; de bron blijft immers gestopt.' },
      { name: 'disable_onboot', label: 'Op de bron "Start bij opstarten" uitzetten', type: 'checkbox', value: true,
        hint: 'Zo start de oude VM/CT niet vanzelf weer op als die node herstart.' }
    ];
    var body = '<div class="small"><strong>' + e(g.name) + '</strong> <span class="typebadge">' + tn + '</span> <span class="mono muted">' + g.vmid + '</span> <span class="muted">· ' + e(g.status === 'running' ? 'draait' : 'gestopt') + '</span></div>' +
      '<p class="small muted" style="margin:8px 0 0">Volgorde: afsluiten op de bron → back-up → terugzetten op het doel → starten. De VM/CT is onbereikbaar tot hij op het doel draait; hoe lang dat duurt hangt af van de grootte. De bron blijft gestopt staan; verwijderen doe je zelf.</p>' +
      '<div id="mg-info" class="small muted" style="margin-top:8px" role="status" aria-live="polite"></div>';
    return PFA.modal({ title: 'VM/CT verhuizen naar een ander cluster', wide: true, body: body, fields: fields, confirm: 'Verhuizen', kind: 'danger',
      onRender: function (root) {
        var form = root.querySelector('form');
        var fT = root.querySelector('[name="target"]'), fN = root.querySelector('[name="node"]'), fV = root.querySelector('[name="new_vmid"]');
        var fS = root.querySelector('[name="storage"]'), fB = root.querySelector('[name="backup_storage"]');
        var info = root.querySelector('#mg-info');
        var nets = document.createElement('div'), warn = document.createElement('div');
        warn.className = 'small'; warn.setAttribute('role', 'status');
        var idnote = document.createElement('div'); idnote.className = 'small'; idnote.style.marginTop = '-6px';
        fV.closest('label').parentNode.insertBefore(idnote, fV.closest('label').nextSibling);
        form.appendChild(nets); form.appendChild(warn);
        root.querySelector('.modal').addEventListener('change', function (ev) { if (ev.target && ev.target.name) ctx.touched[ev.target.name] = true; });
        root.querySelector('.modal').addEventListener('input', function (ev) { if (ev.target && ev.target.name) ctx.touched[ev.target.name] = true; });

        function checkId() {
          var u = ctx.prep && ctx.prep.used_ids ? ctx.prep.used_ids[String(parseInt(fV.value, 10))] : null;
          idnote.innerHTML = u ? '<span class="c-crit"><span>Dit ID is al in gebruik door</span> <strong>' + e(u) + '</strong></span>' : '';
        }
        fV.addEventListener('input', checkId);

        function prepare() {
          var seq = ++ctx.seq;
          ctx.prep = null;
          info.textContent = 'Controleren…';
          nets.replaceChildren(); warn.replaceChildren();
          setOptions(fS, [{ value: '', label: 'Laden…' }], ''); setOptions(fB, [{ value: '', label: 'Laden…' }], '');
          PF.getJSON('/api/migrate/prepare?server=' + encodeURIComponent(g.server) + '&vmid=' + g.vmid + '&type=' + g.type +
            '&target=' + encodeURIComponent(fT.value) + '&node=' + encodeURIComponent(fN.value)).then(function (r) {
            if (seq !== ctx.seq) return;
            ctx.prep = r; fill(r);
          }, function (err) {
            if (seq !== ctx.seq) return;
            info.innerHTML = '<span class="c-crit">' + e(err.message) + '</span>';
            setOptions(fS, [{ value: '', label: '—' }], ''); setOptions(fB, [{ value: '', label: '—' }], '');
          });
        }

        function fill(r) {
          var c = r.config, parts = [];
          if (c) {
            if (c.cores) parts.push(e(c.cores) + ' cores');
            if (c.memory) parts.push(PF.bytes(c.memory * 1048576) + ' RAM');
            c.disks.forEach(function (dk) { parts.push('<span class="mono">' + e(dk.key) + '</span> ' + e(dk.size || '?')); });
            info.innerHTML = parts.join(' · ');
          } else {
            info.innerHTML = '<span class="c-warn"><span>De instellingen konden niet gelezen worden.</span> <span class="mono">' + e(r.config_error || '') + '</span></span>';
          }
          setOptions(fS, r.storages.length ? r.storages.map(function (s) { return { value: s.name, label: s.name + ' (' + PF.bytes(s.free) + ' vrij)' }; })
            : [{ value: '', label: '— geen opslag voor schijven op deze node —' }], r.storages.length ? r.storages[0].name : '');
          setOptions(fB, r.backup_storages.length ? r.backup_storages.map(function (s) {
            return { value: s.name, label: s.name + (s.visible === true ? ' ✓ zichtbaar op het doel' : (s.visible === false ? ' — niet zichtbaar op het doel' : (s.network ? '' : ' (lokaal)'))) };
          }) : [{ value: '', label: '— geen back-upopslag op de bron —' }], r.backup_storages.length ? r.backup_storages[0].name : '');
          if (!ctx.touched.new_vmid) fV.value = r.used_ids[String(g.vmid)] ? r.nextid : g.vmid;
          checkId();
          nets.innerHTML = c && c.nets.length ? '<div class="small muted" style="text-transform:uppercase;letter-spacing:.6px;margin:4px 0 8px">Netwerk op het doel</div>' + c.nets.map(function (n) { return nicRow(n, r.bridges); }).join('') : '';
          var w = [], vis = r.backup_storages.filter(function (s) { return s.visible === true; });
          if (r.ha) w.push('<div class="c-crit"><span>Deze VM/CT staat onder High Availability. Haal hem eerst uit HA, anders start Proxmox hem op de bron meteen weer op.</span></div>');
          if (!r.backup_storages.length) w.push('<div class="c-crit"><span>De bron heeft geen back-upopslag. Voeg in Proxmox een NFS/SMB-share of Proxmox Backup Server toe die ook het andere cluster kent.</span></div>');
          else if (!vis.length) w.push('<div class="c-warn"><span>PVE Fleet kan niet bevestigen dat het doel dezelfde back-upopslag ziet. Komt de back-up straks niet door, dan start de bron weer op en blijft de back-up staan. Voeg dezelfde share of PBS-opslag toe op het doel (Datacenter › Opslag › Toevoegen, inhoud "VZDump back-upbestand").</span></div>');
          if (g.status === 'running') w.push('<div class="c-warn"><span>De VM/CT wordt afgesloten (na 3 minuten geforceerd gestopt).</span></div>');
          if (c && c.bind_mounts && c.bind_mounts.length) w.push('<div class="c-warn"><span>Bind mounts:</span> <span class="mono">' + e(c.bind_mounts.join(', ')) + '</span>. <span>Proxmox laat die mogelijk alleen root@pam terugzetten, en de map moet op het doel bestaan.</span></div>');
          if (c && c.unprivileged === false) w.push('<div class="c-warn"><span>Dit is een privileged container.</span> <span>Proxmox laat die mogelijk alleen root@pam terugzetten.</span></div>');
          warn.innerHTML = w.join('');
        }
        fT.addEventListener('change', function () {
          var t = avail.filter(function (x) { return x.server === fT.value; })[0];
          setOptions(fN, t.nodes.map(function (n) { return { value: n, label: n }; }), t.nodes[0]);
          prepare();
        });
        fN.addEventListener('change', prepare);
        prepare();
      },
      validate: function (v) {
        if (!ctx.prep) return 'Wacht tot de controle klaar is';
        if (ctx.prep.ha) return 'Haal de VM/CT eerst uit High Availability';
        var id = parseInt(v.new_vmid, 10);
        if (!(id >= 100)) return 'Kies een geldig ID (een getal vanaf 100)';
        if (ctx.prep.used_ids[String(id)]) return 'Dit ID is al in gebruik door ' + ctx.prep.used_ids[String(id)];
        if (!v.storage) return 'Kies een opslag voor de schijven';
        if (!v.backup_storage) return 'Kies een back-upopslag op de bron';
        var bad = Array.prototype.filter.call(document.querySelectorAll('.modal .nic-br'), function (s) { return !s.value.trim(); })[0];
        if (bad) return 'Kies een bridge voor ' + bad.getAttribute('data-nic');
        return null;
      },
      submit: function (v) {
        var nets = {};
        Array.prototype.forEach.call(document.querySelectorAll('.modal .nic-br'), function (s) {
          var k = s.getAttribute('data-nic'), n = ((ctx.prep.config || {}).nets || []).filter(function (x) { return x.key === k; })[0];
          var tagEl = document.querySelector('.modal .nic-tag[data-nic="' + k + '"]'), spec = {};
          if (n && s.value.trim() !== n.bridge) spec.bridge = s.value.trim();
          if (tagEl && tagEl.value.trim() !== tagEl.getAttribute('data-orig')) spec.tag = tagEl.value.trim() || 'none';
          if (spec.bridge !== undefined || spec.tag !== undefined) nets[k] = spec;
        });
        return PF.postJSON('/api/migrate/start', { server: g.server, vmid: g.vmid, type: g.type, target: v.target, node: v.node, new_vmid: parseInt(v.new_vmid, 10),
          storage: v.storage, backup_storage: v.backup_storage, unique: v.unique, start: v.start, disable_onboot: v.disable_onboot, nets: nets }).then(function (res) {
          PFA.toast(res.message);
          setTimeout(function () { location.href = '/restore'; }, 900);
        });
      } });
  }
})();
