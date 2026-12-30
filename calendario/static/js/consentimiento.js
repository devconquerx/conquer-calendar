/* Consentimiento de cookies propio, en sustitución de Cookiebot.
 *
 * Los valores por defecto de Consent Mode NO se ponen aquí: van en un script
 * síncrono en el <head> (_includes/_consentimiento.html), porque tienen que
 * estar antes de que cargue cualquier etiqueta de Google. Este fichero solo se
 * ocupa de la interfaz y de comunicar la decisión.
 *
 * Al decidir se hacen tres cosas, en este orden:
 *   1. `gtag('consent','update', …)` con las cuatro categorías traducidas a las
 *      claves de Consent Mode v2.
 *   2. Un `cookie_consent_<categoría>` al dataLayer por cada categoría
 *      aceptada, y un `cookie_consent_update` al final. Son exactamente los
 *      eventos que empuja la plantilla de Cookiebot en GTM, así que los
 *      triggers que ya existen en los contenedores siguen funcionando sin
 *      tocarlos.
 *   3. Se guarda la decisión en una cookie propia con su fecha y su versión.
 */
(function (w, d) {
  var COOKIE = 'cqx_consent';
  var cfg = w.__CONSENTIMIENTO__ || {};
  var quitarEscuchas = function () {};
  var caja = d.getElementById('cqx-consent');
  if (!caja) return;

  function gtag() { w.dataLayer = w.dataLayer || []; w.dataLayer.push(arguments); }

  // ---------------------------------------------------------------- guardado

  function leer() {
    if (w.cqxGPC) return { v: cfg.version, m: 0, s: 0, p: 0, a: 'gpc' };
    var m = d.cookie.match('(^|;)\\s*' + COOKIE + '\\s*=\\s*([^;]+)');
    if (!m) return null;
    try {
      var v = JSON.parse(decodeURIComponent(m[2]));
      // Si las categorías o los textos han cambiado, lo que se aceptó ya no es
      // lo que hay, así que se vuelve a preguntar.
      return v && v.v === cfg.version ? v : null;
    } catch (e) { return null; }
  }

  function guardar(c, accion) {
    var valor = encodeURIComponent(JSON.stringify({
      v: cfg.version, p: c.preferences ? 1 : 0, s: c.statistics ? 1 : 0,
      m: c.marketing ? 1 : 0, t: new Date().toISOString(), a: accion,
    }));
    // Doce meses, que es lo que recomienda la AEPD y lo que hacía Cookiebot.
    var caduca = new Date(Date.now() + 365 * 24 * 60 * 60 * 1000).toUTCString();
    var seguro = location.protocol === 'https:' ? ';Secure' : '';
    d.cookie = COOKIE + '=' + valor + ';path=/;expires=' + caduca + ';SameSite=Lax' + seguro;
  }

  // ---------------------------------------------------------------- difusión

  function comunicar(c) {
    w.cqxMarketingPermitido = !!c.marketing;
    var conceder = function (b) { return b ? 'granted' : 'denied'; };
    gtag('consent', 'update', {
      ad_storage: conceder(c.marketing),
      ad_user_data: conceder(c.marketing),
      ad_personalization: conceder(c.marketing),
      analytics_storage: conceder(c.statistics),
      personalization_storage: conceder(c.preferences),
      functionality_storage: 'granted',
      security_storage: 'granted',
    });
    w.dataLayer = w.dataLayer || [];
    ['preferences', 'statistics', 'marketing'].forEach(function (k) {
      if (c[k]) w.dataLayer.push({ event: 'cookie_consent_' + k });
    });
    w.dataLayer.push({ event: 'cookie_consent_update' });
    /* Para el código que no pasa por GTM —los píxeles de las pantallas de
       evento, que se cargan a mano (pixeles-evento.js)—: Consent Mode solo lo
       entienden las etiquetas de Google, así que Meta y TikTok necesitan que
       alguien les diga que ya hay permiso. */
    try {
      w.dispatchEvent(new CustomEvent('cqx:consent', { detail: c }));
    } catch (e) { /* navegador sin CustomEvent: se queda sin píxeles, no rompe */ }
  }

  // -------------------------------------------------------------- interfaz

  var panel = d.getElementById('cqx-consent-panel');
  var casillas = {
    preferences: d.getElementById('cqx-c-preferences'),
    statistics: d.getElementById('cqx-c-statistics'),
    marketing: d.getElementById('cqx-c-marketing'),
  };
  var ultimoFoco = null;
  var icono = d.getElementById('cqx-consent-icono');

  /* El icono queda flotando en cuanto se cierra el modal, como el de Cookiebot.
     No es decorativo: es la única forma de volver a abrirlo y de retirar el
     permiso, y retirarlo tiene que ser tan fácil como darlo. Solo aparece donde
     se ha preguntado; donde no se pregunta no hay nada que reconsiderar. */
  function pintarIcono() {
    if (!icono) return;
    icono.hidden = !(cfg.aplica && caja.hidden);
  }

  function mostrar() {
    ultimoFoco = d.activeElement;
    caja.hidden = false;
    pintarIcono();
    // El foco entra al diálogo, no a su primer botón: enfocar el botón le
    // pintaba el anillo de foco nada más abrirse, sin que nadie lo pulsara.
    // Desde aquí, un Tab lleva al primer botón; quien navega con teclado no
    // pierde nada.
    // `preventScroll` por si algún navegador intentara desplazar la página
    // hasta un elemento que ya está fijo en pantalla.
    caja.focus({ preventScroll: true });
  }

  function ocultar() {
    caja.hidden = true;
    pintarIcono();
    // Al cerrar, el foco va al icono: es donde acaba de quedar la acción, y
    // devolverlo al fondo de la página dejaría a quien navega con teclado sin
    // saber dónde está.
    if (icono && !icono.hidden) icono.focus();
    else if (ultimoFoco && ultimoFoco.focus) ultimoFoco.focus();
  }

  function decidir(c, accion) {
    if (w.cqxGPC) return ocultar();
    quitarEscuchas();
    guardar(c, accion);
    comunicar(c);
    ocultar();
  }

  function todas(valor) {
    return { preferences: valor, statistics: valor, marketing: valor };
  }

  function delPanel() {
    return {
      preferences: !!(casillas.preferences && casillas.preferences.checked),
      statistics: !!(casillas.statistics && casillas.statistics.checked),
      marketing: !!(casillas.marketing && casillas.marketing.checked),
    };
  }

  function pulsar(id, fn) {
    var b = d.getElementById(id);
    if (b) b.addEventListener('click', fn);
  }

  pulsar('cqx-aceptar', function () { decidir(todas(true), 'aceptar'); });
  pulsar('cqx-rechazar', function () { decidir(todas(false), 'rechazar'); });
  pulsar('cqx-personalizar', function () {
    var abierto = panel.hidden === false;
    panel.hidden = abierto;
    d.getElementById('cqx-personalizar').setAttribute('aria-expanded', String(!abierto));
  });
  pulsar('cqx-guardar', function () { decidir(delPanel(), 'personalizar'); });
  pulsar('cqx-consent-icono', function () { w.cqxConsent.abrir(); });

  // Sin botón de cerrar: cerrarlo sin elegir equivaldría a un consentimiento
  // que nadie ha dado. Escape tampoco lo cierra, por lo mismo.

  // Para el enlace de "configurar cookies" del pie: vuelve a abrirlo con lo que
  // haya guardado ya marcado, que es lo que exige poder retirar el permiso.
  w.cqxConsent = {
    abrir: function () {
      var y = leer();
      Object.keys(casillas).forEach(function (k) {
        if (casillas[k]) casillas[k].checked = y ? !!y[k[0]] : false;
      });
      panel.hidden = false;
      d.getElementById('cqx-personalizar').setAttribute('aria-expanded', 'true');
      mostrar();
    },
    estado: leer,
  };

  // ---------------------------------------------------------------- arranque

  if (w.cqxGPC) {
    comunicar(todas(false));
    var aviso = d.createElement('div');
    aviso.setAttribute('role', 'status');
    aviso.textContent = 'GPC respetado · Seguimiento publicitario desactivado';
    aviso.style.cssText = 'padding:8px;text-align:center;background:#fff;color:#333;font:12px sans-serif';
    d.body.appendChild(aviso);
    w.cqxConsent.abrir = function () { aviso.scrollIntoView({block: 'center'}); };
    return;
  }
  var guardado = cfg.forzar ? null : leer();   // con ?debug=1 se ignora lo guardado
  if (guardado) {
    comunicar({ preferences: !!guardado.p, statistics: !!guardado.s, marketing: !!guardado.m });
    pintarIcono();
    return;
  }

  if (!cfg.explicito) {
    /* Consentimiento implícito: en LATAM y Estados Unidos no hace falta pedir
       permiso antes, así que se concede desde el principio. */
    comunicar(todas(true));
    /* El aviso se enseña igualmente, pero no bloquea: se cierra al pulsar
       «Entendido» o en cuanto el visitante sigue navegando, que es justamente
       lo que significa «al continuar, aceptas». */
    if (!cfg.aplica) return;
    mostrar();
    var cerrarPorNavegar = function () {
      // Si abrió el panel a elegir, no se le cierra por debajo.
      if (panel && !panel.hidden) return;
      decidir(todas(true), 'navegar');
    };
    quitarEscuchas = function () {
      w.removeEventListener('scroll', alHacerScroll);
      d.removeEventListener('click', alPulsarFuera, true);
    };
    var alHacerScroll = function () { if (w.scrollY > 120) cerrarPorNavegar(); };
    var alPulsarFuera = function (ev) { if (!caja.contains(ev.target)) cerrarPorNavegar(); };
    w.addEventListener('scroll', alHacerScroll, { passive: true });
    d.addEventListener('click', alPulsarFuera, true);
    return;
  }

  // Consentimiento explícito: no se activa nada hasta que decida.
  mostrar();
})(window, document);
