  // Antes de Consent Mode y de cualquier loader, incluso en las páginas externas.
  w.cqxGPC = {{ consentimiento.gpc|yesno:"true,false" }} ||
    w.navigator?.globalPrivacyControl === true || /(?:^|;\s*)cqx_gpc=1(?:;|$)/.test(document.cookie);
  if (w.cqxGPC) {
    var dominioGPC = (w.location?.hostname || '').match(/(?:^|\.)(conquer(?:blocks|finance|languages|legal|x)\.com)$/);
    var seguroGPC = w.location?.protocol === 'https:' ? '; Secure' : '';
    var raizGPC = dominioGPC ? '; Domain=' + dominioGPC[1] : '';
    document.cookie = 'cqx_gpc=1; Path=/; Max-Age=31536000; SameSite=Lax' + seguroGPC + raizGPC;
    document.cookie.split(';').forEach(function (par) {
      var nombre = par.trim().split('=')[0];
      if (!/^(?:_fbp|_fbc|_ttp|_tt_enable_cookie|ttcsid(?:_\w+)?|_ga(?:_\w+)?|_gid|_gat(?:_\w+)?|_gcl_\w+|_gac_\w+|__Secure-cqx_v6|cqx_calendly_event_uuid)$/.test(nombre)) return;
      var borrar = nombre + '=; Path=/; Max-Age=0; SameSite=Lax' + seguroGPC;
      document.cookie = borrar;
      if (raizGPC) document.cookie = borrar + raizGPC;
    });
  }
  // La mera existencia de la cookie no concede ninguna categoría.
  var cookie = document.cookie.match(/(?:^|;\s*)cqx_consent=([^;]+)/);
  var guardado = null;
  if (cookie && !forzar) {
    try {
      var decision = JSON.parse(decodeURIComponent(cookie[1]));
      if (decision && decision.v === {{ consentimiento.version }}) guardado = decision;
    } catch (e) { /* Cookie ilegible: aplicar el valor predeterminado regional. */ }
  }
  var inicial = (explicito && !guardado) ? 'denied' : 'granted';
  function permiso(categoria) {
    if (w.cqxGPC && categoria !== 'p') return 'denied';
    if (!guardado) return inicial;
    return guardado[categoria] === 1 ? 'granted' : 'denied';
  }
  w.cqxMarketingPermitido = permiso('m') === 'granted';
  gtag('consent', 'default', {
    ad_storage: permiso('m'),
    ad_user_data: permiso('m'),
    ad_personalization: permiso('m'),
    analytics_storage: permiso('s'),
    personalization_storage: permiso('p'),
    functionality_storage: 'granted',
    security_storage: 'granted',
    wait_for_update: 500,
  });
