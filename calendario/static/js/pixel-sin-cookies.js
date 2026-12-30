/* Transporte web sin HTTP cookies ni SDK publicitario. */
(function (w) {
  if (w.cqxGPC || w.navigator?.globalPrivacyControl === true) return;
  var enviados = new Set();
  var formatoId = /^(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}|[0-9]{13}_[a-z0-9]{1,6})$/i;
  var clavesAtribucion = [
    'fbclid', 'ttclid', 'utm_source', 'utm_medium', 'utm_campaign',
    'utm_content', 'utm_term', 'utm_idcampaign', 'utm_adsetid', 'utm_adid'
  ];

  function estadoBanner() {
    var config = w.__CONSENTIMIENTO__;
    if (!config) return { decision: 'desconocido', modo: 'desconocido' };
    var estado = !config.forzar && w.cqxConsent?.estado?.();
    var decision = 'sin_decidir';
    if (estado && estado.a !== 'navegar') {
      if (estado.m === 0) decision = 'rechazado';
      else if (estado.m === 1) {
        decision = config.explicito || ['aceptar', 'personalizar'].includes(estado.a) ? 'aceptado' : 'historico';
      } else decision = 'desconocido';
    }
    return {
      decision: decision,
      modo: config.explicito ? 'explicito' : 'implicito',
      permiso: w.cqxMarketingPermitido,
    };
  }

  w.cqxAuditarConversion = function (escuela, evento, eventId, ruta, campos, estado) {
    if (!escuela || !formatoId.test(eventId)) return;
    try {
      var datos = Object.assign({}, estado || estadoBanner(), {
        escuela: escuela, evento: evento, event_id: eventId, ruta: ruta,
        campos: Object.keys(campos).filter(function (clave) { return campos[clave]; }),
      });
      w.fetch('/f/api/auditoria-conversion/', {
        method: 'POST', credentials: 'omit', referrerPolicy: 'no-referrer',
        keepalive: true, body: JSON.stringify(datos),
      }).catch(function () {});
    } catch (error) { /* La auditoría nunca interrumpe una conversión. */ }
  };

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

    var estado = datos.estadoBanner || estadoBanner();
    var pagina = datos.sinUrl ? null : urlAtribucion();
    var email = datos.emailHash || (datos.email ? await emailHasheado(datos.email) : '');
    var campos = {
      url: pagina, email_hash: email,
      fbclid: pagina && pagina.searchParams.has('fbclid'),
      ttclid: pagina && pagina.searchParams.has('ttclid'),
      utm: pagina && clavesAtribucion.slice(2).some(function (clave) { return pagina.searchParams.has(clave); }),
      contenido: datos.contentName,
    };
    var ahora = Date.now();
    if (enviarMeta) {
      // Parámetros del píxel web /tr, incluido eid para deduplicar con CAPI.
      var meta = new URLSearchParams({
        id: datos.meta, ev: datos.metaEvent, eid: datos.eventId, ts: String(ahora)
      });
      if (pagina) meta.set('dl', pagina.href);
      if (email) meta.set('ud[em]', email);
      if (datos.metaValue > 0) {
        meta.set('cd[value]', String(datos.metaValue));
        meta.set('cd[currency]', 'EUR');
      }
      if (datos.contentName) meta.set('cd[content_name]', datos.contentName);
      enviar('https://www.facebook.com/tr/', meta);
      w.cqxAuditarConversion(datos.escuela, datos.metaEvent, datos.eventId, 'meta_http', campos, estado);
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
        is_onsite: false,
        timestamp: new Date(ahora).toISOString(),
        context: contexto,
        properties: datos.contentName ? { content_name: datos.contentName } : {}
      }));
      // Muestrear las vistas, que tienen mucho más volumen que las conversiones.
      if (datos.tiktokEvent !== 'Pageview' || Math.random() < 0.1) {
        w.cqxAuditarConversion(datos.escuela, datos.tiktokEvent, datos.eventId, 'tiktok_http', campos, estado);
      }
    }
  };

  w.cqxPageViewTikTokSinCookies = function (pixel, escuela) {
    if (!pixel || w.cqxMarketingPermitido !== false || w.ttq || typeof w.fetch !== 'function') return;

    var id = w.crypto?.randomUUID?.() || Date.now() + '_' + Math.random().toString(36).slice(2, 8);

    // El fetch sin cookies puede fallar o devolver una respuesta opaca.
    // Si la persona acepta, conservar la primera vista del SDK con el mismo
    // ID: track permite enviar event_id y TikTok puede deduplicar ambas copias.
    var cola = w.ttq = [];
    cola.push = function (comando) {
      if (cola._i?.[pixel] && Array.isArray(comando) && comando.length === 1 && comando[0] === 'page') {
        delete cola.push;
        arguments[0] = ['track', 'Pageview', {}, { event_id: id }];
      }
      return Array.prototype.push.apply(cola, arguments);
    };

    w.cqxPixelSinCookies({
      escuela: escuela, tiktok: pixel, tiktokEvent: 'Pageview', eventId: id,
    });
  };

  var script = w.document.currentScript;
  if (script?.dataset.cqxTiktokPageview) {
    w.cqxPageViewTikTokSinCookies(script.dataset.cqxTiktokPageview, script.dataset.cqxEscuela);
  }
  var reserva = w.document.getElementById('cqx-schedule-pixel-sin-cookies');
  if (reserva) w.cqxPixelSinCookies(JSON.parse(reserva.textContent));
})(window);
