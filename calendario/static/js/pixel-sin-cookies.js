/* Transporte web sin HTTP cookies ni SDK publicitario. */
(function (w) {
  var enviados = new Set();
  var clavesAtribucion = [
    'fbclid', 'ttclid', 'utm_source', 'utm_medium', 'utm_campaign',
    'utm_content', 'utm_term', 'utm_idcampaign', 'utm_adsetid', 'utm_adid'
  ];

  function urlAtribucion() {
    var actual = new URL(w.location.href);
    var destino = new URL(actual.pathname, actual.origin);
    clavesAtribucion.forEach(function (clave) {
      var valor = actual.searchParams.get(clave);
      if (valor) destino.searchParams.set(clave, valor);
    });
    return destino;
  }

  async function emailHasheado(email) {
    if (!email || !w.crypto || !w.crypto.subtle) return '';
    var datos = new TextEncoder().encode(email.trim().toLowerCase());
    if (!datos.length) return '';
    try {
      var digest = await w.crypto.subtle.digest('SHA-256', datos);
      return Array.from(new Uint8Array(digest), function (byte) {
        return byte.toString(16).padStart(2, '0');
      }).join('');
    } catch (error) {
      return '';
    }
  }

  function enviar(destino, cuerpo) {
    w.fetch(destino, {
      method: 'POST',
      mode: 'no-cors',
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      keepalive: true,
      body: cuerpo
    }).catch(function () {});
  }

  function esNuevo(pixel, evento, id) {
    if (!pixel || !evento) return false;
    var clave = JSON.stringify([pixel, evento, id]);
    if (enviados.has(clave)) return false;
    enviados.add(clave);
    return true;
  }

  w.cqxPixelSinCookies = async function (datos) {
    if (!datos.eventId || typeof w.fetch !== 'function') return;
    var enviarMeta = esNuevo(datos.meta, datos.metaEvent, datos.eventId);
    var enviarTikTok = esNuevo(datos.tiktok, datos.tiktokEvent, datos.eventId);
    if (!enviarMeta && !enviarTikTok) return;

    var pagina = datos.sinUrl ? null : urlAtribucion();
    var email = datos.emailHash || (datos.email ? await emailHasheado(datos.email) : '');
    var ahora = Date.now();
    if (enviarMeta) {
      // Parámetros del píxel web /tr, incluido eid para deduplicar con CAPI.
      var meta = new URLSearchParams({
        id: datos.meta, ev: datos.metaEvent, eid: datos.eventId, ts: String(ahora)
      });
      if (pagina) meta.set('dl', pagina.href);
      if (email) meta.set('ud[em]', email);
      if (datos.contentName) meta.set('cd[content_name]', datos.contentName);
      enviar('https://www.facebook.com/tr/', meta);
    }

    if (enviarTikTok) {
      // Formato del transporte web del píxel. Omitir los identificadores de
      // sesión/anónimos que el SDK obtiene mediante cookies o almacenamiento.
      var contexto = { pixel: { code: datos.tiktok } };
      if (pagina) {
        contexto.page = { url: pagina.href };
        var clic = pagina.searchParams.get('ttclid');
        if (clic) contexto.ad = { callback: clic + '.' + ahora };
      }
      if (email) contexto.user = { email: email };
      enviar('https://analytics.tiktok.com/api/v2/pixel', JSON.stringify({
        event: datos.tiktokEvent,
        event_id: datos.eventId,
        message_id: 'messageId-' + ahora + '-' + datos.eventId + '-' + datos.tiktok,
        timestamp: new Date(ahora).toISOString(),
        context: contexto,
        properties: datos.contentName ? { content_name: datos.contentName } : {}
      }));
    }
  };
  var reserva = w.document.getElementById('cqx-schedule-pixel-sin-cookies');
  if (reserva) w.cqxPixelSinCookies(JSON.parse(reserva.textContent));
})(window);
