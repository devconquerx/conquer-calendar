"""Endpoint de la sonda del píxel (ver `SondaPixelDiaria`)."""
import json
import re

from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import SondaPixelDiaria

_BOT = re.compile(r'bot|crawl|spider|slurp|facebookexternalhit|headless|lighthouse|monitor|preview', re.I)

_ETAPAS = {'landing', 'video', 'stepform', 'confirmation'}
_CONSENTIMIENTOS = {'implicito', 'aceptado', 'rechazado', 'sin_decidir'}
_PERMANENCIAS = {'<3s', '3-10s', '10-30s', '>30s'}


def clasificar_navegador(ua):
    """Navegador agrupado por lo que importa para el píxel: los internos de las
    apps (donde Meta suele perder señal) separados de los normales."""
    if not ua:
        return 'otro'
    if 'Instagram' in ua:
        return 'instagram'
    if re.search(r'FBAN|FBAV|FB_IAB|FBIOS', ua):
        return 'facebook'
    if re.search(r'TikTok|musical_ly|BytedanceWebview|ByteLocale', ua):
        return 'tiktok'
    movil = re.search(r'Mobile|Android|iPhone|iPad', ua)
    if re.search(r'iPhone|iPad|iPod', ua):
        if re.search(r'CriOS|FxiOS|EdgiOS', ua):
            return 'ios-otro'
        return 'ios-safari'
    if 'Android' in ua:
        if re.search(r'; wv\)|Version/\d', ua):
            return 'android-webview'
        if 'SamsungBrowser' in ua:
            return 'android-samsung'
        if 'Chrome' in ua:
            return 'android-chrome'
        return 'android-otro'
    if not movil:
        return 'escritorio'
    return 'otro'


def _elegir(valor, permitidos, defecto):
    valor = str(valor or '')[:20]
    return valor if valor in permitidos else defecto


@csrf_exempt
@require_POST
def sonda_pixel(request):
    """POST /f/api/sonda-pixel/ — una página vista del funnel, al salir de ella.

    Llega por `navigator.sendBeacon` (text/plain, sin preflight). Siempre
    devuelve 204: es medición, nunca debe molestar a la página.
    """
    ua = request.META.get('HTTP_USER_AGENT', '')
    if _BOT.search(ua) or len(request.body) > 2000:
        return HttpResponse(status=204)
    try:
        d = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError):
        return HttpResponse(status=204)
    if not isinstance(d, dict):
        return HttpResponse(status=204)

    clave = dict(
        fecha=timezone.localdate(),
        escuela=str(d.get('escuela') or '')[:40] or 'desconocida',
        etapa=_elegir(d.get('etapa'), _ETAPAS, 'otra'),
        navegador=clasificar_navegador(ua),
        consentimiento=_elegir(d.get('consentimiento'), _CONSENTIMIENTOS, 'sin_decidir'),
        permanencia=_elegir(d.get('permanencia'), _PERMANENCIAS, '<3s'),
        gtm=bool(d.get('gtm')),
        pixel=bool(d.get('pixel')),
        pageview=bool(d.get('pageview')),
        fbp=bool(d.get('fbp')),
    )
    if not SondaPixelDiaria.objects.filter(**clave).update(visitas=F('visitas') + 1):
        try:
            with transaction.atomic():
                SondaPixelDiaria.objects.create(visitas=1, **clave)
        except IntegrityError:
            # Otra petición creó la fila a la vez: sumamos sobre la suya.
            SondaPixelDiaria.objects.filter(**clave).update(visitas=F('visitas') + 1)
    return HttpResponse(status=204)
