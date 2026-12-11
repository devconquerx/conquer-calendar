"""Metadatos de conversión para cruzar navegador, sGTM y aceptación API."""
import json
import logging
import re

from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .consentimiento import estado_banner

logger = logging.getLogger(__name__)
_ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}|[0-9]{13}_[a-z0-9]{1,6}', re.I)
_ESCUELAS = {
    'cb': 'cb', 'conquerblocks': 'cb', 'conquerai': 'cb',
    'cl': 'cl', 'conquerlanguages': 'cl',
    'cf': 'cf', 'conquerfinance': 'cf',
    'cg': 'cg', 'conquerlegal': 'cg',
}
_EVENTOS = ('Lead', 'Schedule', 'SubmitForm', 'LeadLanzamiento', 'Pageview')
_RUTAS_WEB = ('meta_http', 'tiktok_http', 'google_gtag', 'gtm_data_layer', 'meta_sdk', 'tiktok_sdk')
_DECISIONES = ('aceptado', 'rechazado', 'sin_decidir', 'historico', 'desconocido')
_MODOS = ('explicito', 'implicito', 'desconocido')
_CAMPOS = (
    'email', 'email_hash', 'telefono', 'nombre', 'fbp', 'fbc', 'fbclid', 'ttclid',
    'gclid', 'gbraid', 'wbraid', 'gclsrc', 'url', 'referente', 'utm', 'contenido',
)


def _registrar(event_id, escuela, evento, ruta, decision, modo, permiso, campos=()):
    if not isinstance(event_id, str) or not _ID.fullmatch(event_id):
        return
    codigo = _ESCUELAS.get(str(escuela).lower().replace('-', ''))
    if not codigo or evento not in _EVENTOS:
        return
    logger.info(
        'conversion_audit %s',
        json.dumps(dict(
            event_id=event_id, escuela=codigo, evento=evento, ruta=ruta,
            decision=decision, modo=modo, permiso=permiso, campos=campos,
        ), separators=(',', ':')),
    )


def registrar_conversion(request, event_id, escuela, evento, permiso, *, ruta='registro'):
    decision, modo = estado_banner(request)
    _registrar(event_id, escuela, evento, ruta, decision, modo, permiso)


@csrf_exempt
@require_POST
def registrar_pixel_web(request):
    """Señal del navegador: campos preparados, nunca prueba de recepción externa."""
    try:
        largo = int(request.headers.get('Content-Length') or 0)
    except ValueError:
        largo = 0
    origen = request.headers.get('Origin')
    mismo_origen = request.headers.get('Sec-Fetch-Site') == 'same-origin'
    if origen not in (None, 'null', request.build_absolute_uri('/')[:-1]):
        mismo_origen = False
    if not mismo_origen or request.content_type != 'text/plain' or not 0 < largo <= 1024:
        return HttpResponse(status=204)
    try:
        datos = json.loads(request.body)
    except (ValueError, RecursionError):
        return HttpResponse(status=204)
    if not isinstance(datos, dict) or datos.get('ruta') not in _RUTAS_WEB:
        return HttpResponse(status=204)
    presentes = datos.get('campos')
    if not isinstance(presentes, list):
        return HttpResponse(status=204)
    decision = datos.get('decision')
    modo = datos.get('modo')
    permiso = datos.get('permiso')
    _registrar(
        datos.get('event_id'), datos.get('escuela'), datos.get('evento'), datos['ruta'],
        decision if decision in _DECISIONES else 'desconocido',
        modo if modo in _MODOS else 'desconocido',
        permiso if isinstance(permiso, bool) else None,
        [campo for campo in _CAMPOS if campo in presentes],
    )
    return HttpResponse(status=204)
