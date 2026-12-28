"""Edición de la landing sin exponer el resto de la configuración del funnel."""
import hashlib
import json
import logging
import re
import uuid
from copy import deepcopy
from secrets import choice

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView

from calendario.permisos.decorators import requiere_permiso
from calendario.permisos.mixins import RequierePermisoMixin

from .ab_tests import landing_ocupada, tests_funnel
from .models import FunnelForm, PruebaLanding, VisitaLanding
from .views import _landing_url, _spa_render, _video_url, _VIDEO_DEFAULTS

logger = logging.getLogger(__name__)

SECCIONES = {
    'Cabecera': {
        'subtitle': 'Antetítulo', 'title': 'Título', 'description': 'Descripción',
        'logoUrl': 'Logotipo',
    },
    'Formulario': {
        'namePlaceholder': 'Nombre', 'emailPlaceholder': 'Correo',
        'phonePlaceholder': 'Teléfono (vacío = automático)',
        'countryLabel': 'País', 'countrySearch': 'Búsqueda de país',
        'whatsappLabel': 'Casilla de WhatsApp', 'buttonText': 'Botón principal',
    },
    'Consentimiento y privacidad': {
        'consentText': 'Comunicaciones comerciales', 'consentPrivacyPre': 'Aviso de privacidad',
        'consentPrivacyLink': 'Texto del enlace a privacidad',
    },
    'Beneficios': {'bullets': 'Beneficios (uno por línea)'},
    'Instructor': {
        'instructor.name': 'Nombre', 'instructor.role': 'Cargo',
        'instructor.description': 'Biografía', 'instructor.photoUrl': 'Fotografía',
    },
    'Pie de página · Compliance': {
        'disclaimer': 'Aviso legal (un párrafo por línea)',
        'contactLine': 'Contacto al final del aviso',
        'copyright': 'Empresa y dirección · {año} se actualiza automáticamente',
        'cookiesLabel': 'Política de cookies', 'privacyLabel': 'Política de privacidad',
        'termsLabel': 'Términos y condiciones',
    },
    'Mensajes de validación': {
        'missingName': 'Falta el nombre', 'shortName': 'Nombre corto',
        'missingEmail': 'Falta el correo', 'invalidEmail': 'Correo incorrecto',
        'missingPhone': 'Falta el teléfono', 'invalidPhone': 'Teléfono incorrecto',
    },
}
IMAGENES = {'logoUrl', 'instructor.photoUrl'}
HTML = {'title', 'subtitle', 'bullets', 'instructor.description'}
MARCAS = {
    'conquer-ai': ('Conquer Blocks', 'conquerblocks'),
    'conquer-blocks': ('Conquer Blocks', 'conquerblocks'),
    'conquer-languages': ('Conquer Languages', 'conquerlanguages'),
    'conquer-finance': ('ConquerX', 'conquerfinance'),
    'conquer-legal': ('Conquer Business', 'conquerlegal'),
}


def puede_gestionar_ab(usuario):
    return (usuario.is_active and usuario.is_superuser
            and usuario.pk in getattr(settings, 'LANDING_AB_USER_IDS', ()))


def landings():
    filas = []
    for f in FunnelForm.objects.filter(activo=True).order_by('escuela', 'slug'):
        if isinstance((f.config or {}).get('landing'), dict):
            f.tests_ab = tests_funnel(f)
            f.landing_ocupada = landing_ocupada(f.slug)
            filas.append(f)
    return filas


SECCIONES_VIDEO = {'Página de vídeo': {
    'subtitle': 'Etiqueta sobre el título', 'title': 'Titular', 'buttonText': 'Texto del botón',
}}

# Textos de theme.video cuando el funnel no los sobrescribe en config.video.
TEXTOS_VIDEO = {
    'conquer-blocks': ('Vídeo de 15 minutos',
                       'Descubre una nueva profesión con la que asegurar tu futuro económico, tener siempre '
                       'trabajo, un muy buen salario y no tener un techo en tu carrera profesional'),
    'conquer-languages': ('Vídeo gratis de 15 minutos',
                          'Aprende a <strong>hablar inglés fluido</strong> y a entender a los nativos estés donde '
                          'estés, con un método dinámico que te <strong>garantiza un nivel B2</strong> en 90 días'),
    'conquer-legal': ('Presentación exclusiva de 10 minutos',
                      'Los <strong>negocios online</strong> no se destruyen por la falta de ventas...<br/>'
                      'se destruyen porque crecen más rápido que la estructura que los sostiene'),
    'conquer-finance': ('· VÍDEO DE 15 MINUTOS ·',
                        '<strong>Genera un sueldo mensual</strong> gracias al Trading '
                        '<strong>en menos de 7 semanas</strong>, sin invertir tu propio capital'),
}


def valores_video(f):
    video = f.config['video']
    marca = 'conquer-blocks' if f.escuela == 'conquer-ai' else f.escuela
    subtitulo, titulo = TEXTOS_VIDEO.get(marca, ('Vídeo', ''))
    return {'subtitle': video.get('subtitle') or subtitulo, 'title': video.get('title') or titulo,
            'buttonText': video.get('buttonText') or 'Agendar Sesión de Consultoría Gratuita'}


def obtener(slug, variante, bloquear=False):
    if variante not in ('A', 'B', 'video'):
        raise Http404
    qs = FunnelForm.objects.select_for_update() if bloquear else FunnelForm.objects.all()
    f = get_object_or_404(qs, slug=slug, activo=True)
    if not isinstance((f.config or {}).get('landing'), dict):
        raise Http404
    if variante == 'video' and not f.config.get('video'):
        if f.escuela not in _VIDEO_DEFAULTS:
            raise Http404
        f.config['video'] = deepcopy(_VIDEO_DEFAULTS[f.escuela])
    return f


def valores(f):
    landing = f.config['landing']
    marca, dominio = MARCAS.get(f.escuela, ('Conquer', ''))
    contacto = (f'Puedes contactarnos enviándonos un email a contacto@{dominio}.com'
                if dominio and landing.get('disclaimerContact') is not False else '')
    defaults = {
        'namePlaceholder': 'Nombre sin apellidos *', 'emailPlaceholder': 'Tu mejor email *',
        'buttonText': 'Ver video gratis', 'countryLabel': 'País', 'countrySearch': 'Buscar país...',
        'whatsappLabel': 'OPCIONAL: Envíame un acceso directo a la repetición por WhatsApp',
        'consentText': ('Al continuar aceptas que te enviemos tips, la repetición de la clase y recursos '
                        'exclusivos por email/whatsapp. (Tranqui, solo contenido útil, nada de spam).'
                        if f.slug == 'finance-eu' else 'Al proporcionarnos tu correo electrónico, aceptas '
                        'recibir comunicaciones comerciales por parte de nuestra empresa.'),
        'consentPrivacyPre': 'Al continuar, confirmas que has leído y aceptas nuestra',
        'consentPrivacyLink': 'política de privacidad.',
        'copyright': marca + ' {año} ® | ConquerX LLC | 16192 Coastal Highway, Lewes 19958, Delaware, USA',
        'contactLine': contacto, 'cookiesLabel': 'Política de Cookies',
        'privacyLabel': 'Política de Privacidad', 'termsLabel': 'Términos y Condiciones',
        'missingName': 'El nombre es obligatorio', 'shortName': 'El nombre debe tener al menos 2 caracteres',
        'missingEmail': 'El correo es obligatorio', 'invalidEmail': 'Correo electronico no valido',
        'missingPhone': 'Ingresa tu número de WhatsApp', 'invalidPhone': 'Teléfono no válido',
    }
    campos = {}
    for grupo in SECCIONES.values():
        for key in grupo:
            obj = (landing.get('instructor') or {}) if '.' in key else landing
            valor = obj.get(key.split('.')[-1], defaults.get(key, ''))
            campos[key] = '\n'.join(valor) if isinstance(valor, list) else (valor or '')
    return campos


def aplicar(landing, cambios):
    resultado = deepcopy(landing)
    for key, valor in cambios.items():
        if key in ('bullets', 'disclaimer'):
            valor = [s.strip() for s in valor.splitlines() if s.strip()]
        if key.startswith('instructor.'):
            resultado.setdefault('instructor', {})[key.split('.')[1]] = valor
        else:
            resultado[key] = valor
    return resultado


def cambios_visibles(datos, base):
    """Compara los textos como se muestran: HTML colapsa espacios y las listas omiten filas vacías."""
    def normalizar(key, texto):
        if key in IMAGENES:
            return texto
        lineas = texto.splitlines() if key in ('bullets', 'disclaimer') else [texto]
        return [' '.join(linea.split()) for linea in lineas if linea.strip()]

    return {k: v for k, v in datos.items() if normalizar(k, v) != normalizar(k, base[k])}


def revision(f, variante='A'):
    estado = dict(f.edicion_landing or {})
    borrador_video = estado.pop('video', None)
    datos = [f.config['video'], borrador_video] if variante == 'video' else [f.config['landing'], estado]
    return hashlib.sha256(json.dumps(datos,
                                     sort_keys=True).encode()).hexdigest()


def estadisticas(prueba):
    if not prueba:
        return []
    filas = VisitaLanding.objects.filter(prueba=prueba).values('variante').annotate(
        vistas=Count('pk'), leads=Count('pk', filter=Q(convertida=True))).order_by('variante')
    return [dict(r, tasa=round(100 * r['leads'] / r['vistas'], 2)) for r in filas]


class Editor(RequierePermisoMixin, TemplateView):
    permiso_requerido = 'contenido_eventos.ver'
    template_name = 'pages/panel/contenido/editor.html'

    def get_context_data(self, slug, variante, **kwargs):
        gestionar = puede_gestionar_ab(self.request.user)
        if variante == 'B' and not gestionar:
            raise PermissionDenied
        f = obtener(slug, variante)
        estado = f.edicion_landing or {}
        video = variante == 'video'
        activa = not video and estado.get('activa')
        publicados = valores_video(f) if video else valores(f)
        escrito = {**publicados, **estado.get(variante, {})}
        secciones = []
        for nombre, grupo in (SECCIONES_VIDEO if video else SECCIONES).items():
            campos = []
            for key, etiqueta in grupo.items():
                imagen = key in IMAGENES
                valor = escrito[key]
                campos.append(dict(
                    nombre=key, etiqueta=etiqueta, valor=valor, publicado=publicados[key],
                    valor_original=publicados[key], es_imagen=imagen,
                    url=valor if imagen else '', url_original=publicados[key] if imagen else '',
                    tipo='lista' if key in ('bullets', 'disclaimer') else 'texto',
                    ayuda='Admite &lt;strong&gt;, &lt;em&gt; y &lt;br&gt;.'
                          if key in HTML and not (video and key == 'subtitle') else '',
                    lineas=min(12, max(2, valor.count('\n') + 1)),
                ))
            secciones.append(dict(nombre=nombre, campos=campos))
        base = (getattr(settings, 'FUNNEL_PUBLIC_BASE', {}).get(f.escuela) or '').rstrip('/')
        args = [slug, variante]
        editar = self.request.user.tiene_permiso('contenido_eventos.editar')
        return {
            **super().get_context_data(**kwargs),
            'pagina': f, 'tipo': slug, 'variante': variante, 'secciones': secciones,
            'fila': {'hay_cambios_sin_publicar': not activa and bool(estado.get(variante))},
            'puede_editar': editar and not activa, 'gestionar': gestionar,
            'activa': activa, 'revision': revision(f, variante),
            'tests_ab': tests_funnel(f), 'ocupada': landing_ocupada(slug),
            'codigos': estado.get('codigos'),
            'resultados': estadisticas(estado.get('prueba')),
            'url_preview': reverse('panel_contenido:preview', args=args),
            'url_publica': base + (_video_url if video else _landing_url)(f.escuela, f.region, slug=slug)
                           + ('' if base else '?escuela=' + f.escuela),
            **{'url_' + a: reverse('panel_contenido:modificar', args=args + [a])
               for a in ('guardar', 'publicar', 'descartar', 'subir', 'finalizar')},
        }


@require_GET
@requiere_permiso('contenido_eventos.ver')
def preview(request, slug, variante):
    if variante == 'B' and not puede_gestionar_ab(request.user):
        raise PermissionDenied
    f = obtener(slug, variante)
    etapa = 'video' if variante == 'video' else 'landing'
    f.config[etapa] = aplicar(f.config[etapa], (f.edicion_landing or {}).get(variante, {}))
    response = _spa_render(request, f, etapa, preview=True)
    response['X-Frame-Options'] = 'SAMEORIGIN'
    response['Content-Security-Policy'] = (
        "frame-ancestors 'self'; form-action 'none'; connect-src 'none'; "
        "script-src 'self'; frame-src 'none'; img-src 'self' data: blob:"
    )
    return response


def validar(datos, base, slug):
    errores = []
    for key, valor in datos.items():
        if key not in base or not isinstance(valor, str) or len(valor) > 16000:
            errores.append(key)
        elif valor == base[key]:
            continue
        elif key in IMAGENES:
            if valor and not re.fullmatch(r'/media/eventos/funnel-' + re.escape(slug)
                                          + r'/[\w-]+\.(?:png|jpe?g|webp|gif|avif)', valor):
                errores.append(key)
        elif '<' in (re.sub(r'</?(?:strong|em|b|i)>|<br\s*/?>', '', valor, flags=re.I)
                     if key in HTML else valor):
            errores.append(key)
        elif not valor.strip() and key not in {
                'subtitle', 'description', 'instructor.role', 'contactLine', 'phonePlaceholder',
                'bullets', 'instructor.description'}:
            errores.append(key)
    return errores


@require_POST
@requiere_permiso('contenido_eventos.ver')
@requiere_permiso('contenido_eventos.editar')
def modificar(request, slug, variante, accion):
    video = variante == 'video'
    if video and accion not in ('guardar', 'publicar', 'descartar'):
        raise Http404
    if (variante == 'B' or accion == 'finalizar') and not puede_gestionar_ab(request.user):
        raise PermissionDenied
    if accion == 'subir':
        from .views_panel import guardar_imagen
        obtener(slug, variante)
        return guardar_imagen(request, 'funnel-' + slug)
    if accion not in ('guardar', 'publicar', 'descartar', 'finalizar'):
        raise Http404
    with transaction.atomic():
        f = obtener(slug, variante, bloquear=True)
        estado = f.edicion_landing or {}
        if request.headers.get('X-Revision') != revision(f, variante):
            return JsonResponse({'mensaje': 'Otra edición ha cambiado esta landing. Recarga antes de continuar.'},
                                status=409)
        if not video and bool(estado.get('activa')) != (accion == 'finalizar'):
            return JsonResponse({'mensaje': 'Comprueba el estado de la prueba A/B.'}, status=409)
        if accion == 'publicar' and variante == 'B' and landing_ocupada(slug):
            return JsonResponse({'mensaje': 'Ya hay un test de landing activo que utiliza Lead.utm_form_variant.'},
                                status=409)
        campos = ['edicion_landing', 'actualizado_en']
        if accion == 'descartar':
            estado.pop(variante, None)
        elif accion == 'finalizar':
            if variante == 'B':
                f.config['landing'] = aplicar(f.config['landing'], estado['B'])
                campos.append('config')
            estado.pop('B', None)
            estado['activa'] = False
        else:
            try:
                datos = json.loads(request.body)
            except ValueError:
                datos = None
            base = valores_video(f) if video else valores(f)
            if not isinstance(datos, dict) or datos.keys() != base.keys():
                return JsonResponse({'mensaje': 'Formulario incompleto. Recarga el editor.'}, status=400)
            errores = validar(datos, base, slug)
            if video and 'subtitle' not in errores and (
                    not datos['subtitle'].strip() or '<' in datos['subtitle']):
                errores.append('subtitle')
            if errores:
                return JsonResponse({'errores': errores, 'mensaje': 'Revisa los campos marcados en rojo.'},
                                    status=400)
            cambios = cambios_visibles(datos, base)
            if accion == 'guardar':
                estado[variante] = cambios
            elif video:
                f.config['video'].update(cambios)
                estado.pop('video', None)
                campos.append('config')
            elif variante == 'A':
                f.config['landing'] = aplicar(f.config['landing'], cambios)
                estado.pop('A', None)
                campos.append('config')
            elif not cambios or estado.get('A'):
                return JsonResponse({'mensaje': 'Publica o descarta el borrador A y diferencia B de A.'},
                                    status=400)
            else:
                prueba = PruebaLanding.objects.create(slug=f.slug, escuela=f.escuela)
                estado.update(B=cambios, prueba=str(prueba.prueba), codigos=prueba.codigos, activa=True)
        if not video and ('config' in campos or accion == 'publicar'):
            estado.update(fecha=timezone.now().isoformat(), autor=request.user.pk)
        f.edicion_landing = estado
        f.save(update_fields=campos)
        return JsonResponse({'ok': True, 'revision': revision(f, variante), 'sin_publicar': bool(estado.get(variante))})


def asignar(funnel, cfg):
    """El navegador solo devuelve el identificador de carga; el código se resuelve al crear el lead."""
    estado = funnel.edicion_landing or {}
    if not estado.get('activa') or landing_ocupada(funnel.slug):
        return
    variante = choice(('A', 'B'))
    try:
        with transaction.atomic():
            visita = VisitaLanding.objects.create(prueba=estado['prueba'], variante=variante)
    except DatabaseError:
        logger.exception('No se pudo medir la carga A/B de %s', funnel.slug)
        return
    if variante == 'B':
        cfg['landing'] = aplicar(cfg['landing'], estado['B'])
    cfg['visitaLanding'] = str(visita.pk)


def preparar_conversion(visita, slug, campos):
    """Resuelve antes del post_save que encola el envío a CRM, incluso si ya cerraron el test."""
    if not isinstance(visita, str) or not slug or landing_ocupada(slug):
        return
    try:
        identificador = uuid.UUID(visita)
    except ValueError:
        return
    try:
        with transaction.atomic():
            carga = VisitaLanding.objects.filter(pk=identificador).first()
            if not carga:
                return
            prueba = PruebaLanding.objects.filter(
                prueba=carga.prueba, slug=slug, escuela=campos.get('school'),
            ).first()
            if prueba:
                campos['utm_form_variant'] = prueba.codigos[carga.variante]
                return carga
    except DatabaseError:
        logger.exception('No se pudo identificar la visita A/B')


def registrar_conversion(carga):
    try:
        with transaction.atomic():
            VisitaLanding.objects.filter(pk=carga.pk, convertida=False).update(convertida=True)
    except DatabaseError:
        logger.exception('No se pudo medir la conversión A/B')
