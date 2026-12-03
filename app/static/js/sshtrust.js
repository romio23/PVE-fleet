/* Nieuwe SSH-hostsleutels van nodes: de beheerder moet ze zelf vertrouwen (nooit automatisch). */
(function () {
  var box = document.getElementById('ssh-trust');
  if (!box || !window.PF) return;
  var e = PF.esc, timer = null;
  function render(list) {
    box.innerHTML = list.map(function (p) {
      return '<section class="banner warn" role="alert"><div class="txt"><div class="ttl">Nieuwe SSH-hostsleutel van ' + e(p.host) + '</div>' +
        '<div class="desc">Vingerafdruk <span class="mono">' + e(p.fp) + '</span> (' + e(p.type) + '). Vertrouw hem alleen als dit overeenkomt met de node zelf: ' +
        '<span class="mono">ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</span></div></div>' +
        '<button type="button" class="btn primary" data-trust="' + e(p.host) + '" data-fp="' + e(p.fp) + '">Vertrouwen</button>' +
        '<button type="button" class="btn ghost" data-dismiss="' + e(p.host) + '">Negeren</button></section>';
    }).join('');
  }
  function refresh() {
    PF.getJSON('/api/ssh/pending').then(function (d) { render(d.pending || []); }, function (err) {
      if (err && (err.status === 401 || err.status === 403)) clearInterval(timer);
    });
  }
  box.addEventListener('click', function (ev) {
    var b = ev.target.closest('button');
    if (!b) return;
    var host = b.getAttribute('data-trust') || b.getAttribute('data-dismiss');
    if (!host) return;
    b.disabled = true;
    var req = b.getAttribute('data-trust') ? PF.postJSON('/api/ssh/trust', { host: host, fingerprint: b.getAttribute('data-fp') })
      : PF.postJSON('/api/ssh/dismiss', { host: host });
    req.then(refresh, function (err) { if (window.PFA) PFA.toast(err.message, true); refresh(); });
  });
  refresh();
  timer = setInterval(refresh, 10000);
})();
