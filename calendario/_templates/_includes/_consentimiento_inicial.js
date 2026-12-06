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
