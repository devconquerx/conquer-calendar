# -*- coding: utf-8 -*-
"""Sirve el banner de consentimiento como un JavaScript suelto.

El dominio de cada marca está partido: los embudos y las páginas de evento los
sirve Django, y el resto Webflow. El banner solo existía en las plantillas de
Django, así que en la mitad de Webflow seguía saliendo el de Cookiebot, con otro
diseño y otra decisión guardada.

Esto lo empaqueta en un fichero que Webflow carga con una línea en su código
global, ANTES del snippet de GTM y sin `async` ni `defer`:

    <script src="https://www.conquerblocks.com/f/conquerx-cookies.js"></script>

Va bajo `/f/` a propósito: ese prefijo YA está enrutado a Django en los cuatro
dominios de marca (comprobado: devuelven 405 a un GET, o sea que la ruta existe
y llega), así que no hace falta tocar Cloudflare. Y como pasa por el Worker,
sigue llegando `X-Visitor-Country`, que es de donde sale saber si a ese visitante
hay que pedirle permiso previo o basta con informarle. Servirlo desde
calendar.conquerx.com habría sido más cómodo, pero esa cabecera se pierde y el
código asume Europa cuando no sabe el país: banner bloqueante para LATAM y
Estados Unidos, donde la ley no lo exige.

Parámetros de la URL:
    ?marca=conquer-blocks   QUÉ MARCA. Ponlo siempre (ver abajo).
    ?cookiebot=1            no impide que cargue Cookiebot (para comparar)
    ?debug=1                saca el banner aunque ya se haya decidido

`marca` hay que ponerla a mano, aunque el dominio ya lo diga. El Worker de
Cloudflare va con `PRESERVE_HOST = false`, así que reescribe el Host y Django ve
`calendar.conquerx.com` en vez de `www.conquerblocks.com`: deducir la marca del
dominio dejaría el banner con los colores neutros en las cuatro. La deducción se
mantiene como red de seguridad —funciona si algún día se preserva el Host, o si
alguien pide el fichero directamente al origen—, pero el snippet de Webflow debe
llevar `?marca=`, y como es uno por sitio tampoco cuesta nada.
"""
import logging
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET

from . import consentimiento as consent
from .context_processors import get_gtm_config

logger = logging.getLogger(__name__)

# Dominio → escuela. Se busca por sufijo, así que cubre el ápice y cualquier
# subdominio (www, staging…). Sin coincidencia se usa la marca por defecto, que
# es la neutra de `consentimiento.MARCAS`.
DOMINIOS = (
    ('conquerblocks.com', 'conquer-blocks'),
    ('conquerfinance.com', 'conquer-finance'),
    ('conquerlanguages.com', 'conquer-languages'),
    ('conquerlegal.com', 'conquer-legal'),
    # La corporativa del grupo. Ojo: la búsqueda es por sufijo, así que esto
    # también captura `calendar.conquerx.com` — o sea que pedir el fichero
    # directamente al origen, sin `?marca=`, devuelve la paleta corporativa en
    # vez de la neutra. Es lo que uno esperaría, pero conviene saberlo.
    ('conquerx.com', 'conquerx'),
)

# El comportamiento vive en el mismo fichero que usan las páginas de Django. Se
# lee del disco y se incrusta en el bundle en vez de enlazarlo: una segunda
# petición podría llegar tarde o fallar, y el diálogo se quedaría pintado pero
# muerto, con los botones sin responder.
_CONDUCTA = Path(__file__).resolve().parent.parent / 'static' / 'js' / 'consentimiento.js'
_PIXEL_SIN_COOKIES = _CONDUCTA.with_name('pixel-sin-cookies.js')

# Origen absoluto de los assets del banner (hoy solo la textura de cartón).
#
# En las páginas de Django la ruta relativa vale, porque el asset y la página
# salen del mismo sitio. En el bundle no: la página puede estar en un dominio
# donde /static/ no esté enrutado. En www.conquerx.com da 404 (comprobado),
# mientras que calendar.conquerx.com sirve el fichero (200), así que se apunta
# ahí. Esto es lo que permite cargar el mismo script desde un solo dominio para
# todas las webs del grupo.
ORIGEN_ASSETS = (
    getattr(settings, 'CALENDAR_PUBLIC_ORIGIN', '') or 'https://calendar.conquerx.com'
).rstrip('/')


def _escuela_desde_dominio(host):
    host = (host or '').split(':')[0].lower()
    for dominio, escuela in DOMINIOS:
        if host == dominio or host.endswith('.' + dominio):
            return escuela
    return ''


@require_GET
def conquerx_cookies_js(request):
    escuela = (request.GET.get('marca') or '').strip() or _escuela_desde_dominio(
        request.headers.get('X-Forwarded-Host') or request.get_host()
    )
    if not escuela:
        # Sale con la paleta neutra, que funciona pero no es la de nadie. Casi
        # siempre significa que al snippet le falta `?marca=`.
        logger.warning(
            'conquerx-cookies.js sin marca (host=%s, referer=%s): se sirve la paleta neutra',
            request.get_host(), request.headers.get('Referer', '—'),
        )

    gtm = get_gtm_config(escuela)
    pixel_sin_cookies = ''
    try:
        conducta = _CONDUCTA.read_text(encoding='utf-8')
    except OSError:
        # Sin el comportamiento no hay banner que valga: mejor no servir nada
        # que pintar un diálogo con los botones muertos.
        logger.exception('No se pudo leer %s', _CONDUCTA)
        return HttpResponse('/* consentimiento no disponible */',
                            content_type='application/javascript', status=500)
    if gtm.get('tiktok_pixel'):
        try:
            pixel_sin_cookies = _PIXEL_SIN_COOKIES.read_text(encoding='utf-8')
        except OSError:
            logger.exception('No se pudo leer %s', _PIXEL_SIN_COOKIES)

    ctx = {'consentimiento': consent.contexto(request, escuela)}
    cuerpo = render_to_string('js/conquerx-cookies.js', {
        **ctx,
        'css': render_to_string(
            '_includes/_consentimiento_estilos.html',
            {**ctx, 'base_estatico': ORIGEN_ASSETS}, request,
        ),
        'markup': render_to_string('_includes/_consentimiento_markup.html', ctx, request),
        'conducta': conducta,
        'gtm': gtm,
        'pixel_sin_cookies': pixel_sin_cookies,
        'bloquear_cookiebot': request.GET.get('cookiebot') != '1',
    }, request)

    respuesta = HttpResponse(cuerpo, content_type='application/javascript; charset=utf-8')
    # La respuesta depende del país del visitante, así que no puede quedarse en
    # ninguna caché compartida: un visitante de Madrid serviría su banner
    # bloqueante a uno de Lima, y al revés.
    respuesta['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    # Lo carga un dominio distinto del que lo sirve cuando se prueba desde otra
    # marca; un <script src> no necesita CORS, pero sí lo necesita quien quiera
    # depurarlo con fetch.
    respuesta['Access-Control-Allow-Origin'] = '*'
    return respuesta
