"""Exclusión publicitaria independiente del permiso de cookies y del país."""
import logging

from django.utils.crypto import salted_hmac

logger = logging.getLogger(__name__)


def quitar_identificadores(datos):
    for campo in ('_fbp', '_fbc', '_ttp', '_ga', '_gid', 'fbclid', 'ttclid', 'gclid',
                  'gbraid', 'wbraid', 'msclkid', 'dclid', 'gclsrc', 'ipv6_address'):
        datos.pop(campo, None)


def activo(request):
    return (request.META.get('HTTP_SEC_GPC') == '1'
            or request.COOKIES.get('cqx_gpc') == '1'
            or getattr(request, 'cqx_gpc', False))


def clave_email(email):
    return salted_hmac('gpc.email', email.strip().casefold(), algorithm='sha256').hexdigest()


def exclusiones():
    from .models import ExclusionGPC
    return set(ExclusionGPC.objects.values_list('pk', flat=True))


def excluido(email, *, registrar=False):
    from .models import ExclusionGPC
    if not isinstance(email, str) or not email.strip():
        return False
    clave = clave_email(email)
    if registrar:
        ExclusionGPC.objects.get_or_create(pk=clave)
        return True
    return ExclusionGPC.objects.filter(pk=clave).exists()


def registrar(request, datos, email):
    if datos.get('cqx_gpc') is True or datos.get('cqx_gpc') == '1':
        request.cqx_gpc = True
    if activo(request):
        excluido(email, registrar=True)
        return True
    request.cqx_perfil_excluido = excluido(email)
    return request.cqx_perfil_excluido


class PreferenciaGPC:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if activo(request) or getattr(request, 'cqx_perfil_excluido', False):
            response['Cache-Control'] = 'private, no-store'
            response['X-CQX-GPC'] = '1'
            if activo(request) and request.COOKIES.get('cqx_gpc') != '1':
                response.set_cookie('cqx_gpc', '1', max_age=31536000, secure=request.is_secure(),
                                    samesite='Lax')
        if (request.method == 'GET' and response.status_code == 200
                and request.META.get('HTTP_SEC_FETCH_DEST') == 'document'
                and response.get('Cross-Origin-Opener-Policy') == 'unsafe-none'):
            logger.info('GPC documento: cabecera=%d exclusion=%d',
                        request.META.get('HTTP_SEC_GPC') == '1', activo(request))
        return response
