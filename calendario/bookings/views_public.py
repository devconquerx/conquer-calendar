import calendar as cal_module
from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.signing import BadSignature, TimestampSigner
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.formats import date_format
from django.views import View

from django.utils import timezone as dj_timezone
from django.urls import reverse
from django.utils.http import urlencode

from calendario.event_types.models import EventType, EnlaceUnico
from calendario.funnels import consentimiento
from calendario.funnels.auditoria_conversion import registrar_conversion
from calendario.leads.services.utils import SCHOOL_PIXEL_META, hash_value, get_conversion_value
from .conversions.services.utils import build_schedule_ctx
from calendario.users.models import User
from . import bloqueos, embed
from .correos import enviar_confirmacion_host, enviar_confirmacion_invitado
from .exceptions import (
    InvitadoBloqueadoError, LimiteReservasError, ReservaDuplicadaError, SlotNoDisponibleError,
)
from .forms import BookingForm
from .models import Reserva
from .services import (
    aviso_limite_reservas, calcular_slots, calcular_slots_cacheado, cancelar_reserva, crear_reserva,
    reemplazar_reserva,
)

# Listas fijas en español para formatear fechas: strftime('%A'/'%B') depende del
# locale del SO (inglés en producción).
_DIAS_ES = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']
_MESES_ES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
             'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
_FIRMA_PIXEL_RESERVA = TimestampSigner(salt='reserva-pixel-sin-cookies')
_MARCA_PIXEL_RESERVA = 'pixel_web_sin_cookies'


def _redirect_confirmacion(event_type, reserva):
    if event_type.confirmacion_tipo == 'url' and event_type.confirmacion_url:
        return redirect(event_type.confirmacion_url)
    return redirect('public_token:confirmacion', token=reserva.confirmacion_token)


def _enviar_correos_confirmacion(reserva_pk):
    """Envía correos de confirmación con la reserva ya refrescada de BD (google_event_id poblado)."""
    try:
        r = Reserva.objects.get(pk=reserva_pk)
    except Reserva.DoesNotExist:
        return
    enviar_confirmacion_host(r)
    enviar_confirmacion_invitado(r)


def _avisar_si_es_nueva(reserva):
    """Programa los correos de confirmación salvo que la reserva ya existiera.

    `crear_reserva` es idempotente ante un reenvío del mismo hueco: devuelve la
    reserva que ya estaba en vez de crear otra. Los correos de esa reserva
    salieron cuando se hizo de verdad, y repetirlos solo hace dudar de si se ha
    reservado una vez o dos.
    """
    if getattr(reserva, 'reutilizada', False):
        return
    transaction.on_commit(lambda: _enviar_correos_confirmacion(reserva.pk))


def _render_booking(request, ctx, invitado, event_type, status=200):
    """Pinta la página de reserva, ya sea la pública de siempre o la embebida.

    Con `invitado` a None es exactamente el render de antes. Con un alumno
    detrás, adapta el contexto para que la reserva salga a su nombre.

    Que la página se pueda pintar dentro del iframe depende del evento y no de
    si hay alumno: en transición el iframe carga también sin token, que es justo
    lo que permite desplegarlo en la academia sin cerrar antes el enlace.
    """
    embed.aplicar_embed(ctx, invitado, embed.token_de_request(request))
    if (request.resolver_match.namespace == 'public_team'
            and event_type.crm_destino == 'schedule' and event_type.confirmacion_tipo == 'default'):
        ctx['consentimiento_directo'] = consentimiento.contexto(request)
    if invitado is not None:
        tz_visitante = _tz_visitante(request, ZoneInfo(event_type.host.timezone))
        ctx['aviso_limite'] = _ctx_aviso_limite(event_type, invitado, tz_visitante)
    resp = render(request, 'pages/public/booking/page.html', ctx, status=status)
    return embed.permitir_embebido(resp) if event_type.embebible else resp


def _ctx_aviso_limite(event_type, invitado, tz_visitante):
    """El aviso de «ya tienes tu llamada» con las fechas ya en texto, o None.

    Solo con alumno detrás: es el único caso en que se sabe quién reserva antes
    de que rellene el formulario.
    """
    aviso = aviso_limite_reservas(event_type, invitado['email'], invitado['telefono'],
                                  timezone_invitado=str(tz_visitante))
    if aviso is None:
        return None
    return {
        'cita': date_format(aviso['cita'], r'j \d\e F'),
        'cita_futura': aviso['cita_futura'],
        'cancelada': aviso['cancelada'],
        'desde': date_format(aviso['desde'], r'j \d\e F') if aviso['desde'] else '',
        # Con la casilla de uno por invitado, elegir otra hora saca el modal que
        # ofrece cambiar la que ya tiene; sin ella no hay nada que ofrecer.
        'puede_cambiarla': aviso['cita_futura'] and event_type.unico_por_invitado,
    }


def _identidad(form, invitado):
    """Nombre y email con los que se crea la reserva.

    Cuando la reserva viene de la academia mandan los del token: son lo que el
    LMS firmó. Los del formulario se ignoran a propósito —van en readonly, pero
    eso solo lo respeta un navegador— para que a nadie le sirva de nada
    compartir el enlace: la reserva queda siempre a nombre del alumno.
    """
    if invitado is None:
        return form.cleaned_data['nombre_invitado'], form.cleaned_data['email_invitado']
    return invitado['nombre'], invitado['email']


def _uid_alumno(invitado):
    """El identificador del alumno en la academia, si la reserva viene de allí.

    Va firmado dentro del token del LMS, así que no se puede falsear desde el
    formulario. Es lo que le permite luego a la academia emparejar la sesión con
    su alumno sin depender del email.
    """
    return str((invitado or {}).get('uid') or '')


def _tz_visitante(request, tz_fallback):
    """Lee tz de query/form y devuelve ZoneInfo válido o el fallback (TZ del host)."""
    raw = (request.GET.get('tz') or request.POST.get('tz') or '').strip()
    if not raw:
        return tz_fallback
    try:
        return ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError):
        return tz_fallback


def _slots_dia_visitante(event_type, fecha, tz_visitante):
    """Slots cuyo inicio_utc cae dentro de [fecha 00:00 tz_visitante, +24h).
    Pide ±1 día al servicio para cubrir el solape entre TZ visitante y TZ host."""
    inicio_dia_utc = datetime.combine(fecha, datetime.min.time(), tzinfo=tz_visitante)
    fin_dia_utc = inicio_dia_utc + timedelta(days=1)
    crudos = calcular_slots(event_type, fecha - timedelta(days=1), fecha + timedelta(days=1))
    return [s for s in crudos if inicio_dia_utc <= s < fin_dia_utc]


def _slots_template(slots_utc, tz_visitante):
    """Pre-formatea (utc_iso, 'HH:MM') para que el filtro |date del template
    no re-convierta a la TIME_ZONE de Django y rompa la TZ del visitante."""
    return [
        (s.isoformat(), s.astimezone(tz_visitante).strftime('%H:%M'))
        for s in slots_utc
    ]


def _siguiente_mes(mes):
    """Primer día del mes siguiente a `mes` (que ya es un día-1)."""
    return (mes.replace(day=28) + timedelta(days=4)).replace(day=1)


def _mes_tiene_slots(event_type, tz_visitante, min_fecha, max_fecha, mes_base):
    """True si el mes `mes_base` tiene al menos un slot dentro de la ventana reservable."""
    ultimo_dia = _siguiente_mes(mes_base) - timedelta(days=1)
    desde = max(mes_base, min_fecha)
    hasta = min(ultimo_dia, max_fecha)
    if desde > hasta:
        return False
    for s in calcular_slots_cacheado(event_type, desde - timedelta(days=1), hasta + timedelta(days=1)):
        d = s.astimezone(tz_visitante).date()
        if desde <= d <= hasta:
            return True
    return False


def _primer_mes_con_slots(event_type, tz_visitante, min_fecha, max_fecha, mes_base):
    """Avanza desde `mes_base` al primer mes con disponibilidad, acotado por `max_fecha`.
    Si ningún mes de la ventana tiene slots, devuelve `mes_base` sin cambios (se queda
    en el mes actual mostrándolo vacío, como antes)."""
    mes_max = max_fecha.replace(day=1)
    mes = mes_base
    while mes <= mes_max:
        if _mes_tiene_slots(event_type, tz_visitante, min_fecha, max_fecha, mes):
            return mes
        mes = _siguiente_mes(mes)
    return mes_base


def _semanas_calendario(mes_base):
    """Completa el mes y, solo en diciembre, añade otra semana de enero."""
    semanas = cal_module.Calendar(firstweekday=0).monthdatescalendar(
        mes_base.year, mes_base.month)
    if mes_base.month == 12:
        ultimo = semanas[-1][-1]
        semanas.append([ultimo + timedelta(days=i) for i in range(1, 8)])
    return semanas


def _build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha_sel,
                        auto_avanzar=False, hoy_local=None):
    """Construye el contexto de calendario (grid + días con slots) para el template.
    Todas las fechas se agrupan en la TZ del visitante.

    `min_fecha` es el primer día reservable y `hoy_local` el día de hoy: coinciden
    en el rango rodante, pero con un rango de fechas que empieza en el futuro no,
    y ahí uno acota el calendario mientras el otro solo pinta el "hoy".

    Si `auto_avanzar` es True (solo en la primera carga, sin mes/fecha explícitos), y el
    mes base no tiene disponibilidad, se salta al primer mes que sí la tenga."""
    if hoy_local is None:
        hoy_local = min_fecha
    mes_min = min_fecha.replace(day=1)
    mes_max = max_fecha.replace(day=1)
    mes_base = max(mes_min, min(mes_max, mes_base))

    if auto_avanzar:
        mes_base = _primer_mes_con_slots(event_type, tz_visitante, min_fecha, max_fecha, mes_base)

    # Grid (semanas con lunes primero). La última fila se completa con los
    # primeros días del mes siguiente, que también son reservables: así los
    # últimos días del mes no obligan al visitante a pasar de mes.
    semanas = _semanas_calendario(mes_base)
    fin_grid = semanas[-1][-1]
    fin_mes = _siguiente_mes(mes_base) - timedelta(days=1)

    # Días con slots en la cuadrícula visible. Pedimos ±1 día al servicio para no
    # perder slots que cruzan la frontera de día entre TZ del host y del visitante.
    #
    # Por la caché igual que `_calcular_slots_mes_json`, que calcula EXACTAMENTE
    # este mismo rango (mismo `fin_grid`, mismos `desde`/`hasta`) para el
    # slots.json que el front pide justo después de pintar la página: sin ella el
    # mismo cálculo —y su abanico de hilos contra la BD— se hacía dos veces por
    # visita. La invalidación ya está puesta (`invalidar_slots`), así que la vista
    # no ve datos más viejos que la que sí la usaba.
    desde = max(mes_base, min_fecha)
    hasta = min(fin_grid, max_fecha)
    dias_con_slots = set()
    if desde <= hasta:
        for s in calcular_slots_cacheado(event_type, desde - timedelta(days=1), hasta + timedelta(days=1)):
            d = s.astimezone(tz_visitante).date()
            if desde <= d <= hasta:
                dias_con_slots.add(d)

    cal_semanas = []
    for semana in semanas:
        fila = []
        for d in semana:
            fila.append({
                'fecha': d,
                'en_mes': d.month == mes_base.month,
                # La cola sí se pinta (apagada si no tiene horas); el relleno
                # del principio se sigue ocultando, el mes arranca en el día 1.
                'es_cola': d > fin_mes,
                'es_hoy': d == hoy_local,
                'es_seleccionada': d == fecha_sel,
                'clickable': (
                    d >= mes_base
                    and min_fecha <= d <= max_fecha
                    and d in dias_con_slots
                ),
            })
        cal_semanas.append(fila)

    mes_anterior = (mes_base - timedelta(days=1)).replace(day=1)
    mes_siguiente = (mes_base.replace(day=28) + timedelta(days=4)).replace(day=1)

    return {
        'mes_base': mes_base,
        'cal_semanas': cal_semanas,
        'mes_anterior': mes_anterior if mes_anterior >= mes_min else None,
        'mes_siguiente': mes_siguiente if mes_siguiente <= mes_max else None,
    }


def _calcular_slots_mes_json(event_type, tz_visitante, min_fecha, max_fecha, mes_str):
    try:
        mes_base = date.fromisoformat(mes_str + '-01') if mes_str else None
    except ValueError:
        mes_base = None
    if not mes_base:
        mes_base = min_fecha.replace(day=1)

    mes_min = min_fecha.replace(day=1)
    mes_max = max_fecha.replace(day=1)
    mes_base = max(mes_min, min(mes_max, mes_base))

    # Hasta el final de la cuadrícula, no del mes: la última fila incluye los
    # primeros días del mes siguiente y también deben traer sus slots.
    fin_grid = _semanas_calendario(mes_base)[-1][-1]
    desde = max(mes_base, min_fecha)
    hasta = min(fin_grid, max_fecha)

    mes_anterior = (mes_base - timedelta(days=1)).replace(day=1)
    mes_siguiente = (mes_base.replace(day=28) + timedelta(days=4)).replace(day=1)

    dias = {}
    utcs = {}
    if desde <= hasta:
        slots_mes = calcular_slots_cacheado(
            event_type,
            desde - timedelta(days=1),
            hasta + timedelta(days=1),
        )
        for s in slots_mes:
            d = s.astimezone(tz_visitante).date()
            if desde <= d <= hasta:
                key = d.isoformat()
                dias.setdefault(key, []).append(s.astimezone(tz_visitante).strftime('%H:%M'))
                utcs.setdefault(key, []).append(s.isoformat())

    return {
        'dias': dias,
        'slots_utc': utcs,
        'mes': mes_base.isoformat(),
        'mes_anterior': mes_anterior.isoformat() if mes_anterior >= mes_min else None,
        'mes_siguiente': mes_siguiente.isoformat() if mes_siguiente <= mes_max else None,
        'max_fecha': max_fecha.isoformat(),
    }


class SlotsMesJSONView(View):

    def get(self, request, user_slug, event_type_slug):
        host = get_object_or_404(User, slug=user_slug, is_active=True)
        event_type = get_object_or_404(EventType, host=host, slug=event_type_slug, activo=True)
        try:
            embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado:
            return JsonResponse({'error': 'acceso restringido'}, status=403)
        tz_host = ZoneInfo(host.timezone)
        tz_visitante = _tz_visitante(request, tz_host)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        data = _calcular_slots_mes_json(
            event_type, tz_visitante, min_fecha, max_fecha,
            request.GET.get('mes', ''),
        )
        return JsonResponse(data)


class SlotsMesJSONTeamView(View):

    def get(self, request, slug_equipo):
        event_type = get_object_or_404(EventType, slug_equipo=slug_equipo, activo=True)
        try:
            embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado:
            return JsonResponse({'error': 'acceso restringido'}, status=403)
        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        data = _calcular_slots_mes_json(
            event_type, tz_visitante, min_fecha, max_fecha,
            request.GET.get('mes', ''),
        )
        return JsonResponse(data)


class BookingPageView(View):

    def get(self, request, user_slug, event_type_slug):
        host = get_object_or_404(User, slug=user_slug, is_active=True)
        event_type = get_object_or_404(EventType, host=host, slug=event_type_slug, activo=True)
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)

        tz_host = ZoneInfo(host.timezone)
        tz_visitante = _tz_visitante(request, tz_host)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)

        fecha_str = request.GET.get('fecha', '')
        try:
            fecha = date.fromisoformat(fecha_str) if fecha_str else None
        except ValueError:
            fecha = None
        if fecha and (fecha < min_fecha or fecha > max_fecha):
            fecha = None

        mes_str = request.GET.get('mes', '')
        try:
            mes_base = date.fromisoformat(mes_str).replace(day=1) if mes_str else None
        except ValueError:
            mes_base = None
        if not mes_base:
            mes_base = fecha.replace(day=1) if fecha else min_fecha.replace(day=1)

        slots_local = []
        if fecha:
            slots_local = _slots_template(
                _slots_dia_visitante(event_type, fecha, tz_visitante),
                tz_visitante,
            )

        ctx = {
            'host': host,
            'event_type': event_type,
            'fecha': fecha,
            'fecha_iso': fecha.isoformat() if fecha else '',
            'min_fecha_iso': min_fecha.isoformat(),
            'max_fecha_iso': max_fecha.isoformat(),
            'slots_local': slots_local,
            'tz_host': host.timezone,
            'tz_visitante': str(tz_visitante),
            'hoy': hoy_local,
            'form_action_url': reverse('public_booking:booking_submit', kwargs={'user_slug': host.slug, 'event_type_slug': event_type.slug}),
            'slots_url': reverse('public_booking:slots_mes_json', kwargs={'user_slug': host.slug, 'event_type_slug': event_type.slug}),
        }
        auto_avanzar = not request.GET.get('mes') and not fecha
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha,
                                       auto_avanzar=auto_avanzar, hoy_local=hoy_local))
        return _render_booking(request, ctx, invitado, event_type)


class BookingFormView(View):

    def post(self, request, user_slug, event_type_slug):
        host = get_object_or_404(User, slug=user_slug, is_active=True)
        event_type = get_object_or_404(EventType, host=host, slug=event_type_slug, activo=True)
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)
        form = BookingForm(request.POST)
        if not form.is_valid():
            return self._render_with_errors(request, host, event_type, form)
        tz_host = ZoneInfo(host.timezone)
        tz_visitante = _tz_visitante(request, tz_host)
        nombre_final, email_final = _identidad(form, invitado)
        try:
            reserva = crear_reserva(
                event_type=event_type,
                inicio_utc=form.cleaned_data['inicio_utc'],
                nombre_invitado=nombre_final,
                email_invitado=email_final,
                telefono_invitado=form.cleaned_data.get('telefono_invitado', ''),
                notas=form.cleaned_data.get('notas', ''),
                timezone_invitado=str(tz_visitante),
                tracking={'url': form.cleaned_data.get('url', '')},
                alumno_lms_uid=_uid_alumno(invitado),
            )
        except InvitadoBloqueadoError as e:
            return bloqueos.redirigir(request, e)
        except LimiteReservasError as e:
            return redirect(url_limite_reservas(request, e))
        except ReservaDuplicadaError as e:
            return self._render_with_errors(request, host, event_type, form, duplicado=e.reserva_existente)
        except SlotNoDisponibleError as e:
            form.add_error(None, str(e))
            return self._render_with_errors(request, host, event_type, form)
        _avisar_si_es_nueva(reserva)
        return _redirect_confirmacion(event_type, reserva)

    def _render_with_errors(self, request, host, event_type, form, duplicado=None):
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)
        inicio = form.cleaned_data.get('inicio_utc') if form.is_bound and form.cleaned_data else None
        tz_host = ZoneInfo(host.timezone)
        tz_visitante = _tz_visitante(request, tz_host)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        fecha = inicio.astimezone(tz_visitante).date() if inicio else min_fecha
        mes_base = fecha.replace(day=1)
        slots = _slots_dia_visitante(event_type, fecha, tz_visitante)

        ctx = {
            'host': host,
            'event_type': event_type,
            'fecha': fecha,
            'fecha_iso': fecha.isoformat(),
            'min_fecha_iso': min_fecha.isoformat(),
            'max_fecha_iso': max_fecha.isoformat(),
            'slots_local': _slots_template(slots, tz_visitante),
            'tz_host': host.timezone,
            'tz_visitante': str(tz_visitante),
            'hoy': hoy_local,
            'form_errors': form.errors,
            'nombre_invitado': request.POST.get('nombre_invitado', ''),
            'email_invitado': request.POST.get('email_invitado', ''),
            'telefono_invitado': request.POST.get('telefono_invitado', ''),
            'notas': request.POST.get('notas', ''),
            'inicio_utc_str': request.POST.get('inicio_utc', ''),
            'slot_label': inicio.astimezone(tz_visitante).strftime('%H:%M') + ' h' if inicio else '',
            'form_action_url': reverse('public_booking:booking_submit', kwargs={'user_slug': host.slug, 'event_type_slug': event_type.slug}),
            'slots_url': reverse('public_booking:slots_mes_json', kwargs={'user_slug': host.slug, 'event_type_slug': event_type.slug}),
        }
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha,
                                       hoy_local=hoy_local))
        if duplicado is not None:
            ctx.update(_duplicado_ctx(duplicado, inicio, tz_visitante))
        return _render_booking(request, ctx, invitado, event_type, status=400 if not duplicado else 200)


def _duplicado_ctx(duplicado, inicio_nuevo_utc, tz_ref):
    # Ambas horas en la zona del visitante (tz_ref), igual que la grilla de slots,
    # para que coincidan con lo que la persona eligió (estilo Calendly).
    dup_local = duplicado.inicio_utc.astimezone(tz_ref)
    nuevo_local = inicio_nuevo_utc.astimezone(tz_ref) if inicio_nuevo_utc else None
    return {
        'mostrar_modal_duplicado': True,
        'duplicado': duplicado,
        'duplicado_inicio_dia': date_format(dup_local, r"l, j \d\e F"),
        'duplicado_inicio_hora': dup_local.strftime('%H:%M'),
        'duplicado_token': str(duplicado.confirmacion_token),
        'nuevo_inicio_dia': date_format(nuevo_local, r"l, j \d\e F") if nuevo_local else '',
        'nuevo_inicio_hora': nuevo_local.strftime('%H:%M') if nuevo_local else '',
        'tz_ciudad': str(tz_ref).split('/')[-1].replace('_', ' '),
    }


class TeamBookingPageView(View):

    def get(self, request, slug_equipo):
        event_type = get_object_or_404(EventType, slug_equipo=slug_equipo, activo=True)
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)
        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)

        fecha_str = request.GET.get('fecha', '')
        try:
            fecha = date.fromisoformat(fecha_str) if fecha_str else None
        except ValueError:
            fecha = None
        if fecha and (fecha < min_fecha or fecha > max_fecha):
            fecha = None

        mes_str = request.GET.get('mes', '')
        try:
            mes_base = date.fromisoformat(mes_str).replace(day=1) if mes_str else None
        except ValueError:
            mes_base = None
        if not mes_base:
            mes_base = fecha.replace(day=1) if fecha else min_fecha.replace(day=1)

        slots_local = []
        if fecha:
            slots_local = _slots_template(
                _slots_dia_visitante(event_type, fecha, tz_visitante),
                tz_visitante,
            )

        ctx = {
            'event_type': event_type,
            'fecha': fecha,
            'fecha_iso': fecha.isoformat() if fecha else '',
            'min_fecha_iso': min_fecha.isoformat(),
            'max_fecha_iso': max_fecha.isoformat(),
            'slots_local': slots_local,
            'tz_ref': event_type.host.timezone,
            'tz_visitante': str(tz_visitante),
            'hoy': hoy_local,
            'is_team': True,
            'form_action_url': reverse('public_team:booking_submit', kwargs={'slug_equipo': event_type.slug_equipo}),
            'slots_url': reverse('public_team:slots_mes_json', kwargs={'slug_equipo': event_type.slug_equipo}),
            # Prefill desde query params — mismos nombres que usa el funnel
            # (name/email/phone/setter), para los links de reagendamiento que
            # genera el CRM directo a esta página (no pasan por /agenda/).
            'nombre_invitado': (request.GET.get('name') or '').strip(),
            'email_invitado': (request.GET.get('email') or '').strip(),
            'telefono_invitado': (request.GET.get('phone') or '').strip(),
            # El CRM nombra este parámetro `setter_pre_email` en los links que
            # genera (p.ej. lead_register_without_preschedule); el funnel lo
            # llama `setter`. Aceptamos los dos: acaba igual en Reserva.setter
            # y de ahí sale como `setter_pre_email` en el ingest del CRM.
            'setter': (request.GET.get('setter') or request.GET.get('setter_pre_email') or '').strip(),
        }
        auto_avanzar = not request.GET.get('mes') and not fecha
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha,
                                       auto_avanzar=auto_avanzar, hoy_local=hoy_local))
        return _render_booking(request, ctx, invitado, event_type)


class TeamBookingFormView(View):

    def post(self, request, slug_equipo):
        event_type = get_object_or_404(EventType, slug_equipo=slug_equipo, activo=True)
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)
        form = BookingForm(request.POST)
        if not form.is_valid():
            return self._render_with_errors(request, event_type, form)
        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        nombre_final, email_final = _identidad(form, invitado)
        excluir = consentimiento.gpc.registrar(request, request.POST, email_final)
        permite_cookies = not excluir and consentimiento.permite_marketing(request)
        from calendario.leads.visitor_ip import event_ip
        meta_directo = None
        if permite_cookies and event_type.crm_destino == 'schedule' and event_type.confirmacion_tipo == 'default':
            meta_directo = 'pendiente'
        try:
            reserva = crear_reserva(
                event_type=event_type,
                inicio_utc=form.cleaned_data['inicio_utc'],
                nombre_invitado=nombre_final,
                email_invitado=email_final,
                telefono_invitado=form.cleaned_data.get('telefono_invitado', ''),
                notas=form.cleaned_data.get('notas', ''),
                timezone_invitado=str(tz_visitante),
                tracking={
                    'url': form.cleaned_data.get('url', ''),
                    'marketing_permitido': permite_cookies,
                    'visitor_ip': None if excluir else event_ip(request, request.POST) or None,
                    'setter': form.cleaned_data.get('setter', ''),
                    # El enlace directo no pasa por el funnel. Schedule necesita
                    # su propio ID incluso cuando el invitado ya tiene un Lead.
                    'event_id': str(uuid4()),
                },
                meta_directo=meta_directo,
                alumno_lms_uid=_uid_alumno(invitado),
            )
        except InvitadoBloqueadoError as e:
            return bloqueos.redirigir(request, e)
        except LimiteReservasError as e:
            return redirect(url_limite_reservas(request, e))
        except ReservaDuplicadaError as e:
            return self._render_with_errors(request, event_type, form, duplicado=e.reserva_existente)
        except SlotNoDisponibleError as e:
            form.add_error(None, str(e))
            return self._render_with_errors(request, event_type, form)
        _avisar_si_es_nueva(reserva)
        response = _redirect_confirmacion(event_type, reserva)
        if not reserva.es_reagendamiento and not reserva.reutilizada and event_type.crm_destino == 'schedule':
            escuela = build_schedule_ctx(reserva, para_meta=True).school_code
            registrar_conversion(request, reserva.event_id, escuela, 'Schedule', permite_cookies)
        if reserva.meta_directo == 'pendiente' and not reserva.reutilizada:
            response.set_signed_cookie(
                f'cqx_reserva_{reserva.pk}', reserva.event_id, httponly=True,
                secure=request.is_secure(), samesite='Lax', path=response.url,
            )
        elif (not excluir and not permite_cookies and not reserva.reutilizada
              and event_type.crm_destino == 'schedule' and event_type.confirmacion_tipo == 'default'):
            response['Location'] = response.url + '?' + urlencode({
                'pixel': _FIRMA_PIXEL_RESERVA.sign(str(reserva.pk)),
            })
        return response

    def _render_with_errors(self, request, event_type, form, duplicado=None):
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)
        inicio = form.cleaned_data.get('inicio_utc') if form.is_bound and form.cleaned_data else None
        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        fecha = inicio.astimezone(tz_visitante).date() if inicio else min_fecha
        mes_base = fecha.replace(day=1)
        slots = _slots_dia_visitante(event_type, fecha, tz_visitante)

        ctx = {
            'event_type': event_type,
            'fecha': fecha,
            'fecha_iso': fecha.isoformat(),
            'min_fecha_iso': min_fecha.isoformat(),
            'max_fecha_iso': max_fecha.isoformat(),
            'slots_local': _slots_template(slots, tz_visitante),
            'tz_ref': event_type.host.timezone,
            'tz_visitante': str(tz_visitante),
            'hoy': hoy_local,
            'form_errors': form.errors,
            'nombre_invitado': request.POST.get('nombre_invitado', ''),
            'email_invitado': request.POST.get('email_invitado', ''),
            'telefono_invitado': request.POST.get('telefono_invitado', ''),
            'setter': request.POST.get('setter', ''),
            'notas': request.POST.get('notas', ''),
            'inicio_utc_str': request.POST.get('inicio_utc', ''),
            'slot_label': inicio.astimezone(tz_visitante).strftime('%H:%M') + ' h' if inicio else '',
            'is_team': True,
            'form_action_url': reverse('public_team:booking_submit', kwargs={'slug_equipo': event_type.slug_equipo}),
            'slots_url': reverse('public_team:slots_mes_json', kwargs={'slug_equipo': event_type.slug_equipo}),
        }
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha,
                                       hoy_local=hoy_local))
        if duplicado is not None:
            ctx.update(_duplicado_ctx(duplicado, inicio, tz_visitante))
        return _render_booking(request, ctx, invitado, event_type, status=400 if not duplicado else 200)


class ConfirmacionView(View):

    def get(self, request, token):
        reserva = get_object_or_404(
            Reserva.objects.select_related('event_type', 'host'),
            confirmacion_token=token,
        )
        # Mostrar la hora en la TZ que el visitante eligió al reservar.
        # Si la reserva es anterior al campo (default 'UTC'), se usa la TZ del host
        # como fallback razonable.
        tz_display_str = reserva.timezone_invitado or reserva.host.timezone
        try:
            tz_display = ZoneInfo(tz_display_str)
        except Exception:
            tz_display = ZoneInfo(reserva.host.timezone)
        inicio_local = reserva.inicio_utc.astimezone(tz_display)
        fin_local = (reserva.inicio_utc + timedelta(minutes=reserva.event_type.duracion_minutos)).astimezone(tz_display)
        # Pasamos strings pre-formateados para evitar que Django reconvierta
        # los datetimes a TIME_ZONE del servidor en el template (TIME_ZONE="Europe/Madrid").
        ctx = {
            'reserva': reserva,
            'inicio_local': inicio_local,
            'fin_local': fin_local,
            'inicio_hora_str': f"{inicio_local.hour}:{inicio_local.minute:02d}",
            'fin_hora_str':    f"{fin_local.hour}:{fin_local.minute:02d}",
            'inicio_fecha_str': (
                f"{_DIAS_ES[inicio_local.weekday()]}, "
                f"{inicio_local.day} de {_MESES_ES[inicio_local.month - 1]} "
                f"de {inicio_local.year}"
            ),
            'tz_host': tz_display_str,
        }
        cookie = f'cqx_reserva_{reserva.pk}'
        if (reserva.meta_directo == 'pendiente' and reserva.event_id
                and request.get_signed_cookie(cookie, default=None) == reserva.event_id):
            from .tasks import process_schedule_meta_capi

            contexto = build_schedule_ctx(reserva, para_meta=True)
            escuela = contexto.school_code
            permitido = (consentimiento.permite_marketing(request) and escuela in SCHOOL_PIXEL_META
                         and not consentimiento.gpc.excluido(reserva.email_invitado))
            reclamada = Reserva.objects.filter(
                pk=reserva.pk, meta_directo='pendiente', es_reagendamiento=False,
                estado=Reserva.Estado.CONFIRMADA,
            ).update(meta_directo=escuela if permitido else '')
            if reclamada and permitido:
                # Sin URL del documento: contiene el token privado de la reserva.
                ctx['schedule_pixel_url'] = 'https://www.facebook.com/tr/?' + urlencode({
                    'id': SCHOOL_PIXEL_META[escuela], 'ev': 'Schedule', 'eid': reserva.event_id,
                    'cd[value]': get_conversion_value(contexto.region, 'schedule'), 'cd[currency]': 'EUR',
                })
                registrar_conversion(request, reserva.event_id, escuela, 'Schedule', True, ruta='meta_img_html')
                transaction.on_commit(lambda: process_schedule_meta_capi.delay(reserva.pk), robust=True)
        if (not consentimiento.gpc.activo(request) and request.GET.get('pixel')
                and not consentimiento.gpc.excluido(reserva.email_invitado)
                and self._reclamar_pixel_sin_cookies(reserva, request.GET['pixel'])):
            contexto = build_schedule_ctx(reserva, para_meta=True)
            escuela = contexto.school_code
            if escuela in SCHOOL_PIXEL_META:
                decision, modo = consentimiento.estado_banner(request)
                ctx['schedule_pixel_sin_cookies'] = {
                    'escuela': escuela,
                    'meta': SCHOOL_PIXEL_META[escuela],
                    'metaEvent': 'Schedule',
                    'metaValue': get_conversion_value(contexto.region, 'schedule'),
                    'eventId': reserva.event_id,
                    'emailHash': hash_value(reserva.email_invitado),
                    'estadoBanner': {'decision': decision, 'modo': modo, 'permiso': False},
                    # El path contiene el token privado de la reserva.
                    'sinUrl': True,
                }
        resp = render(request, 'pages/public/booking/confirmacion.html', ctx)
        resp['Cache-Control'] = 'private, no-store'
        if cookie in request.COOKIES:
            resp.delete_cookie(cookie, path=request.path)
        # Es la pantalla a la que redirige el POST de reserva, así que dentro
        # del iframe de la academia es lo primero que se ve al terminar: sin
        # esto sale `X-Frame-Options: DENY` y el marco se cae justo después de
        # haber reservado bien. Mismo criterio que `_render_booking`: manda el
        # evento, no si venía token.
        if reserva.event_type.embebible:
            return embed.permitir_embebido(resp)
        return resp

    @staticmethod
    def _reclamar_pixel_sin_cookies(reserva, firma):
        if not firma or not reserva.event_id or reserva.marketing_permitido is not False:
            return False
        try:
            if _FIRMA_PIXEL_RESERVA.unsign(firma, max_age=300) != str(reserva.pk):
                return False
        except BadSignature:
            return False
        with transaction.atomic():
            bloqueada = Reserva.objects.select_for_update().get(pk=reserva.pk)
            if (bloqueada.es_reagendamiento or bloqueada.estado != Reserva.Estado.CONFIRMADA
                    or bloqueada.tags.filter(name=_MARCA_PIXEL_RESERVA).exists()):
                return False
            bloqueada.tags.add(_MARCA_PIXEL_RESERVA)
            return True


class EnlaceCortoSMSView(View):
    """Enlaces cortos de los SMS: solo redirigen a las páginas de siempre, que ya
    piden confirmación antes de cambiar nada. Así da igual que el móvil abra el
    enlace por su cuenta para generar la vista previa."""

    def get(self, request, codigo, destino):
        reserva = get_object_or_404(Reserva, sms_codigo=codigo)
        return redirect(f'public_token:{destino}', token=reserva.confirmacion_token)


class CancelarPublicaView(View):
    """Cancelación desde el enlace de los correos (confirmación y recordatorio).

    El GET NO cancela: enseña una página de confirmación con un botón que hace
    el POST. Es a propósito. El enlace viaja en un correo, y los clientes de
    correo y los antivirus abren solos los enlaces para previsualizarlos o
    escanearlos: si el GET cancelara, se cancelarían reservas sin que nadie
    tocara nada.
    """

    def get(self, request, token):
        reserva = get_object_or_404(
            Reserva.objects.select_related('event_type', 'host'),
            confirmacion_token=token,
        )
        tz_display_str = reserva.timezone_invitado or reserva.host.timezone
        try:
            tz_display = ZoneInfo(tz_display_str)
        except Exception:
            tz_display = ZoneInfo(reserva.host.timezone)
        inicio_local = reserva.inicio_utc.astimezone(tz_display)
        ctx = {
            'reserva': reserva,
            'ya_cancelada': reserva.estado != Reserva.Estado.CONFIRMADA,
            'inicio_hora_str': f"{inicio_local.hour}:{inicio_local.minute:02d}",
            'inicio_fecha_str': (
                f"{_DIAS_ES[inicio_local.weekday()]}, "
                f"{inicio_local.day} de {_MESES_ES[inicio_local.month - 1]} "
                f"de {inicio_local.year}"
            ),
            'tz_display': tz_display_str,
        }
        return render(request, 'pages/public/booking/cancelar_confirmar.html', ctx)

    def post(self, request, token):
        reserva = get_object_or_404(Reserva, confirmacion_token=token)
        from .models import CancelacionReserva
        cancelar_reserva(
            reserva,
            origen=CancelacionReserva.Origen.PUBLICA,
            detalle=reserva.email_invitado,
        )
        return render(request, 'pages/public/booking/cancelada.html', {'reserva': reserva})


class ConfirmarAsistenciaPublicaView(View):
    """Botón "Confirmar asistencia" de los correos.

    No toca Google Calendar: el invitado ya se inserta como attendee
    'accepted' al crear el evento (ver google_calendar/services.py), así que
    para Google la asistencia nunca estuvo en duda. Esto solo deja constancia
    de que el invitado abrió el correo y dijo que va.

    A diferencia de cancelar, aquí el GET sí marca: la acción no destruye nada
    y es idempotente, y el invitado espera un solo clic. El coste es que un
    antivirus que abra el enlace para escanearlo marca la asistencia sin que
    el invitado toque nada, así que este dato vale como señal, no como prueba.
    """

    def get(self, request, token):
        reserva = get_object_or_404(
            Reserva.objects.select_related('event_type', 'host'),
            confirmacion_token=token,
        )
        cancelada = reserva.estado != Reserva.Estado.CONFIRMADA
        ya_estaba = reserva.asistencia_confirmada

        if not cancelada and not ya_estaba:
            reserva.asistencia_confirmada = True
            reserva.asistencia_confirmada_en = dj_timezone.now()
            reserva.save(update_fields=['asistencia_confirmada', 'asistencia_confirmada_en'])

        return render(request, 'pages/public/booking/asistencia_confirmada.html', {
            'reserva': reserva,
            'cancelada': cancelada,
            'ya_estaba': ya_estaba,
        })


class ReemplazarPublicaView(View):
    """Endpoint disparado por el modal de duplicado.

    Recibe el token de la reserva vieja + los datos del form de la nueva,
    cancela la vieja y crea la nueva (mismo event_type que la vieja).
    """

    def post(self, request, token):
        vieja = get_object_or_404(
            Reserva.objects.select_related('event_type', 'host'),
            confirmacion_token=token,
        )
        if vieja.estado != Reserva.Estado.CONFIRMADA:
            return redirect('public_token:confirmacion', token=vieja.confirmacion_token)

        form = BookingForm(request.POST)
        if not form.is_valid():
            return redirect('public_token:confirmacion', token=vieja.confirmacion_token)

        # Mantener la TZ que el visitante tenía al hacer la reserva original.
        # Si el modal lleva un campo tz en el POST se usaría ese; de lo contrario
        # se preserva el de la reserva vieja para no cambiarla sin querer.
        tz_visitante = _tz_visitante(request, ZoneInfo(vieja.timezone_invitado or vieja.host.timezone))
        # En un evento «solo alumnos» la identidad no se puede cambiar al
        # reagendar: se conserva la de la reserva original. A esta vista se llega
        # con el enlace del correo, no con el token del LMS, así que el
        # formulario sería la única fuente; dejarlo mandar permitiría regalarle
        # la clase a alguien de fuera de la academia con un POST a mano.
        if vieja.event_type.solo_alumnos:
            nombre_final, email_final = vieja.nombre_invitado, vieja.email_invitado
        else:
            nombre_final = form.cleaned_data['nombre_invitado']
            email_final = form.cleaned_data['email_invitado']
        try:
            nueva = reemplazar_reserva(
                reserva_vieja_pk=vieja.pk,
                event_type=vieja.event_type,
                inicio_utc=form.cleaned_data['inicio_utc'],
                nombre_invitado=nombre_final,
                email_invitado=email_final,
                telefono_invitado=form.cleaned_data.get('telefono_invitado', ''),
                notas=form.cleaned_data.get('notas', ''),
                timezone_invitado=str(tz_visitante),
            )
        except InvitadoBloqueadoError as e:
            return bloqueos.redirigir(request, e)
        except LimiteReservasError as e:
            return redirect(url_limite_reservas(request, e))
        except SlotNoDisponibleError:
            # El slot nuevo se llenó entre que vio el modal y aceptó. Volvemos al confirmation
            # de la vieja para que pruebe otro horario.
            return redirect('public_token:confirmacion', token=vieja.confirmacion_token)

        _avisar_si_es_nueva(nueva)
        return _redirect_confirmacion(vieja.event_type, nueva)


# ── Reagendar desde el correo ─────────────────────────────────────────────────
#
# El botón «Reagendar» de los correos llevaba a la página pública del evento, y
# en un evento «solo alumnos» esa página pide el token del LMS: quien llegaba
# desde el correo se encontraba con «Esta página se abre desde la academia» y no
# podía mover su clase. Estas vistas se abren con el token de la reserva, que es
# lo que demuestra que quien está delante es el invitado —es quien recibió el
# correo—, así que no hace falta el del LMS.
#
# La identidad no se elige: sale de la reserva que se está moviendo. Al elegir
# hueco se enseña el mismo modal de «ya tienes una reserva», que deja claro que
# la actual se cancela, y es ese modal el que hace el reemplazo con
# `ReemplazarPublicaView`.

def _reserva_reagendable(token):
    """La reserva a mover y si todavía se puede (no cancelada y evento activo)."""
    reserva = get_object_or_404(
        Reserva.objects.select_related('event_type', 'host'),
        confirmacion_token=token,
    )
    if reserva.estado != Reserva.Estado.CONFIRMADA or not reserva.event_type.activo:
        return reserva, False
    return reserva, True


def _tz_reagendar(request, reserva):
    """La TZ del visitante, o la que tenía al reservar si no manda ninguna."""
    try:
        tz_fallback = ZoneInfo(reserva.timezone_invitado or reserva.host.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        tz_fallback = ZoneInfo(reserva.host.timezone)
    return _tz_visitante(request, tz_fallback)


def _ctx_reagendar(reserva, event_type, tz_visitante, hoy_local, min_fecha, max_fecha, fecha, slots):
    token = reserva.confirmacion_token
    return {
        'event_type': event_type,
        'host': event_type.host,
        'fecha': fecha,
        'fecha_iso': fecha.isoformat() if fecha else '',
        'min_fecha_iso': min_fecha.isoformat(),
        'max_fecha_iso': max_fecha.isoformat(),
        'slots_local': _slots_template(slots, tz_visitante) if fecha else [],
        'tz_host': event_type.host.timezone,
        'tz_visitante': str(tz_visitante),
        'hoy': hoy_local,
        'reagendando': True,
        'nombre_invitado': reserva.nombre_invitado,
        'email_invitado': reserva.email_invitado,
        'telefono_invitado': reserva.telefono_invitado,
        'notas': reserva.notas,
        'campos_identidad_bloqueados': True,
        'form_action_url': reverse('public_token:reagendar_submit', kwargs={'token': token}),
        'slots_url': reverse('public_token:reagendar_slots', kwargs={'token': token}),
    }


class ReagendarPublicaView(View):

    def get(self, request, token):
        reserva, reagendable = _reserva_reagendable(token)
        if not reagendable:
            return redirect('public_token:confirmacion', token=reserva.confirmacion_token)
        event_type = reserva.event_type

        tz_visitante = _tz_reagendar(request, reserva)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)

        fecha_str = request.GET.get('fecha', '')
        try:
            fecha = date.fromisoformat(fecha_str) if fecha_str else None
        except ValueError:
            fecha = None
        if fecha and (fecha < min_fecha or fecha > max_fecha):
            fecha = None

        mes_str = request.GET.get('mes', '')
        try:
            mes_base = date.fromisoformat(mes_str).replace(day=1) if mes_str else None
        except ValueError:
            mes_base = None
        if not mes_base:
            mes_base = fecha.replace(day=1) if fecha else min_fecha.replace(day=1)

        slots = _slots_dia_visitante(event_type, fecha, tz_visitante) if fecha else []
        ctx = _ctx_reagendar(reserva, event_type, tz_visitante, hoy_local,
                             min_fecha, max_fecha, fecha, slots)
        auto_avanzar = not request.GET.get('mes') and not fecha
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha,
                                       auto_avanzar=auto_avanzar, hoy_local=hoy_local))
        return _render_booking(request, ctx, None, event_type)


class ReagendarFormView(View):
    """Recibe el hueco elegido y enseña el modal de reemplazo.

    No reagenda: solo pinta la confirmación. Mover la reserva sin preguntar
    haría que un clic de más cancelara la clase que ya tenía.
    """

    def post(self, request, token):
        reserva, reagendable = _reserva_reagendable(token)
        if not reagendable:
            return redirect('public_token:confirmacion', token=reserva.confirmacion_token)
        event_type = reserva.event_type

        # El nombre y el email no vienen del formulario sino de la reserva:
        # se rellenan aquí para que la validación no dependa de lo que mande el
        # navegador.
        datos = request.POST.copy()
        datos['nombre_invitado'] = reserva.nombre_invitado
        datos['email_invitado'] = reserva.email_invitado
        form = BookingForm(datos)
        valido = form.is_valid()
        # Con el teléfono mal la hora elegida sigue valiendo: se repinta ese día
        # en vez de devolverle al primero del calendario.
        inicio = form.cleaned_data.get('inicio_utc')

        tz_visitante = _tz_reagendar(request, reserva)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        fecha = inicio.astimezone(tz_visitante).date() if inicio else min_fecha
        slots = _slots_dia_visitante(event_type, fecha, tz_visitante)

        ctx = _ctx_reagendar(reserva, event_type, tz_visitante, hoy_local,
                             min_fecha, max_fecha, fecha, slots)
        ctx.update({
            'telefono_invitado': request.POST.get('telefono_invitado', '') or reserva.telefono_invitado,
            'notas': request.POST.get('notas', ''),
            'inicio_utc_str': request.POST.get('inicio_utc', ''),
            'slot_label': inicio.astimezone(tz_visitante).strftime('%H:%M') + ' h' if inicio else '',
        })
        if not valido:
            ctx['form_errors'] = form.errors
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, fecha.replace(day=1),
                                       max_fecha, fecha, hoy_local=hoy_local))
        if valido:
            ctx.update(_duplicado_ctx(reserva, inicio, tz_visitante))
        return _render_booking(request, ctx, None, event_type, status=200 if valido else 400)


class ReagendarSlotsView(View):

    def get(self, request, token):
        reserva, reagendable = _reserva_reagendable(token)
        if not reagendable:
            return JsonResponse({'error': 'reserva no reagendable'}, status=410)
        event_type = reserva.event_type
        tz_visitante = _tz_reagendar(request, reserva)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        data = _calcular_slots_mes_json(
            event_type, tz_visitante, min_fecha, max_fecha,
            request.GET.get('mes', ''),
        )
        return JsonResponse(data)


def url_limite_reservas(request, error):
    """URL absoluta de la página de máximo alcanzado para este error.

    Absoluta por lo mismo que la del bloqueo: el funnel puede estar servido
    desde el dominio de la escuela.
    """
    params = {'evento': error.event_type.pk}
    if error.disponible_desde:
        params['desde'] = error.disponible_desde.isoformat()
    return request.build_absolute_uri(
        f"{reverse('public_token:limite_reservas')}?{urlencode(params)}"
    )


class LimiteReservasView(View):
    """Adonde va quien ya tiene el máximo de reservas del tipo de evento en su
    ventana de días. Lee el evento y la fecha de la URL: no hay nada que
    proteger, son el nombre del evento y su regla."""

    def get(self, request):
        evento = request.GET.get('evento', '')
        event_type = EventType.objects.filter(pk=evento).first() if evento.isdigit() else None
        try:
            desde = date.fromisoformat(request.GET.get('desde', ''))
        except ValueError:
            desde = None
        resp = render(request, 'pages/public/booking/limite_reservas.html', {
            'event_type': event_type,
            'desde': date_format(desde, r'j \d\e F \d\e Y') if desde else '',
        })
        # A esta página se llega también desde dentro del iframe de la academia.
        # Sin esto sale `X-Frame-Options: DENY` y el alumno, en vez de leer que
        # ya tiene el máximo de reservas, ve el error del navegador de que la
        # página ha rechazado la conexión.
        if event_type and event_type.embebible:
            return embed.permitir_embebido(resp)
        return resp


class ReservaNoProcesadaView(View):
    """Adonde se manda por defecto a quien intenta reservar estando bloqueado
    (ver `bloqueos.py`). Se puede cambiar por otra URL en el admin."""

    def get(self, request):
        return render(request, 'pages/public/booking/reserva_no_procesada.html')


# ── Enlace único de un solo uso ───────────────────────────────────────────────

class EnlaceUnicoPageView(View):

    def get(self, request, token):
        enlace = get_object_or_404(EnlaceUnico, token=token)
        if enlace.usado:
            return render(request, 'pages/public/booking/enlace_expirado.html', status=410)

        event_type = enlace.event_type
        if not event_type.activo:
            return render(request, 'pages/public/booking/enlace_expirado.html', status=410)
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)

        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)

        fecha_str = request.GET.get('fecha', '')
        try:
            fecha = date.fromisoformat(fecha_str) if fecha_str else None
        except ValueError:
            fecha = None
        if fecha and (fecha < min_fecha or fecha > max_fecha):
            fecha = None

        mes_str = request.GET.get('mes', '')
        try:
            mes_base = date.fromisoformat(mes_str).replace(day=1) if mes_str else None
        except ValueError:
            mes_base = None
        if not mes_base:
            mes_base = fecha.replace(day=1) if fecha else min_fecha.replace(day=1)

        slots_local = []
        if fecha:
            slots_local = _slots_template(
                _slots_dia_visitante(event_type, fecha, tz_visitante),
                tz_visitante,
            )

        ctx = {
            'event_type': event_type,
            'host': event_type.host,
            'fecha': fecha,
            'fecha_iso': fecha.isoformat() if fecha else '',
            'min_fecha_iso': min_fecha.isoformat(),
            'max_fecha_iso': max_fecha.isoformat(),
            'slots_local': slots_local,
            'tz_host': event_type.host.timezone,
            'tz_visitante': str(tz_visitante),
            'hoy': hoy_local,
            'form_action_url': reverse('public_enlace_unico:booking_submit', kwargs={'token': token}),
            'slots_url': reverse('public_enlace_unico:slots_mes_json', kwargs={'token': token}),
        }
        auto_avanzar = not request.GET.get('mes') and not fecha
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha,
                                       auto_avanzar=auto_avanzar, hoy_local=hoy_local))
        return _render_booking(request, ctx, invitado, event_type)


class EnlaceUnicoFormView(View):

    def post(self, request, token):
        enlace = get_object_or_404(EnlaceUnico, token=token)
        if enlace.usado:
            return render(request, 'pages/public/booking/enlace_expirado.html', status=410)

        event_type = enlace.event_type
        if not event_type.activo:
            return render(request, 'pages/public/booking/enlace_expirado.html', status=410)
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)

        form = BookingForm(request.POST)
        if not form.is_valid():
            return self._render_with_errors(request, enlace, event_type, form)

        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        nombre_final, email_final = _identidad(form, invitado)
        try:
            reserva = crear_reserva(
                event_type=event_type,
                inicio_utc=form.cleaned_data['inicio_utc'],
                nombre_invitado=nombre_final,
                email_invitado=email_final,
                telefono_invitado=form.cleaned_data.get('telefono_invitado', ''),
                notas=form.cleaned_data.get('notas', ''),
                timezone_invitado=str(tz_visitante),
                tracking={'url': form.cleaned_data.get('url', '')},
                alumno_lms_uid=_uid_alumno(invitado),
            )
        except InvitadoBloqueadoError as e:
            return bloqueos.redirigir(request, e)
        except LimiteReservasError as e:
            return redirect(url_limite_reservas(request, e))
        except ReservaDuplicadaError as e:
            return self._render_with_errors(request, enlace, event_type, form, duplicado=e.reserva_existente)
        except SlotNoDisponibleError as e:
            form.add_error(None, str(e))
            return self._render_with_errors(request, enlace, event_type, form)

        enlace.usado = True
        enlace.usado_en = dj_timezone.now()
        enlace.save(update_fields=['usado', 'usado_en'])

        _avisar_si_es_nueva(reserva)
        return _redirect_confirmacion(event_type, reserva)

    def _render_with_errors(self, request, enlace, event_type, form, duplicado=None):
        try:
            invitado = embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado as e:
            return embed.respuesta_denegada(request, e)
        inicio = form.cleaned_data.get('inicio_utc') if form.is_bound and form.cleaned_data else None
        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        fecha = inicio.astimezone(tz_visitante).date() if inicio else min_fecha
        mes_base = fecha.replace(day=1)
        slots = _slots_dia_visitante(event_type, fecha, tz_visitante)
        token = str(enlace.token)

        ctx = {
            'event_type': event_type,
            'host': event_type.host,
            'fecha': fecha,
            'fecha_iso': fecha.isoformat(),
            'min_fecha_iso': min_fecha.isoformat(),
            'max_fecha_iso': max_fecha.isoformat(),
            'slots_local': _slots_template(slots, tz_visitante),
            'tz_host': event_type.host.timezone,
            'tz_visitante': str(tz_visitante),
            'hoy': hoy_local,
            'form_errors': form.errors,
            'nombre_invitado': request.POST.get('nombre_invitado', ''),
            'email_invitado': request.POST.get('email_invitado', ''),
            'telefono_invitado': request.POST.get('telefono_invitado', ''),
            'notas': request.POST.get('notas', ''),
            'inicio_utc_str': request.POST.get('inicio_utc', ''),
            'slot_label': inicio.astimezone(tz_visitante).strftime('%H:%M') + ' h' if inicio else '',
            'form_action_url': reverse('public_enlace_unico:booking_submit', kwargs={'token': token}),
            'slots_url': reverse('public_enlace_unico:slots_mes_json', kwargs={'token': token}),
        }
        ctx.update(_build_calendar_ctx(event_type, tz_visitante, min_fecha, mes_base, max_fecha, fecha,
                                       hoy_local=hoy_local))
        if duplicado is not None:
            ctx.update(_duplicado_ctx(duplicado, inicio, tz_visitante))
        return _render_booking(request, ctx, invitado, event_type, status=400 if not duplicado else 200)


class EnlaceUnicoSlotsView(View):

    def get(self, request, token):
        enlace = get_object_or_404(EnlaceUnico, token=token)
        if enlace.usado:
            return JsonResponse({'error': 'enlace expirado'}, status=410)

        event_type = enlace.event_type
        try:
            embed.invitado_de_request(request, event_type)
        except embed.AccesoDenegado:
            return JsonResponse({'error': 'acceso restringido'}, status=403)
        tz_ref = ZoneInfo(event_type.host.timezone)
        tz_visitante = _tz_visitante(request, tz_ref)
        hoy_local = datetime.now(tz_visitante).date()
        min_fecha, max_fecha = event_type.ventana_reservas(hoy_local)
        data = _calcular_slots_mes_json(
            event_type, tz_visitante, min_fecha, max_fecha,
            request.GET.get('mes', ''),
        )
        return JsonResponse(data)
