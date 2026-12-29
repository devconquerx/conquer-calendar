import logging
import uuid
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone as django_tz
from googleapiclient.errors import HttpError

from .exceptions import EmailFueraDeDominioError, ServiceAccountNoConfiguradaError
from .models import GoogleCalendarEvento, GoogleCalendarSyncEstado
from .services import obtener_servicio_calendar

logger = logging.getLogger(__name__)

_VENTANA_SYNC_DIAS = 90

_AVISO_FALLO_CADA = 24 * 3600


def _avisar_fallo(host, estado_previo, mensaje, *args, exc_info=False):
    """Loguea un fallo de sync sin inundar Sentry: el cron pasa cada 10 min.

    - Si el host venía bien, es warning: Google falla a veces una sola vez
      (`unauthorized_client` suelto, FUNNELS-2E) y la pasada siguiente va bien.
    - Si ya venía con error, el fallo se repite: error, una vez al día por host.
      Un host sin Google Calendar (FUNNELS-1F, `notACalendarUser`) avisaba en
      cada pasada.
    """
    clave = f'gcal_sync_fallo_avisado:{host.pk}'
    if estado_previo == GoogleCalendarSyncEstado.ERROR and cache.add(clave, True, _AVISO_FALLO_CADA):
        logger.error(mensaje, *args, exc_info=exc_info)
    else:
        logger.warning(mensaje, *args, exc_info=exc_info)


def _marcar_error(sync_estado):
    """Pasa el host a error y devuelve el estado que tenía."""
    previo = sync_estado.estado
    sync_estado.estado = GoogleCalendarSyncEstado.ERROR
    sync_estado.save(update_fields=['estado'])
    return previo


def _limpiar_aviso(host):
    cache.delete(f'gcal_sync_fallo_avisado:{host.pk}')


def _host_declino(item):
    """
    True si el dueño del calendario rechazó la invitación al evento.

    El attendee con `self: True` es el propio host. Google mantiene el evento
    en su calendario (lo muestra tachado) pero freebusy NO lo cuenta como
    ocupado, así que la copia local debe tratarlo igual o bloquearía slots
    que en realidad están libres.
    """
    return any(
        a.get('self') and a.get('responseStatus') == 'declined'
        for a in item.get('attendees', [])
    )


def _invitados_que_declinaron(item):
    """
    Emails de los invitados —no el dueño del calendario— que rechazaron.

    A diferencia del "No" del host, este no tacha el evento ni libera la hora:
    para el calendario del host la cita sigue en pie, así que la copia local
    debe seguir tratándola como ocupada hasta que se cancele la reserva.

    Devuelve los emails y no un booleano a propósito: en estos eventos hay más
    attendees que el invitado (setters, cuentas antiguas del workspace, la sala)
    y el "No" de cualquiera de ellos no es una cancelación. Quien decide es el
    email que figura en la reserva, y eso se compara luego.
    """
    return {
        a['email'].lower()
        for a in item.get('attendees', [])
        if a.get('email')
        and not a.get('self')
        and a.get('responseStatus') == 'declined'
    }


def _evento_movido(item):
    """
    True si el evento se fue a otro calendario con `events.move`.

    Visto desde el calendario de origen, un evento movido y uno borrado llegan
    igual en el sync incremental: `{id, status: 'cancelled'}` y nada más. Hay
    que pedirlo con `events().get` para distinguirlos, y ahí sí se separan:

    - Borrado o cancelado por su dueño: Google lo devuelve `cancelled` pero
      conserva `organizer` y `attendees`.
    - Movido: `cancelled` y sin `organizer` ni `attendees`, porque ese
      calendario ya no pinta nada en él. El evento sigue vivo, con el mismo ID,
      en el calendario al que se movió.

    Comprobado en producción el 17/09/2026 contra 40 cancelaciones del sync: 9
    borrados (todos con organizador) y 5 movimientos del botón SOS del CRM
    (todos sin él, y con el evento ya en el calendario de otro host).
    """
    return item.get('status') == 'cancelled' and not item.get('organizer')


def _organizo_yo(item):
    """True si el dueño del calendario es el organizador del evento."""
    return bool((item.get('organizer') or {}).get('self'))


def _reasignar_reserva(reserva, nuevo_host):
    """
    Pasa una reserva confirmada al host al que se movió su evento.

    Es lo que hace el botón SOS del CRM: la llamada cambia de closer y el
    evento de calendario con ella. La reserva tiene que seguirle, o el hueco
    queda bloqueado en quien ya no la atiende, libre en quien sí, y cancelar o
    reagendar desde la app tocaría el calendario equivocado.

    Devuelve False si no se pudo: la restricción de unicidad no deja dos
    reservas exclusivas del mismo host a la misma hora. En ese caso la reserva
    se queda donde estaba —confirmada, no cancelada— para que lo mire alguien.
    """
    from calendario.bookings.models import Reserva
    from calendario.bookings.services import invalidar_slots_por_host

    host_anterior = reserva.host
    try:
        with transaction.atomic():
            actualizadas = (
                Reserva.objects
                .filter(pk=reserva.pk, estado=Reserva.Estado.CONFIRMADA,
                        host_id=host_anterior.pk)
                .update(host=nuevo_host, fecha_actualizacion=django_tz.now())
            )
    except IntegrityError:
        logger.warning(
            "sync: la reserva %s se movió en Google de %s a %s, pero %s ya tiene "
            "otra reserva exclusiva a esa hora (%s). Se deja con %s.",
            reserva.pk, host_anterior.email, nuevo_host.email, nuevo_host.email,
            reserva.inicio_utc, host_anterior.email,
        )
        return False
    if not actualizadas:
        # Otra pasada del sync se adelantó, o la reserva ya no está confirmada.
        return False

    reserva.host = nuevo_host
    for host_id in (host_anterior.pk, nuevo_host.pk):
        transaction.on_commit(lambda h=host_id: invalidar_slots_por_host(h))
    logger.info(
        "sync: reserva %s reasignada de %s a %s porque su evento se movió en "
        "Google Calendar (inicio=%s, invitado=%s)",
        reserva.pk, host_anterior.email, nuevo_host.email,
        reserva.inicio_utc, reserva.email_invitado,
    )
    return True


def _pedir_evento(host_email, google_event_id):
    """`events().get` sobre el calendario principal de `host_email`."""
    return obtener_servicio_calendar(host_email).events().get(
        calendarId='primary', eventId=google_event_id,
    ).execute()


def _resolver_evento_movido(reserva):
    """
    Si el evento de la reserva se movió a otro calendario, la reasigna y
    devuelve True: la reserva NO debe cancelarse. Devuelve False si el evento
    se canceló de verdad, que es cuando sí toca cancelar.

    Se pregunta a Google por el evento desde el calendario del host de la
    reserva (ver `_evento_movido`). Si la consulta falla se devuelve False: es
    lo que se hacía antes de existir esta comprobación, y un fallo puntual de
    red no debe dejar en pie cancelaciones reales.

    Para saber adónde fue no basta con buscar el ID en la copia local de los
    demás hosts: ahí también lo tiene cualquier host que estuviera invitado a
    la cita (otro closer, un setter). Se pregunta a Google desde cada uno y
    el destino es el que figura como organizador.

    Movido pero sin destino entre los hosts de la app → no se cancela: o el
    sync del destino todavía no ha recibido el evento, y lo reasignará él al
    recibirlo (ver `_reasignar_reservas_recibidas`), o se movió a alguien que
    no es host, y la reserva se queda confirmada donde estaba.
    """
    from django.contrib.auth import get_user_model

    try:
        item = _pedir_evento(reserva.host.email, reserva.google_event_id)
    except Exception:
        logger.warning(
            "sync: no se pudo comprobar si el evento de la reserva %s se movió "
            "(host=%s); se trata como cancelado",
            reserva.pk, reserva.host.email, exc_info=True,
        )
        return False

    if not _evento_movido(item):
        return False

    candidatos = (
        get_user_model().objects
        .filter(
            is_active=True,
            eventos_gcal__google_event_id=reserva.google_event_id,
        )
        .exclude(pk=reserva.host_id)
        .distinct()
    )
    for candidato in candidatos:
        try:
            item_candidato = _pedir_evento(candidato.email, reserva.google_event_id)
        except Exception:
            continue
        if item_candidato.get('status') != 'cancelled' and _organizo_yo(item_candidato):
            if not _reasignar_reserva(reserva, candidato):
                logger.warning(
                    "sync: reserva %s movida en Google a %s sin poder "
                    "reasignarla; no se cancela", reserva.pk, candidato.email,
                )
            return True

    logger.info(
        "sync: el evento de la reserva %s (host=%s) se movió a un calendario "
        "que todavía no conocemos; no se cancela",
        reserva.pk, reserva.host.email,
    )
    return True


def _reasignar_reservas_recibidas(host, google_event_ids):
    """
    El otro lado de un `events.move`: al calendario de `host` le acaba de
    llegar un evento que organiza él y que pertenece a una reserva de otro host.

    Solo se reasigna cuando el host anterior ya no tiene el evento en su copia
    local. Mientras lo tenga puede ser que su sync aún no haya pasado —y
    entonces lo reasignará él, en `_resolver_evento_movido`— o que las dos
    cuentas compartan buzón (alias como los de Raúl y Chema), y en ese caso no
    hay nada que mover.
    """
    if not google_event_ids:
        return
    from calendario.bookings.models import Reserva

    reservas = (
        Reserva.objects
        .filter(
            estado=Reserva.Estado.CONFIRMADA,
            google_event_id__in=list(google_event_ids),
        )
        .exclude(host=host)
        .select_related('host')
    )
    for r in reservas:
        if GoogleCalendarEvento.objects.filter(
            host_id=r.host_id, google_event_id=r.google_event_id,
        ).exists():
            continue
        _reasignar_reserva(r, host)


def _parse_evento(item):
    """
    Extrae campos relevantes de un item de events.list.
    Devuelve dict listo para upsert, o None si el evento debe ignorarse
    (p.ej. eventos recurrentes padre sin fecha).
    """
    estado = item.get('status', 'confirmed')
    transparencia = item.get('transparency', 'opaque')

    # Un evento rechazado por el host no ocupa su agenda: se guarda como
    # 'transparent' para que el cálculo de slots lo ignore, igual que hace
    # freebusy de Google. Sin esto la copia local bloquea huecos libres.
    if estado != 'cancelled' and _host_declino(item):
        transparencia = 'transparent'

    # Un evento cancelado/eliminado llega en el sync incremental como
    # {id, status: 'cancelled'} SIN start/end. Hay que devolver los campos
    # mínimos para que _upsert_evento lo borre de la copia local; si cayera
    # por el parseo normal de fechas devolvería None y la cancelación se
    # perdería, dejando un evento fantasma que bloquea slots para siempre.
    if estado == 'cancelled':
        return {
            'titulo': '',
            'inicio_utc': None,
            'fin_utc': None,
            'es_todo_el_dia': False,
            'transparencia': transparencia,
            'estado': estado,
        }

    titulo = (item.get('summary') or '').strip()
    start = item.get('start', {})
    end = item.get('end', {})

    es_todo_el_dia = 'date' in start and 'dateTime' not in start

    if es_todo_el_dia:
        try:
            inicio_utc = datetime.fromisoformat(start['date']).replace(
                hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc
            )
            fin_utc = datetime.fromisoformat(end['date']).replace(
                hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc
            )
        except (KeyError, ValueError):
            return None
    else:
        try:
            inicio_str = start.get('dateTime', '')
            fin_str = end.get('dateTime', '')
            if not inicio_str or not fin_str:
                return None
            inicio_utc = datetime.fromisoformat(inicio_str.replace('Z', '+00:00')).astimezone(timezone.utc)
            fin_utc = datetime.fromisoformat(fin_str.replace('Z', '+00:00')).astimezone(timezone.utc)
        except (ValueError, TypeError):
            return None

    if fin_utc <= inicio_utc:
        return None

    return {
        'titulo': titulo,
        'inicio_utc': inicio_utc,
        'fin_utc': fin_utc,
        'es_todo_el_dia': es_todo_el_dia,
        'transparencia': transparencia,
        'estado': estado,
    }


def _reconciliar_overbooking(host, titulos_por_event_id):
    """
    Actualiza Reserva.permite_overbooking según el modo de su tipo de evento.
    Con doble reserva explícita no depende del título. En el modo antiguo,
    compara el título con las palabras/emojis de las reglas free/busy.

    El cálculo de slots ya no depende de este flag para decidir si una reserva
    bloquea: allí manda el título del evento contra las palabras del tipo que se
    está consultando (ver `_abiertas_para_event_type` en bookings.services). Aquí
    el flag se mantiene al día porque sigue siendo lo que relaja la restricción de
    unicidad (host, inicio_utc) en la base de datos, y el respaldo para reservas
    cuyo evento todavía no está en la copia local.

    `titulos_por_event_id`: dict {google_event_id: titulo} de los eventos
    sincronizados en esta pasada. Solo toca reservas confirmadas del host cuyo
    google_event_id esté en ese dict. Idempotente: solo escribe si el flag cambia.
    """
    if not titulos_por_event_id:
        return
    from calendario.bookings.models import Reserva
    from .services import titulo_libera_horario

    reservas = (
        Reserva.objects
        .filter(
            host=host,
            estado=Reserva.Estado.CONFIRMADA,
            google_event_id__in=list(titulos_por_event_id.keys()),
        )
        .select_related('event_type')
    )
    for r in reservas:
        titulo = titulos_por_event_id.get(r.google_event_id, '')
        palabras = r.event_type.gcal_palabras_ignorar_lista
        nuevo = r.event_type.permite_doble_reserva or titulo_libera_horario(titulo, palabras)
        if nuevo == r.permite_overbooking:
            continue
        # Cerrar una reserva que comparte horario con otra dejaría dos exclusivas
        # en el mismo slot y la restricción de unicidad lo rechazaría. Esa
        # convivencia es legítima —el slot se ofreció porque las reglas del tipo
        # que se reservó liberaban lo que había—, así que se deja el flag como
        # está en vez de intentarlo y comerse el IntegrityError en cada pasada.
        if not nuevo and Reserva.objects.filter(
            host=host,
            inicio_utc=r.inicio_utc,
            estado=Reserva.Estado.CONFIRMADA,
        ).exclude(pk=r.pk).exists():
            continue
        # Savepoint por reserva: si quitar la palabra a esta reserva dejaría DOS
        # exclusivas (sin palabra) en el mismo slot, la restricción de unicidad
        # lo rechaza. Lo aislamos para NO romper el sync del host: se loguea y la
        # reserva se queda con su flag anterior (sigue como overbooking). Igual
        # que Calendly: no se traba, queda para que un humano lo resuelva.
        try:
            with transaction.atomic():
                r.permite_overbooking = nuevo
                r.save(update_fields=['permite_overbooking'])
        except IntegrityError:
            logger.warning(
                "overbooking: no se pudo poner permite_overbooking=%s en reserva %s "
                "(host=%s, inicio=%s) — ya hay otra reserva exclusiva en ese slot. "
                "Se deja como estaba; resolver los títulos en Google Calendar.",
                nuevo, r.pk, host.email, r.inicio_utc,
            )


def _leer_fecha_corte(nombre_setting):
    """
    Lee una fecha de corte ISO de settings. Sin valor devuelve una fecha
    inalcanzable, o sea: no cancelar nada. Es preferible quedarse corto a
    repetir el incidente del 20/08/2026, cuando esto se activó de golpe sobre
    meses de rechazos acumulados.
    """
    valor = getattr(settings, nombre_setting, None)
    if not valor:
        return django_tz.now() + timedelta(days=3650)  # nunca
    if isinstance(valor, str):
        fecha = datetime.fromisoformat(valor)
        if django_tz.is_naive(fecha):
            fecha = django_tz.make_aware(fecha, timezone.utc)
        return fecha
    return valor


def _fecha_corte_cancelacion():
    """Desde cuándo se cancela por un rechazo del HOST."""
    return _leer_fecha_corte('CANCELAR_RECHAZOS_DESDE')


def _fecha_corte_cancelacion_invitado():
    """
    Desde cuándo se cancela por un rechazo del INVITADO.

    Corte propio y no el del host: los "No" de invitados acumulados son muchos
    más, y el corte del host lleva tiempo puesto y funcionando —moverlo para
    estrenar esto apagaría cancelaciones de host que hoy salen bien—. Vacío
    hasta que se encienda a mano con la fecha del despliegue.
    """
    return _leer_fecha_corte('CANCELAR_RECHAZOS_INVITADO_DESDE')


def _cancelar_reservas_rechazadas(host, google_event_ids, declinados_por_invitado=None,
                                  cancelados=None):
    """
    Cancela las reservas que en Google Calendar figuran rechazadas.

    Dos caminos, porque Google los trata distinto:

    - **El host** le da a "No" (o borra el evento). Google tacha el evento y
      libera la hora, así que el sync ya quitaba el evento de la copia local,
      pero la reserva seguía confirmada: el hueco no se liberaba, el invitado no
      se enteraba y le seguían llegando recordatorios de una cita a la que no
      iba a ir nadie. Llegan en `google_event_ids`.
    - **El invitado** le da a "No". Google no tacha nada ni libera la hora —para
      el host la cita sigue en pie—, así que aquí no había ninguna señal que
      seguir. Llegan en `declinados_por_invitado` como {event_id: {emails}} y se
      cancelan solo si el email que dijo que no es el de la reserva.

    `cancelados` son los IDs que llegaron como `status: cancelled`, un
    subconjunto de `google_event_ids`. Entre ellos van también los eventos que
    se movieron a otro calendario (el botón SOS del CRM): esos no se cancelan,
    la reserva pasa al nuevo host. Ver `_resolver_evento_movido`.

    `cancelar_reserva` cierra las tres cosas de una: libera el hueco, saca la
    reserva del envío de recordatorios (filtran por confirmada) y avisa por
    correo, porque `cancelar_evento_google` hace el patch con sendUpdates='all'
    —que cuando cancela el invitado es justo lo que hace falta: el aviso le
    llega al host, que es quien no se estaba enterando—.
    Es idempotente, así que un evento que vuelva a pasar por el sync no reabre
    nada ni duplica avisos.
    """
    declinados_por_invitado = declinados_por_invitado or {}
    cancelados = set(cancelados or [])
    rechazados_por_host = set(google_event_ids or [])
    ids = rechazados_por_host | set(declinados_por_invitado)
    if not ids:
        return
    from calendario.bookings.models import CancelacionReserva, Reserva
    from calendario.bookings.services import cancelar_reserva

    # Corte de arranque: solo reservas nacidas DESPUÉS de encender esto, y cada
    # carril con el suyo.
    #
    # El sync incremental no trae "los rechazos de ahora", trae cualquier evento
    # que se haya tocado. Sin este corte, un rechazo de hace semanas se cancela
    # hoy y le llega un correo al invitado por una cita que ya nadie esperaba:
    # eso fue el incidente del 20/08/2026, ~8 cancelaciones por hora drenando
    # meses de histórico.
    #
    # Filtrar por fecha de creación se limpia solo: según pasan los días todas
    # las reservas vivas son posteriores al corte y el filtro deja de descartar
    # nada. El arrastre anterior se procesa aparte y a mano con el comando
    # `cancelar_reservas_rechazadas`.
    corte_host = _fecha_corte_cancelacion()
    corte_invitado = _fecha_corte_cancelacion_invitado()

    reservas = (
        Reserva.objects
        .filter(
            host=host,
            estado=Reserva.Estado.CONFIRMADA,
            google_event_id__in=list(ids),
            fecha_creacion__gte=min(corte_host, corte_invitado),
        )
        .select_related('event_type', 'host')
    )
    for r in reservas:
        if r.google_event_id in rechazados_por_host:
            if r.fecha_creacion < corte_host:
                continue
            if r.google_event_id in cancelados and _resolver_evento_movido(r):
                continue
            # OJO con la autoría: `usuario` se deja vacío a propósito. Lo único
            # que sabemos es que la invitación del host FIGURA rechazada; quién
            # la rechazó no lo dice la API de Google. Y en estos calendarios hay
            # varias identidades con permiso de escritura —los setters, cuentas
            # antiguas y hasta el grupo de toda la empresa—, así que cualquiera
            # pudo hacerlo. Poner aquí al host lo señalaba a él por algo que a
            # lo mejor no hizo (pasó el 20/08/2026 con una cita de Ezequiel).
            # Para saber el autor real hay que mirar los registros de auditoría
            # de Google Workspace: Informes → Auditoría → Eventos de Calendar.
            origen = CancelacionReserva.Origen.SYNC_GCAL
            detalle = f'la invitación de {host.email} figura rechazada en Google Calendar'
            quien = f'el host ({host.email})'
        else:
            # Aquí sí se sabe quién: el "No" viene firmado con el email del
            # invitado de la reserva. Cualquier otro attendee que rechace
            # (un setter, la sala, una cuenta vieja) no cancela nada.
            if r.fecha_creacion < corte_invitado:
                continue
            if (r.email_invitado or '').lower() not in declinados_por_invitado.get(r.google_event_id, set()):
                continue
            # Origen propio y no SYNC_GCAL: este sí es el invitado, y su
            # cancelación tardía cuenta para el límite de reservas como la
            # que hace desde su enlace (ver `_fechas_para_limite`).
            origen = CancelacionReserva.Origen.RECHAZO_INVITADO
            detalle = f'{r.email_invitado} rechazó la invitación en Google Calendar'
            quien = f'el invitado ({r.email_invitado})'
        try:
            cancelar_reserva(
                r,
                origen=origen,
                detalle=detalle,
            )
            logger.info(
                "sync: reserva %s cancelada porque %s la rechazó en Google "
                "(host=%s, inicio=%s, invitado=%s)",
                r.pk, quien, host.email, r.inicio_utc, r.email_invitado,
            )
        except Exception:
            # Que una reserva falle no puede tumbar el sync del host entero.
            logger.exception(
                "sync: no se pudo cancelar la reserva %s rechazada en Google (host=%s)",
                r.pk, host.email,
            )


def _upsert_evento(host, google_event_id, campos):
    """Upsert de un evento. Si cancelled/transparent, lo borra."""
    cancelado = campos['estado'] == 'cancelled'
    transparente = campos['transparencia'] == 'transparent'

    if cancelado or transparente:
        GoogleCalendarEvento.objects.filter(
            host=host, google_event_id=google_event_id
        ).delete()
        return

    GoogleCalendarEvento.objects.update_or_create(
        host=host,
        google_event_id=google_event_id,
        defaults=campos,
    )


def sincronizar_host_completo(host):
    """
    Sync completo desde events.list paginado. Idempotente.
    Limpia eventos previos del host y repuebla desde Google.
    Guarda nextSyncToken y marca estado='activo'.
    Fail-soft: loguea error y marca estado='error' sin propagar.
    """
    sync_estado, _ = GoogleCalendarSyncEstado.objects.get_or_create(host=host)

    try:
        servicio = obtener_servicio_calendar(host.email)
    except (ServiceAccountNoConfiguradaError, EmailFueraDeDominioError) as e:
        logger.error("sync_completo: no se puede obtener servicio para %s — %s", host.email, e)
        sync_estado.estado = GoogleCalendarSyncEstado.ERROR
        sync_estado.save(update_fields=['estado'])
        return

    ahora = django_tz.now()
    time_min = ahora.isoformat()
    time_max = (ahora + timedelta(days=_VENTANA_SYNC_DIAS)).isoformat()

    try:
        request = servicio.events().list(
            calendarId='primary',
            singleEvents=True,
            timeMin=time_min,
            timeMax=time_max,
            maxResults=250,
        )

        nuevos_eventos = {}
        next_sync_token = None

        while request is not None:
            response = request.execute()
            for item in response.get('items', []):
                google_event_id = item.get('id')
                if not google_event_id:
                    continue
                campos = _parse_evento(item)
                if campos is None:
                    continue
                nuevos_eventos[google_event_id] = campos

            next_sync_token = response.get('nextSyncToken')
            request = servicio.events().list_next(request, response)

        with transaction.atomic():
            # Limpia copia previa y repuebla
            GoogleCalendarEvento.objects.filter(host=host).delete()
            for google_event_id, campos in nuevos_eventos.items():
                cancelado = campos['estado'] == 'cancelled'
                transparente = campos['transparencia'] == 'transparent'
                if not cancelado and not transparente:
                    GoogleCalendarEvento.objects.create(
                        host=host,
                        google_event_id=google_event_id,
                        **campos,
                    )

            sync_estado.sync_token = next_sync_token or ''
            sync_estado.estado = GoogleCalendarSyncEstado.ACTIVO
            sync_estado.ultima_sync_utc = django_tz.now()
            sync_estado.save(update_fields=['sync_token', 'estado', 'ultima_sync_utc'])

            # Reglas free/busy: reconciliar el flag de overbooking de las reservas
            # según el título actual de su evento en GCal.
            _reconciliar_overbooking(
                host,
                {gid: c.get('titulo', '') for gid, c in nuevos_eventos.items()},
            )

        _limpiar_aviso(host)
        logger.info(
            "sync_completo: OK host=%s eventos_activos=%d sync_token=%s",
            host.email,
            GoogleCalendarEvento.objects.filter(host=host).count(),
            bool(next_sync_token),
        )

    except HttpError as e:
        _avisar_fallo(host, _marcar_error(sync_estado),
                      "sync_completo: HttpError %s para %s — %s", e.resp.status, host.email, e)
    except Exception:
        _avisar_fallo(host, _marcar_error(sync_estado),
                      "sync_completo: error inesperado para %s", host.email, exc_info=True)


def sincronizar_host_incremental(host):
    """
    Sync incremental usando syncToken. Si recibe 410 Gone, hace resync completo.
    Usa select_for_update para serializar syncs concurrentes del mismo host.
    Fail-soft: loguea y sale sin romper el request del visitante.
    """
    try:
        sync_estado = GoogleCalendarSyncEstado.objects.get(host=host)
    except GoogleCalendarSyncEstado.DoesNotExist:
        logger.info("sync_incremental: no hay sync_estado para %s, iniciando sync completo", host.email)
        sincronizar_host_completo(host)
        return

    if not sync_estado.sync_token:
        logger.info("sync_incremental: sin sync_token para %s, iniciando sync completo", host.email)
        sincronizar_host_completo(host)
        return

    try:
        servicio = obtener_servicio_calendar(host.email)
    except (ServiceAccountNoConfiguradaError, EmailFueraDeDominioError) as e:
        logger.error("sync_incremental: no se puede obtener servicio para %s — %s", host.email, e)
        return

    try:
        with transaction.atomic():
            sync_estado = GoogleCalendarSyncEstado.objects.select_for_update(
                skip_locked=True
            ).filter(host=host).first()

            if sync_estado is None:
                # Otro proceso tiene el lock; ya está sincronizando
                logger.debug("sync_incremental: lock no obtenido para %s, omitiendo", host.email)
                return

            try:
                # singleEvents=True DEBE coincidir con el sync completo, que
                # genera el syncToken con ese mismo parámetro. Si no coincide,
                # Google deja de propagar bien los cambios de eventos recurrentes
                # (cancelaciones/movimientos de instancias), dejando eventos
                # fantasma en la copia local que bloquean slots para siempre.
                request = servicio.events().list(
                    calendarId='primary',
                    syncToken=sync_estado.sync_token,
                    singleEvents=True,
                )
                next_sync_token = None
                hay_cambios = False
                titulos_por_event_id = {}
                # El rechazo se lee del item crudo, que es donde está el
                # responseStatus: `_parse_evento` ya no distingue un rechazo de
                # un evento que el host marcó a mano como "Disponible" (los dos
                # salen transparent) y ese sí debe seguir con su reserva en pie.
                # El del invitado ni siquiera deja rastro en el evento parseado:
                # no lo pone transparent porque la hora del host sigue ocupada.
                rechazados_en_google = []
                cancelados_en_google = []
                declinados_por_invitado = {}
                organizados_por_el_host = []

                while request is not None:
                    response = request.execute()
                    for item in response.get('items', []):
                        google_event_id = item.get('id')
                        if not google_event_id:
                            continue
                        if item.get('status') == 'cancelled':
                            rechazados_en_google.append(google_event_id)
                            cancelados_en_google.append(google_event_id)
                        elif _host_declino(item):
                            rechazados_en_google.append(google_event_id)
                        else:
                            # El "No" del host manda: si ya rechazó él, da igual
                            # lo que respondiera el invitado.
                            emails = _invitados_que_declinaron(item)
                            if emails:
                                declinados_por_invitado[google_event_id] = emails
                            if _organizo_yo(item):
                                organizados_por_el_host.append(google_event_id)
                        campos = _parse_evento(item)
                        if campos is None:
                            continue
                        _upsert_evento(host, google_event_id, campos)
                        titulos_por_event_id[google_event_id] = campos.get('titulo', '')
                        hay_cambios = True

                    next_sync_token = response.get('nextSyncToken')
                    request = servicio.events().list_next(request, response)

                sync_estado.sync_token = next_sync_token or sync_estado.sync_token
                sync_estado.ultima_sync_utc = django_tz.now()
                sync_estado.estado = GoogleCalendarSyncEstado.ACTIVO
                sync_estado.save(update_fields=['sync_token', 'ultima_sync_utc', 'estado'])

                # Eventos que le han llegado a este host con `events.move` (el
                # botón SOS del CRM): la reserva viene con ellos. Va antes de
                # reconciliar el overbooking para que esa reserva ya cuente
                # como suya.
                _reasignar_reservas_recibidas(host, organizados_por_el_host)

                # Reglas free/busy: reconciliar el flag de overbooking de las
                # reservas tocadas en este sync incremental.
                _reconciliar_overbooking(host, titulos_por_event_id)

                # Un "No" en la invitación es la forma de cancelar de quien no
                # entra a la app: los closers por un lado y los invitados por
                # otro. En el host esto es lo que hace Calendly (verificado en
                # su producto el 20/08/2026); en el invitado vamos más lejos que
                # Calendly —él no lo cancela— por decisión de negocio.
                # El corte por fecha de creación evita repetir el drenaje del
                # histórico; ver `_fecha_corte_cancelacion`.
                _cancelar_reservas_rechazadas(
                    host, rechazados_en_google, declinados_por_invitado,
                    cancelados=cancelados_en_google,
                )

                if hay_cambios:
                    _invalidar_cache_por_host(host)

                _limpiar_aviso(host)
                logger.info("sync_incremental: OK host=%s cambios=%s", host.email, hay_cambios)

            except HttpError as e:
                # 410 Gone: syncToken caducado. 400: syncToken inválido o
                # incompatible con los parámetros (p.ej. tras cambiar
                # singleEvents). En ambos casos la recuperación es un resync
                # completo, que reconstruye la copia local desde cero.
                if e.resp.status in (400, 410):
                    logger.warning(
                        "sync_incremental: syncToken inválido/caducado (HTTP %s) para %s, resync completo",
                        e.resp.status, host.email,
                    )
                    # Salimos del atomic para hacer sync completo sin lock anidado
                    raise _ResyncNecesario()
                _avisar_fallo(host, _marcar_error(sync_estado),
                              "sync_incremental: HttpError %s para %s — %s",
                              e.resp.status, host.email, e)

    except _ResyncNecesario:
        sincronizar_host_completo(host)
    except Exception:
        # Aquí cae el RefreshError (la credencial delegada no se pudo renovar):
        # el atomic ya se deshizo, así que el estado se marca fuera.
        sync_estado = GoogleCalendarSyncEstado.objects.filter(host=host).first()
        previo = _marcar_error(sync_estado) if sync_estado else GoogleCalendarSyncEstado.ERROR
        _avisar_fallo(host, previo, "sync_incremental: error inesperado para %s",
                      host.email, exc_info=True)


class _ResyncNecesario(Exception):
    pass


def registrar_canal_watch(host, webhook_url):
    """
    Registra un canal push con Google Calendar para el host.
    Guarda canal_id, canal_resource_id, canal_expira_utc en GoogleCalendarSyncEstado.
    Fail-soft: loguea y devuelve False si falla.
    """
    try:
        servicio = obtener_servicio_calendar(host.email)
    except (ServiceAccountNoConfiguradaError, EmailFueraDeDominioError) as e:
        logger.error("watch: no se puede obtener servicio para %s — %s", host.email, e)
        return False

    canal_id = str(uuid.uuid4())
    body = {
        'id': canal_id,
        'type': 'web_hook',
        'address': webhook_url,
    }

    try:
        response = servicio.events().watch(calendarId='primary', body=body).execute()
        expira_ms = int(response.get('expiration', 0))
        expira_utc = datetime.fromtimestamp(expira_ms / 1000, tz=timezone.utc) if expira_ms else None

        sync_estado, _ = GoogleCalendarSyncEstado.objects.get_or_create(host=host)
        sync_estado.canal_id = canal_id
        sync_estado.canal_resource_id = response.get('resourceId', '')
        sync_estado.canal_expira_utc = expira_utc
        sync_estado.save(update_fields=['canal_id', 'canal_resource_id', 'canal_expira_utc'])

        logger.info(
            "watch: canal registrado host=%s canal_id=%s expira=%s",
            host.email, canal_id, expira_utc,
        )
        return True

    except HttpError as e:
        logger.error("watch: HttpError %s para %s — %s", e.resp.status, host.email, e)
        return False
    except Exception:
        logger.exception("watch: error inesperado para %s", host.email)
        return False


def detener_canal(host):
    """Detiene el canal watch activo del host. Best-effort; ignora 404."""
    try:
        sync_estado = GoogleCalendarSyncEstado.objects.get(host=host)
    except GoogleCalendarSyncEstado.DoesNotExist:
        return

    if not sync_estado.canal_id or not sync_estado.canal_resource_id:
        return

    try:
        servicio = obtener_servicio_calendar(host.email)
        servicio.channels().stop(body={
            'id': sync_estado.canal_id,
            'resourceId': sync_estado.canal_resource_id,
        }).execute()
        logger.info("watch: canal detenido host=%s canal_id=%s", host.email, sync_estado.canal_id)
    except HttpError as e:
        if e.resp.status not in (404, 410):
            logger.warning("watch: error deteniendo canal para %s (HTTP %s)", host.email, e.resp.status)
    except (ServiceAccountNoConfiguradaError, EmailFueraDeDominioError) as e:
        logger.warning("watch: config/dominio error deteniendo canal para %s — %s", host.email, e)
    except Exception:
        logger.exception("watch: error inesperado deteniendo canal para %s", host.email)

    sync_estado.canal_id = ''
    sync_estado.canal_resource_id = ''
    sync_estado.canal_expira_utc = None
    sync_estado.save(update_fields=['canal_id', 'canal_resource_id', 'canal_expira_utc'])


def renovar_canales_por_expirar(margen_horas=24):
    """
    Renueva los canales watch cuya expiración está dentro del margen indicado.
    Requiere la URL del webhook; se lee de settings.GCAL_WEBHOOK_URL.
    Devuelve (total, exitosos, fallidos_emails).
    """
    webhook_url = getattr(settings, 'GCAL_WEBHOOK_URL', '')
    if not webhook_url:
        logger.warning("renovar_canales: GCAL_WEBHOOK_URL no configurada, omitiendo renovación")
        return 0, 0, []

    limite = django_tz.now() + timedelta(hours=margen_horas, minutes=30)
    por_renovar = list(
        GoogleCalendarSyncEstado.objects.filter(
            canal_expira_utc__lte=limite,
            canal_id__gt='',
        ).select_related('host')
    )

    exitosos = 0
    fallidos_emails = []
    for sync_estado in por_renovar:
        host = sync_estado.host
        detener_canal(host)
        ok = registrar_canal_watch(host, webhook_url)
        if ok:
            exitosos += 1
        else:
            fallidos_emails.append(host.email)

    return len(por_renovar), exitosos, fallidos_emails


def _invalidar_cache_por_host(host):
    """Invalida la cache de slots de todos los event_types del host."""
    from calendario.bookings.services import invalidar_slots_por_host
    invalidar_slots_por_host(host.id)
