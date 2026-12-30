/* Sonda del píxel de Meta en las páginas del funnel (ver SondaPixelDiaria).
 *
 * Al salir de la página manda una sola señal, anónima, con lo que llegó a pasar:
 * si cargó GTM, si cargó el píxel (fbevents.js), si salió alguna petición a
 * facebook.com/tr (el PageView), si había cookie _fbp, cuánto estuvo y en qué
 * estado quedó el consentimiento. El servidor la suma a un contador diario por
 * navegador. Sirve para saber en qué navegadores se pierde el píxel; no guarda
 * nada de la persona.
 *
 * Va con sendBeacon y text/plain: sin preflight, sobrevive al cierre de la
 * página y nunca bloquea nada. Si algo falla, no se mide y ya.
 */
(function (w, d) {
  if (w.cqxGPC) return;
  try {
    if (!w.navigator || !w.navigator.sendBeacon || !w.performance) return;
    // El búfer de Resource Timing es de 250 entradas por defecto; la landing
    // carga suficientes recursos como para que el píxel quedara fuera.
    if (w.performance.setResourceTimingBufferSize) w.performance.setResourceTimingBufferSize(1000);

    var raiz = d.getElementById('funnel-root');
    var enviado = false;

    function hubo(patron) {
      var r = w.performance.getEntriesByType ? w.performance.getEntriesByType('resource') : [];
      for (var i = 0; i < r.length; i++) if (patron.test(r[i].name)) return true;
      return false;
    }

    function consentimiento() {
      var c = w.__CONSENTIMIENTO__ || {};
      if (!c.explicito) return 'implicito';
      var e = w.cqxConsent && w.cqxConsent.estado && w.cqxConsent.estado();
      if (!e) return 'sin_decidir';
      return e.m ? 'aceptado' : 'rechazado';
    }

    function permanencia() {
      var s = w.performance.now() / 1000;
      return s < 3 ? '<3s' : s < 10 ? '3-10s' : s < 30 ? '10-30s' : '>30s';
    }

    function enviar() {
      if (enviado) return;
      enviado = true;
      var fbq = w.fbq;
      var datos = {
        escuela: (raiz && raiz.getAttribute('data-escuela')) || '',
        etapa: (raiz && raiz.getAttribute('data-stage')) || '',
        gtm: !!w.google_tag_manager,
        pixel: hubo(/connect\.facebook\.net\/.*fbevents/) || !!(fbq && typeof fbq.getState === 'function'),
        pageview: hubo(/facebook\.com\/tr\b/),
        fbp: /(^|;\s*)_fbp=/.test(d.cookie),
        consentimiento: consentimiento(),
        permanencia: permanencia(),
      };
      w.navigator.sendBeacon('/f/api/sonda-pixel/', new Blob([JSON.stringify(datos)], { type: 'text/plain' }));
    }

    d.addEventListener('visibilitychange', function () { if (d.visibilityState === 'hidden') enviar(); });
    w.addEventListener('pagehide', enviar);
  } catch (e) { /* medición: nunca rompe la página */ }
})(window, document);
