/* Instellingen exporteren (gewone link) en weer inlezen. */
(function () {
  var e = PF.esc;
  var file = document.getElementById('tr-file'), btn = document.getElementById('tr-import'), msg = document.getElementById('tr-msg');
  if (!file || !btn) return;
  var parsed = null;
  function say(html, cls) { msg.innerHTML = '<div class="' + (cls || 'muted') + ' small" style="line-height:1.55">' + html + '</div>'; }
  file.addEventListener('change', function () {
    parsed = null; btn.disabled = true; msg.innerHTML = '';
    var f = file.files && file.files[0];
    if (!f) return;
    if (f.size > 256 * 1024) return say('Dit bestand is te groot voor een exportbestand.', 'c-crit');
    var r = new FileReader();
    r.onload = function () {
      try { parsed = JSON.parse(String(r.result)); } catch (x) { return say('Dit bestand is geen geldige JSON.', 'c-crit'); }
      if (!parsed || parsed.kind !== 'pvefleet-settings') { parsed = null; return say('Dit is geen exportbestand van PVE Fleet.', 'c-crit'); }
      btn.disabled = false;
      say('Klaar om in te lezen: bestand van versie ' + e(String(parsed.version || '?')) + '.');
    };
    r.onerror = function () { say('Het bestand kon niet worden gelezen.', 'c-crit'); };
    r.readAsText(f);
  });
  btn.addEventListener('click', function () {
    if (!parsed) return;
    PFA.modal({
      title: 'Instellingen inlezen?',
      body: '<p style="margin:0;line-height:1.55">De indeling van het Overzicht, de meldingsinstellingen en de update-instellingen van de servers die hier ook bestaan worden overschreven. Geheimen en servers blijven zoals ze zijn.</p>',
      confirm: 'Inlezen', kind: 'primary'
    }).then(function (ok) {
      if (!ok) return;
      btn.disabled = true;
      PF.postJSON('/api/settings/import', parsed).then(function (r) {
        var html = '<b class="c-ok">Ingelezen.</b><ul style="margin:6px 0 0 18px">' + (r.done || []).map(function (x) { return '<li>' + e(x) + '</li>'; }).join('') + '</ul>';
        if ((r.skipped || []).length) html += '<div class="c-warn" style="margin-top:6px">Overgeslagen:</div><ul style="margin:4px 0 0 18px">' + r.skipped.map(function (x) { return '<li>' + e(x) + '</li>'; }).join('') + '</ul>';
        say(html);
        parsed = null; file.value = '';
      }, function (err) { say(e(err.message || 'Inlezen mislukt.'), 'c-crit'); btn.disabled = false; });
    });
  });
})();
