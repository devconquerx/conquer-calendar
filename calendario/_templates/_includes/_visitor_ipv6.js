// Solo memoria para los formularios. Cada consulta tiene un presupuesto acotado.
(function (w) {
  if (w.cqxIPv6 || !w.fetch || !w.AbortController) return;
  var brand = w.location.hostname.match(/(?:^|\.)(conquer(?:blocks|languages|finance|legal)\.com)$/);
  var domain = brand ? brand[1] : 'conquerblocks.com';
  var pending, last = '', checked = 0;

  function expand(ip) {
    if (!/^[23][a-f0-9]{3}:[a-f0-9:]+$/i.test(ip || '') || /:::/.test(ip)) return '';
    var halves = ip.toLowerCase().split('::');
    var left = halves[0].split(':');
    var right = halves[1] ? halves[1].split(':') : [];
    var zeros = 8 - left.length - right.length;
    if (halves.length > 2 || (halves.length === 2 ? zeros < 1 : zeros !== 0)) return '';
    var groups = left.concat(Array(zeros).fill('0'), right);
    if (!groups.every(function (s) { return s.length > 0 && s.length <= 4; })) return '';
    return groups.map(function (s) { return s.padStart(4, '0'); }).join(':');
  }

  async function probe(url, own) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, 350);
    try {
      var r = await fetch(url, { signal: controller.signal, credentials: 'omit',
        cache: 'no-store', referrerPolicy: 'no-referrer', redirect: 'error' });
      if (!r.ok) return '';
      return expand(own ? r.headers.get('X-Visitor-IPv6') : (await r.json()).ip);
    } catch (e) { return ''; }
    finally { clearTimeout(timer); }
  }

  w.cqxIPv6 = function (maxAge) {
    if (w.cqxGPC) return Promise.resolve('');
    if (pending) return pending;
    if (Date.now() - checked < maxAge) return Promise.resolve(last);
    pending = (async function () {
      last = await probe('https://ipv6.' + domain + '/ip', true) ||
        await probe('https://api6.ipify.org?format=json', false);
      checked = Date.now();
      pending = null;
      return last;
    })();
    return pending;
  };
  w.cqxIPv6Evento = function () {
    return Promise.race([w.cqxIPv6(15000), new Promise(function (resolve) {
      setTimeout(function () { resolve(''); }, 750);
    })]);
  };
  // Solo el colector de sGTM y solo con permiso. No enviar la IP como parámetro
  // de Analytics, ni incluirla en la URL o en el dataLayer.
  w.cqxIPv6PageView = async function () {
    if (!brand || !w.cqxMarketingPermitido) return;
    var ip = await w.cqxIPv6(10000);
    if (!w.cqxMarketingPermitido) return;
    try {
      document.cookie = '__Secure-cqx_v6=' + ip + '; Domain=' + domain +
        '; Path=/g/collect; Max-Age=' + (ip ? 20 : 0) + '; Secure; SameSite=Strict';
    } catch (e) { /* sGTM conserva la IP de la petición. */ }
  };
  w.addEventListener('online', function () { checked = 0; });
  if (w.navigator && w.navigator.connection && w.navigator.connection.addEventListener) {
    w.navigator.connection.addEventListener('change', function () { checked = 0; });
  }
})(window);
