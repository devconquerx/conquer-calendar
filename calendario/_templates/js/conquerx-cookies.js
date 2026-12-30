{% comment %}
  Banner de consentimiento en un solo fichero, para las páginas que NO sirve
  Django.

  El dominio de cada marca está partido en dos: los embudos y las páginas de
  evento las sirve esta aplicación, y el resto Webflow. El banner vivía solo en
  las plantillas de Django, así que en la mitad de Webflow seguía saliendo el de
  Cookiebot. Esto lo empaqueta para que Webflow lo cargue con una línea en su
  código global:

      <script src="https://www.conquerblocks.com/f/conquerx-cookies.js"></script>

  Va ANTES del snippet de GTM, y sin `async` ni `defer`: los valores por defecto
  de Consent Mode tienen que estar puestos antes de que exista cualquier
  etiqueta de Google, o esa primera medición se escapa sin permiso. Todo lo que
  toca el DOM sí espera a que haya DOM.

  Se sirve desde el dominio de la marca (no desde calendar.conquerx.com) por una
  razón concreta: la ruta pasa por el Worker de Cloudflare, que es quien añade
  `X-Visitor-Country`. Sin esa cabecera no sabríamos de qué país entra el
  visitante y habría que asumir Europa para todo el mundo — banner bloqueante en
  LATAM y en Estados Unidos, donde la ley no lo pide.

  Los estilos y el marcado salen de los mismos includes que usan las páginas de
  Django, así que el banner es literalmente el mismo en los dos lados. Y la
  cookie `cqx_consent` es del dominio, no de la aplicación: quien decide en una
  página de Webflow llega al embudo con su decisión ya tomada, y al revés.
{% endcomment %}
(function (w, d) {
  'use strict';

  // Si la página ya trae el banner (una de Django), no hay nada que hacer: sus
  // plantillas lo incluyen entero y montarlo dos veces daría dos diálogos.
  if (w.__CONSENTIMIENTO__) return;

  w.dataLayer = w.dataLayer || [];
  function gtag() { w.dataLayer.push(arguments); }

  var explicito = {{ consentimiento.explicito|yesno:"true,false" }};
  var forzar = {{ consentimiento.forzado|yesno:"true,false" }};   // ?debug=1
{% include "_includes/_consentimiento_inicial.js" %}

  w.__CONSENTIMIENTO__ = {
    aplica: {{ consentimiento.aplica|yesno:"true,false" }},
    explicito: explicito,
    forzar: forzar,
    version: {{ consentimiento.version }},
    origen: 'bundle',
  };

{% if gtm.id %}
{% include "_includes/_visitor_ipv6.js" %}
  if (w.cqxMarketingPermitido && w.cqxIPv6) w.cqxIPv6(10000);
{% endif %}
{% if pixel_sin_cookies %}
{{ pixel_sin_cookies|safe }}
  if (!w.cqxGPC) w.cqxPageViewTikTokSinCookies('{{ gtm.tiktok_pixel|escapejs }}', '{{ gtm.escuela|escapejs }}');
{% endif %}

{% if gtm.id %}
  // El snippet de Webflow crea el script e inserta el elemento inmediatamente.
  // Diferir su URL permite conservar su dataLayer y cargar el contenedor una sola vez.
  var cargadorPendiente = null;
  var contenedorCargado = false;
  function esContenedor(valor) {
    var u;
    try { u = new URL(valor, d.baseURI); } catch (e) { return false; }
    return (u.hostname === '{{ gtm.loader_domain|escapejs }}' && u.pathname === '/{{ gtm.loader_path|escapejs }}') ||
      (u.hostname === 'www.googletagmanager.com' && u.pathname === '/gtm.js' &&
       u.searchParams.get('id') === '{{ gtm.id|escapejs }}');
  }
  w.addEventListener('cqx:consent', function (ev) {
    if (!ev.detail.marketing) {
      if (contenedorCargado) w.location.reload();
      return;
    }
    if (cargadorPendiente) {
      var cargar = cargadorPendiente;
      cargadorPendiente = null;
      cargar();
    }
  });
{% endif %}
{% if bloquear_cookiebot or gtm.id %}
  var crear = d.createElement.bind(d);
  d.createElement = function (etiqueta) {
    var el = crear.apply(null, arguments);
    if (String(etiqueta).toLowerCase() !== 'script') return el;
    try {
      var desc = Object.getOwnPropertyDescriptor(HTMLScriptElement.prototype, 'src');
      Object.defineProperty(el, 'src', {
        configurable: true,
        get: function () { return desc.get.call(el); },
        set: function (valor) {
{% if bloquear_cookiebot %}
          if (/(^|\.)cookiebot\.(com|eu)\//i.test(String(valor))) return;
{% endif %}
{% if gtm.id %}
          if (esContenedor(valor)) {
            if (contenedorCargado) return;
            if (!w.cqxMarketingPermitido) {
              cargadorPendiente = function () { el.src = valor; };
              return;
            }
            contenedorCargado = true;
            if (w.cqxIPv6PageView) {
              Promise.race([w.cqxIPv6PageView(), new Promise(function (resolve) {
                setTimeout(resolve, 300);
              })]).then(function () {
                if (w.cqxMarketingPermitido) desc.set.call(el, valor);
              });
              return;
            }
          }
{% endif %}
          desc.set.call(el, valor);
        },
      });
    } catch (e) { /* si el navegador no deja, que cargue: peor es quedarse sin consentimiento */ }
    return el;
  };
{% endif %}

  // ------------------------------------------------------------- interfaz
  // A diferencia de las páginas de Django, aquí el script corre en el <head> y
  // todavía no hay <body> donde meter nada. Consent Mode ya está resuelto
  // arriba; el diálogo se monta cuando haya DOM.

  function montar() {
    if (d.getElementById('cqx-consent')) return;
{% if gtm.id == 'GTM-MXTDVVBG' %}
    // La portada de Finance no trae snippet. En el resto, respetar el de la página.
    if (!w.cqxGPC && w.location.pathname === '/' && !contenedorCargado && !cargadorPendiente) {
      w.dataLayer.push({'gtm.start': Date.now(), event: 'gtm.js'});
      var loader = d.createElement('script');
      loader.async = true;
      loader.src = 'https://{{ gtm.loader_domain|escapejs }}/{{ gtm.loader_path|escapejs }}?st={{ gtm.st|escapejs }}';
      d.head.appendChild(loader);
    }
{% endif %}

    var estilos = d.createElement('style');
    estilos.textContent = "{{ css|escapejs }}";
    d.head.appendChild(estilos);

    var contenedor = d.createElement('div');
    contenedor.innerHTML = "{{ markup|escapejs }}";
    while (contenedor.firstChild) d.body.appendChild(contenedor.firstChild);

    comportamiento();
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', montar);
  } else {
    montar();
  }

  // El comportamiento va incrustado, no en un <script src> aparte: así no hay
  // una segunda petición que pueda llegar tarde o fallar y dejar el diálogo
  // pintado pero muerto, con los botones sin hacer nada.
  function comportamiento() {
{{ conducta|safe }}
  }
})(window, document);
