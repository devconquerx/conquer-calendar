import logging
import math
import random
from copy import copy
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.cache import cache
from django.db import connections, transaction
from django.db.models import F, Max, Q, Value
from django.db.models.functions import Replace
from django.utils import timezone

from calendario.availability.models import BloqueHorarioSemanal, BloqueHorarioFecha
from calendario.event_types.models import EventType, EventTypeXHost
from calendario.google_calendar.services import (
    cancelar_evento_google, construir_titulo_evento, crear_evento_google,
    eliminar_evento_google, hay_conflicto_calendario, obtener_busy_intervalos,
    obtener_busy_intervalos_local, titulo_libera_horario,
)
from .bloqueos import buscar_bloqueo
from .exceptions import (
    InvitadoBloqueadoError, LimiteReservasError, ReservaDuplicadaError, SlotNoDisponibleError,
)
from .models import Reserva

logger = logging.getLogger(__name__)


MAX_VENTANA_DIAS = 60
UTC = ZoneInfo('UTC')

# Tope de reservas activas por hora de inicio, tanto con doble reserva explícita
# como con las reglas antiguas por palabras.
MAX_RESERVAS_POR_SLOT = 2


def _intervals_overlap(a_inicio, a_fin, b_inicio, b_fin):
    return a_inicio < b_fin and b_inicio < a_fin


def _obtener_hosts_pool(event_type):
    """
    Hosts activos del pool del event_type que participan en el reparto, ordenados
    por pivot.id ASC.

    Los organizadores con prioridad 0 quedan fuera aquí, que es el único punto por
    el que pasan tanto los slots ofrecidos como la asignación de la reserva: así un
    excluido ni recibe reservas ni aporta sus horas al calendario público (ofrecer
    una hora que solo él cubre daría un slot que después no se puede reservar).

    Si el pool no tiene ninguna fila (evento no-equipo), usa el host dueño del
    evento como fallback. Un pool con filas pero todas en prioridad 0 NO cae al
    fallback: es una exclusión deliberada, y quedarse sin hosts es el resultado
    querido, no un evento personal.
    """
    pivots = list(EventTypeXHost.objects
                  .filter(event_type=event_type, host__is_active=True)
                  .select_related('host')
                  .order_by('id'))
    if pivots:
        return [p.host for p in pivots
                if p.prioridad > EventTypeXHost.PRIORIDAD_EXCLUIDO]
    if event_type.host.is_active:
        return [event_type.host]
    return []


def _obtener_busy_intervalos_con_fallback(host, desde_utc, hasta_utc, palabras_ignorar=None,
                                         sync_activo=None):
    """
    Devuelve intervalos busy del host intentando primero la copia local.
    Fallback a freeBusy en vivo si el host no tiene sync activo (regla #2).

    `palabras_ignorar` (reglas free/busy del tipo de evento) solo se aplica en
    la copia local, que es la que guarda el título del evento. El fallback
    freeBusy en vivo no devuelve títulos, así que no puede filtrar: para hosts
    sin sync activo la regla no aplica (degradación documentada).
    """
    from calendario.google_calendar.models import GoogleCalendarSyncEstado
    if sync_activo is None:
        sync_activo = GoogleCalendarSyncEstado.objects.filter(
            host=host, estado=GoogleCalendarSyncEstado.ACTIVO,
        ).exists()
    if sync_activo:
        return obtener_busy_intervalos_local(host, desde_utc, hasta_utc, palabras_ignorar)
    return obtener_busy_intervalos(host.email, desde_utc, hasta_utc)


def _abiertas_para_event_type(host, reservas, palabras_ignorar, desde_utc, hasta_utc,
                             permite_doble_reserva=False):
    """
    Devuelve `esta_abierta(reserva)`: True si esa reserva NO debe bloquear el
    hueco para el tipo de evento que se está consultando.

    Con doble reserva explícita se ignoran los títulos. El llamante sigue
    aplicando el cupo de dos reservas por hora de inicio.

    Manda el título real del evento en Google Calendar comparado contra
    `palabras_ignorar` (las reglas del tipo consultado), igual que ya se hace con
    los eventos ajenos en `obtener_busy_intervalos_local`. Así una reserva nuestra
    y una reunión de Calendly con el mismo título se tratan igual.

    Respaldo: si la reserva no tiene su evento en la copia local (aún sin
    sincronizar, o el host lo borró en Google) no hay título que comparar y se
    usa `permite_overbooking`, el flag que dejó el sync al crearla.
    """
    if permite_doble_reserva:
        # El modo explícito sustituye por completo las reglas de títulos y abre
        # también las reservas anteriores a la migración, sin modificar sus datos.
        return lambda r: True
    if not reservas:
        return lambda r: False

    from calendario.google_calendar.models import GoogleCalendarEvento

    gids = [r.google_event_id for r in reservas if r.google_event_id]
    titulos = {}
    if gids:
        titulos = dict(
            GoogleCalendarEvento.objects
            .filter(host=host, google_event_id__in=gids)
            .exclude(estado='cancelled')
            .values_list('google_event_id', 'titulo')
        )

    def esta_abierta(reserva):
        if reserva.google_event_id in titulos:
            return titulo_libera_horario(titulos[reserva.google_event_id], palabras_ignorar)
        return reserva.permite_overbooking

    return esta_abierta


def _precargar_hosts(event_type, hosts):
    """Lo que el cálculo de slots necesita de cada host y no depende de las
    fechas —su horario, los bloques semanales y si tiene sync activo—, en cuatro
    queries para todo el pool en vez de cuatro por host.

    Con los 19 organizadores de `1-on-1 | Conquer Languages` cada visita al
    calendario y cada reserva lanzaban cerca de cien queries sueltas
    (FUNNELS-CK/CM/CN/CT/CR/CP/D9/D4). Devuelve {host_id: {...}} con lo mismo
    que resolverían `resolver_horario` y `_obtener_busy_intervalos_con_fallback`.
    """
    from calendario.availability.models import Horario
    from calendario.google_calendar.models import GoogleCalendarSyncEstado

    ids = [h.pk for h in hosts]
    asignados = {
        etxh.host_id: etxh.horario
        for etxh in EventTypeXHost.objects
        .filter(event_type=event_type, host_id__in=ids, horario__isnull=False)
        .select_related('horario')
    }
    defaults = {}
    for horario in Horario.objects.filter(host_id__in=ids, es_default=True):
        defaults.setdefault(horario.host_id, horario)  # el primero, como `.first()`
    horarios = {hid: asignados.get(hid) or defaults.get(hid) for hid in ids}

    bloques = defaultdict(list)
    for b in BloqueHorarioSemanal.objects.filter(
        horario_id__in={h.pk for h in horarios.values() if h}
    ):
        bloques[b.horario_id].append(b)

    activos = set(
        GoogleCalendarSyncEstado.objects
        .filter(host_id__in=ids, estado=GoogleCalendarSyncEstado.ACTIVO)
        .values_list('host_id', flat=True)
    )
    return {
        hid: {
            'horario': horario,
            'bloques': bloques[horario.pk] if horario else [],
            'sync_activo': hid in activos,
        }
        for hid, horario in horarios.items()
    }


def _calcular_slots_para_host(event_type, host, fecha_desde, fecha_hasta, busy_override=None,
                              precarga=None):
    """
    Devuelve lista de inicio_utc aware-UTC disponibles para un host concreto.
    fecha_desde / fecha_hasta: date naive (interpretadas en TZ del host).
    Clamp servidor: fecha_hasta = min(fecha_hasta, fecha_desde + MAX_VENTANA_DIAS).
    busy_override: si se pasa, usa esta lista de (inicio, fin) en vez de la caché local/API.
    precarga: lo de este host en `_precargar_hosts`; sin ella se consulta aquí.
    """
    tz_host = ZoneInfo(host.timezone)
    duracion = event_type.duracion_minutos
    incremento = event_type.incremento_inicio_minutos
    buffer_antes = event_type.buffer_antes_minutos
    buffer_despues = event_type.buffer_despues_minutos
    aviso = event_type.aviso_minimo_minutos

    fecha_hasta = min(fecha_hasta, fecha_desde + timedelta(days=MAX_VENTANA_DIAS))
    if fecha_hasta < fecha_desde:
        return []

    ahora_utc = timezone.now()
    minimo = ahora_utc + timedelta(minutes=aviso)

    # La ventana reservable la decide `ventana_reservas`, el mismo sitio que usan
    # las vistas públicas para pintar el calendario: así el día que se puede
    # pinchar es exactamente el día que tiene horas. Los dos modos son
    # excluyentes —con rango de fechas fijo el rolling `aviso_maximo_dias` no
    # pinta nada— y el corte es siempre por DÍA COMPLETO, no al minuto: con 3
    # días rodantes, el día hoy+3 aparece entero desde sus 00:00, en vez de irse
    # destapando hora a hora conforme avanza el reloj.
    hoy_local = ahora_utc.astimezone(tz_host).date()
    ventana_desde, ventana_hasta = event_type.ventana_reservas(hoy_local)
    fecha_desde = max(fecha_desde, ventana_desde)
    fecha_hasta = min(fecha_hasta, ventana_hasta)
    if fecha_hasta < fecha_desde:
        return []

    # De qué horario salen las horas: el que este tipo de evento tenga asignado
    # a este organizador, y si no tiene ninguno el que la persona marcó como
    # default. Un solo camino —antes había dos, el global y el del etxh, con
    # reglas de precedencia distintas para cada uno.
    horario = precarga['horario'] if precarga else resolver_horario(event_type, host)
    if horario is None:
        return []

    bloques_por_dia = defaultdict(list)
    bloques = precarga['bloques'] if precarga else BloqueHorarioSemanal.objects.filter(horario=horario)
    for b in bloques:
        bloques_por_dia[b.dia_semana].append(b)

    # Overrides por fecha: si una fecha tiene bloques específicos, estos
    # sobrescriben el horario semanal de ese día (igual que Calendly). Una fila
    # sin horas cierra el día entero, por mucho que la acompañen otras franjas.
    overrides_por_fecha = defaultdict(list)
    fechas_cerradas = set()
    for b in BloqueHorarioFecha.objects.filter(
        horario=horario, fecha__range=(fecha_desde, fecha_hasta)
    ):
        if b.hora_inicio and b.hora_fin:
            overrides_por_fecha[b.fecha].append(b)
        else:
            fechas_cerradas.add(b.fecha)
    for fecha_cerrada in fechas_cerradas:
        overrides_por_fecha[fecha_cerrada] = []

    desde_utc = datetime.combine(fecha_desde, datetime.min.time()).replace(tzinfo=tz_host).astimezone(UTC)
    hasta_utc = datetime.combine(fecha_hasta + timedelta(days=1), datetime.min.time()).replace(tzinfo=tz_host).astimezone(UTC)

    palabras_ignorar = event_type.gcal_palabras_ignorar_lista

    reservas = list(
        Reserva.objects.filter(
            host=host, estado=Reserva.Estado.CONFIRMADA,
            inicio_utc__lt=hasta_utc + timedelta(hours=24),
            fin_utc__gt=desde_utc - timedelta(hours=24),
        ).select_related('event_type').order_by('inicio_utc')
    )

    # Reglas free/busy (estilo Calendly): una reserva "abierta" no bloquea el
    # slot, así entran varias reservas encima.
    #
    # Quién decide si está abierta son las palabras de ESTE `event_type` —el que
    # el invitado tiene delante— contra el título que el evento tiene en Google
    # Calendar. NO las palabras del tipo con el que se creó la reserva. Es como
    # funciona Calendly: las reglas viven en el tipo que se está reservando y se
    # evalúan contra el título de lo que ya hay en la agenda, venga de donde
    # venga (un evento personal, una reunión de Calendly o una reserva nuestra).
    #
    # Antes se miraba `permite_overbooking`, que el sync calcula con las palabras
    # del tipo DE LA RESERVA. Eso hacía que una reserva creada desde un tipo sin
    # reglas bloqueara para todos los demás tipos, aunque su título matcheara las
    # palabras de ellos: los eventos de Calendly liberaban el hueco y los nuestros
    # no. El flag se sigue usando como respaldo para las reservas cuyo evento aún
    # no está en la copia local (sin título no hay nada que comparar).
    #
    # El tope MAX_RESERVAS_POR_SLOT cierra el horario solo: mientras las abiertas
    # que arrancan a esa hora no lleguen al tope no bloquean; al alcanzarlo vuelven
    # a bloquear como una reserva normal. Se agrupan por hora de inicio, igual que
    # la restricción de unicidad (host + inicio_utc), y solo cuentan las confirmadas
    # — el queryset de arriba ya excluye las canceladas, así que cancelar una deja
    # hueco para otra sin tocar Google Calendar.
    #
    # Ojo: al llegar al tope NO se puede apagar `permite_overbooking`, porque dos
    # reservas exclusivas en el mismo slot violarían esa restricción. Por eso el
    # tope se aplica aquí, en el cálculo, y no en la BD.
    esta_abierta = _abiertas_para_event_type(
        host, reservas, palabras_ignorar,
        desde_utc - timedelta(hours=24), hasta_utc + timedelta(hours=24),
        permite_doble_reserva=event_type.permite_doble_reserva,
    )
    abiertas_por_inicio = Counter(
        r.inicio_utc for r in reservas if esta_abierta(r)
    )
    reservas = [
        r for r in reservas
        if not esta_abierta(r)
        or abiertas_por_inicio[r.inicio_utc] >= MAX_RESERVAS_POR_SLOT
    ]

    # Los eventos externos de GCal bloquean solo su tiempo real, sin buffer.
    # El buffer solo aplica alrededor de reservas confirmadas (igual que Calendly).
    if event_type.permite_doble_reserva:
        # Sin comparación de títulos ni dependencia de la sincronización de
        # Google. El cupo de nuestras reservas sigue aplicándose arriba.
        busy_intervalos = []
    elif busy_override is not None:
        busy_intervalos = list(busy_override)
    else:
        busy_intervalos = list(_obtener_busy_intervalos_con_fallback(
            host, desde_utc, hasta_utc, palabras_ignorar,
            sync_activo=precarga['sync_activo'] if precarga else None,
        ))

    slots = []
    step = timedelta(minutes=incremento)
    fecha_actual = fecha_desde
    while fecha_actual <= fecha_hasta:
        if fecha_actual in overrides_por_fecha:
            bloques_del_dia = overrides_por_fecha[fecha_actual]
        else:
            bloques_del_dia = bloques_por_dia[fecha_actual.weekday()]
        for bloque in bloques_del_dia:
            block_start = datetime.combine(fecha_actual, bloque.hora_inicio).replace(tzinfo=tz_host)
            cursor_local = block_start
            fin_local = datetime.combine(fecha_actual, bloque.hora_fin).replace(tzinfo=tz_host)
            while cursor_local + timedelta(minutes=duracion) <= fin_local:
                slot_utc = cursor_local.astimezone(UTC)
                slot_fin_utc = slot_utc + timedelta(minutes=duracion)
                # Filtro DST: si el offset cambia dentro del slot, descartar.
                if slot_utc.utcoffset() != slot_fin_utc.utcoffset():
                    cursor_local += step
                    continue
                if slot_utc < minimo:
                    cursor_local += step
                    continue
                new_blocked_inicio = slot_utc - timedelta(minutes=buffer_antes)
                new_blocked_fin = slot_fin_utc + timedelta(minutes=buffer_despues)
                conflict = False
                next_cursor = cursor_local + step
                for r in reservas:
                    r_blocked_inicio = r.inicio_utc - timedelta(minutes=r.event_type.buffer_antes_minutos)
                    r_blocked_fin = r.fin_utc + timedelta(minutes=r.event_type.buffer_despues_minutos)
                    if r_blocked_inicio >= new_blocked_fin:
                        break  # reservas ordenadas; las siguientes son aún más tardías.
                    if _intervals_overlap(new_blocked_inicio, new_blocked_fin, r_blocked_inicio, r_blocked_fin):
                        conflict = True
                        jump = r_blocked_fin.astimezone(tz_host) + timedelta(minutes=buffer_antes)
                        if jump > next_cursor:
                            next_cursor = jump
                        break
                if not conflict:
                    for busy_inicio, busy_fin in busy_intervalos:
                        if busy_inicio >= new_blocked_fin:
                            break  # intervalos ordenados; los siguientes son aún más tardíos.
                        if _intervals_overlap(new_blocked_inicio, new_blocked_fin, busy_inicio, busy_fin):
                            conflict = True
                            jump = busy_fin.astimezone(tz_host) + timedelta(minutes=buffer_antes)
                            if jump > next_cursor:
                                next_cursor = jump
                            break
                if not conflict:
                    slots.append(slot_utc)
                # Grid estricto: si saltamos por un conflicto, re-alineamos al
                # siguiente punto de la cuadrícula (block_start + n * step).
                elapsed_secs = (next_cursor - block_start).total_seconds()
                step_secs = incremento * 60
                n = math.ceil(elapsed_secs / step_secs)
                snapped = block_start + timedelta(seconds=int(n * step_secs))
                cursor_local = max(next_cursor, snapped)
        fecha_actual += timedelta(days=1)

    return slots


def _slots_lote_threadsafe(event_type, hosts, fecha_desde, fecha_hasta, precarga):
    """Slots de un lote de organizadores, calculados en un mismo hilo.

    Cada hilo abre su propia conexión a la BD y aquí se cierra una sola vez, al
    acabar el lote. Antes se cerraba tras cada organizador, así que cada uno
    abría una conexión nueva contra la Postgres gestionada (con su TLS), y eso
    se llevaba más tiempo que las propias consultas: medido en producción con
    las 25 personas de `1-on-1 | Conquer Languages`, 2,3 s el cálculo entero
    frente a ~0,5 s con una conexión por hilo. Ese cálculo es lo que tardaba
    en aparecer el calendario cuando la caché de 45 s había caducado.
    """
    try:
        slots = []
        for host in hosts:
            slots.extend(_calcular_slots_para_host(event_type, host, fecha_desde, fecha_hasta,
                                                   precarga=precarga[host.pk]))
        return slots
    finally:
        # Cerrarla al terminar para no agotar el pool del backend.
        connections.close_all()


def resolver_horario(event_type, host):
    """
    El horario que manda para este par evento/organizador.

    Sin nada asignado en el `EventTypeXHost` se usa el default de la persona,
    que es como se comportaba todo antes de que existieran los horarios con
    nombre. Devuelve `None` si la persona no tiene ni default, en cuyo caso no
    hay horas que ofrecer.
    """
    from calendario.availability.models import Horario

    etxh = (
        EventTypeXHost.objects
        .filter(event_type=event_type, host=host)
        .select_related('horario')
        .first()
    )
    if etxh and etxh.horario_id:
        return etxh.horario
    return Horario.objects.filter(host=host, es_default=True).first()


# Tope de hilos al calcular slots. Cada hilo abre su PROPIA conexión a la BD, así
# que este número es, en la práctica, cuántas conexiones se lleva UNA sola visita
# al calendario.
#
# Antes era `len(hosts)`, sin tope, y por ahí se cayó el calendario público
# (FUNNELS-AM): el pool de `1-on-1 | Conquer Languages` tiene 19 organizadores y
# la Postgres gestionada admite 50 conexiones, 3 de ellas reservadas al
# superusuario. Tres visitas simultáneas —o dos durante un despliegue azul/verde,
# que levanta el doble de workers— agotaban las 47 restantes y Postgres empezaba
# a rechazar con "remaining connection slots are reserved".
#
# Presupuesto con 4: 6 workers de gunicorn (los 3 de cada color) × (1 propia + 4
# de hilos) + 4 de Celery + beat ≈ 35 de 47. Si se cambia el plan de la BD o el
# número de workers, este es el número que hay que rehacer.
_MAX_HILOS_SLOTS = 4


def calcular_slots(event_type, fecha_desde, fecha_hasta):
    """
    Devuelve la unión de slots disponibles entre todos los hosts del pool del event_type.
    Las llamadas freeBusy son IO-bound; las paralelizamos por host.
    """
    if (event_type.ampliar_disponibilidad and event_type.rango_tipo == EventType.RANGO_ROLLING
            and not hasattr(event_type, '_ampliacion_disponibilidad_aplica')):
        # La decisión es compartida por todos los organizadores de esta consulta.
        # La copia evita dejar una decisión caducada en una instancia reutilizada.
        consulta = copy(event_type)
        consulta._ampliacion_disponibilidad_aplica = debe_ampliar_disponibilidad(event_type)
        event_type = consulta
    hosts = _obtener_hosts_pool(event_type)
    if not hosts:
        return []
    slots_set = set()
    if len(hosts) == 1:
        slots_set.update(
            _calcular_slots_para_host(event_type, hosts[0], fecha_desde, fecha_hasta)
        )
    else:
        precarga = _precargar_hosts(event_type, hosts)
        n_hilos = min(len(hosts), _MAX_HILOS_SLOTS)
        # Un lote por hilo, repartidos en rueda para que salgan parejos.
        lotes = [hosts[i::n_hilos] for i in range(n_hilos)]
        with ThreadPoolExecutor(max_workers=n_hilos) as pool:
            futuros = [
                pool.submit(_slots_lote_threadsafe, event_type, lote, fecha_desde, fecha_hasta,
                            precarga)
                for lote in lotes
            ]
            for f in futuros:
                slots_set.update(f.result())
    slots = _quitar_dias_bloqueados(event_type, sorted(slots_set))
    return _quitar_dias_llenos(event_type, slots)


_SLOTS_TTL = 45


def debe_ampliar_disponibilidad(event_type, usar_cache=True):
    """Evalúa solo el rango normal. Nunca encadena ampliaciones ni guarda días nuevos."""
    if not event_type.ampliar_disponibilidad or event_type.rango_tipo != EventType.RANGO_ROLLING:
        return False
    if hasattr(event_type, '_ampliacion_disponibilidad_aplica'):
        return event_type._ampliacion_disponibilidad_aplica

    # La decisión usa la zona del creador y es igual para todos los visitantes.
    zona = ZoneInfo(event_type.host.timezone)
    hoy = timezone.now().astimezone(zona).date()
    gen = cache.get(f'slots_gen:{event_type.pk}', default=0)
    clave = (
        f'ampliacion:{event_type.pk}:{gen}:{hoy}:'
        f'{event_type.aviso_maximo_dias}:{event_type.ampliacion_umbral_slots}:'
        f'{event_type.ampliacion_dias}'
    )
    if usar_cache:
        decision = cache.get(clave)
        if decision is not None:
            return decision

    base = copy(event_type)
    base.ampliar_disponibilidad = False
    ultimo = hoy + timedelta(days=base.aviso_maximo_dias)
    desde = hoy
    slots = set()
    # El cálculo por organizador limita cada consulta a 60 días. Los tramos
    # permiten contar todo el rango configurado sin alterar ese límite.
    while desde <= ultimo:
        hasta = min(ultimo, desde + timedelta(days=MAX_VENTANA_DIAS))
        slots.update(
            slot for slot in calcular_slots(base, desde, hasta)
            if hoy <= slot.astimezone(zona).date() <= ultimo
        )
        if len(slots) > event_type.ampliacion_umbral_slots:
            decision = False
            break
        desde = hasta + timedelta(days=1)
    else:
        decision = True
    if usar_cache:
        cache.set(clave, decision, timeout=_SLOTS_TTL)
    return decision


def invalidar_slots(event_type_id):
    key_gen = f'slots_gen:{event_type_id}'
    try:
        cache.incr(key_gen)
    except ValueError:
        cache.set(key_gen, 1, timeout=None)


def invalidar_slots_por_host(host_id):
    # El host bloquea slots tanto en los event_types donde es dueño directo
    # (eventos personales, sin fila en EventTypeXHost) como en aquellos donde
    # participa en el pool de round-robin. Hay que invalidar ambos: si solo
    # miráramos EventTypeXHost, los eventos personales nunca refrescarían su
    # caché tras un cambio en Google Calendar.
    et_ids = set(
        EventTypeXHost.objects
        .filter(host_id=host_id)
        .values_list('event_type_id', flat=True)
    )
    et_ids.update(
        EventType.objects
        .filter(host_id=host_id)
        .values_list('id', flat=True)
    )
    for et_id in et_ids:
        invalidar_slots(et_id)


def calcular_slots_cacheado(event_type, fecha_desde, fecha_hasta):
    key_gen = f'slots_gen:{event_type.pk}'
    gen = cache.get(key_gen, default=0)
    key = f'slots:{event_type.pk}:{gen}:{fecha_desde.isoformat()}:{fecha_hasta.isoformat()}'
    cached = cache.get(key)
    if cached is not None:
        return [datetime.fromisoformat(s) for s in cached]
    slots = calcular_slots(event_type, fecha_desde, fecha_hasta)
    cache.set(key, [s.isoformat() for s in slots], timeout=_SLOTS_TTL)
    return slots


def _candidatos_para_slot(event_type, inicio_utc):
    """
    Hosts del pool que tienen inicio_utc disponible (dentro de su disponibilidad
    semanal y sin colisión con sus reservas, respetando buffers).
    Orden: pivot.id ASC.
    """
    hosts = _obtener_hosts_pool(event_type)
    if not hosts:
        return []
    precarga = _precargar_hosts(event_type, hosts)
    candidatos = []
    for host in hosts:
        fecha_local = inicio_utc.astimezone(ZoneInfo(host.timezone)).date()
        slots_host = _calcular_slots_para_host(event_type, host, fecha_local, fecha_local,
                                               precarga=precarga[host.pk])
        if inicio_utc in slots_host:
            candidatos.append(host)
    return candidatos


# Centinela para quien todavía no ha recibido ninguna reserva de este tipo: se
# comporta como "hace una eternidad que no le toca", así que entra el primero.
_NUNCA_LE_TOCO = datetime.min.replace(tzinfo=UTC)


def _seleccionar_host_round_robin(event_type, candidatos):
    """
    Selecciona el host al que se le asigna la reserva, por este orden:

      1. Mayor `prioridad` en el pool (3 manda sobre 1).
      2. Quien lleve más tiempo sin que le asignen una reserva de este tipo.
      3. Azar entre los que sigan empatados.

    El criterio 2 es el de Calendly en su modo "maximize for availability", que es
    el que replicamos: se ofrecen las horas de todo el pool y, a igualdad de
    prioridad, "the one who hasn't had a recent meeting will be booked".

    Antes aquí se contaban las reservas confirmadas de cada uno y ganaba el que
    menos llevaba, pero era un contador ACUMULADO desde el origen de los tiempos,
    y eso se descompensa solo: quien entra nuevo al pool arranca en cero y acapara
    todo hasta alcanzar al resto, mientras que el veterano con más historial se
    queda sin reservas durante semanas. Pasó de verdad —un
    organizador con 117 reservas acumuladas se quedó a cero de agenda futura en
    cuanto entró al pool un compañero con 28—, y no hay forma de arreglarlo desde
    el panel: la única salida era subirle la prioridad, que descompensa al revés.
    Calendly, que sí cuenta reuniones en su otro modo, necesita para sostenerlo
    dos frenos que aquí no existían: nadie puede adelantarse más de tres, y el
    contador se pone a cero para todos al tocar el pool.

    La recencia no acumula estado: recibes una y pasas al final de la cola. Un
    host nuevo no arrastra ventaja (entra sin fecha, se lleva una y rota), y el
    veterano no arrastra castigo. Lo que sí queda como decisión explícita es la
    `prioridad`: si alguien tiene que recibir más que el resto, se le sube, y eso
    manda sobre el turno.

    Manda la fecha en que se ASIGNÓ la reserva, no la de la reunión: el reparto
    ocurre al reservar, así que es la que dice a quién le tocó por última vez.
    Solo cuentan las confirmadas —si al host le cancelan, vuelve a la cola.

    Los excluidos (prioridad 0) no llegan aquí: `_obtener_hosts_pool` ya los quitó
    aguas arriba, así que ningún candidato puede tener prioridad 0.
    Pre-condición: len(candidatos) >= 1.
    """
    if len(candidatos) == 1:
        return candidatos[0]
    host_ids = [h.id for h in candidatos]
    ultimas = {
        row['host_id']: row['ultima']
        for row in (Reserva.objects
                    .filter(event_type=event_type,
                            estado=Reserva.Estado.CONFIRMADA,
                            host_id__in=host_ids)
                    .values('host_id')
                    .annotate(ultima=Max('fecha_creacion')))
    }
    # Un host sin fila en el pool (evento personal que llegase aquí) cae a la
    # prioridad por defecto y no se cuela delante de nadie.
    prioridades = dict(
        EventTypeXHost.objects
        .filter(event_type=event_type, host_id__in=host_ids)
        .values_list('host_id', 'prioridad')
    )

    def _clave(h):
        prioridad = prioridades.get(h.id, EventTypeXHost.PRIORIDAD_DEFECTO)
        return (-prioridad, ultimas.get(h.id) or _NUNCA_LE_TOCO)

    claves = [(_clave(h), h) for h in candidatos]
    mejor = min(clave for clave, _ in claves)
    return random.choice([h for clave, h in claves if clave == mejor])


# Campos de tracking que la Reserva guarda como snapshot (del tracking de la
# Prellamada). Mismos nombres que el payload del CRM schedule / Supabase.
RESERVA_TRACKING_FIELDS = (
    'journey_id', 'event_id', 'setter', 'utm_source', 'utm_campaign', 'utm_medium',
    'utm_term', 'utm_content', 'utm_idcampaign', 'utm_adsetid', 'utm_adid',
    'utm_form_variant', 'url',
)


# Tope de cada columna de texto, leído del propio modelo para que no se quede
# desfasado si alguien cambia un max_length. Mismo mecanismo que
# `_FIELD_MAX_LENGTHS` en leads/views.py.
_MAX_LENGTHS = {
    f.name: f.max_length
    for f in Reserva._meta.get_fields()
    if getattr(f, 'max_length', None)
}


def _recortar_a_columnas(**kwargs):
    """Recorta al tope de su columna cualquier texto que vaya a la Reserva.

    Antes esto solo cubría el tracking, y por eso el mismo fallo volvió por otra
    puerta (FUNNELS-67): alguien escribió 185 caracteres en la casilla del
    nombre —un mensaje, no un nombre— contra el varchar(150) de
    `nombre_invitado`, y la reserva se cayó con un 500 después de haber elegido
    hora. Quedaban igual de desnudos `email_invitado` (254), `telefono_invitado`
    (50) y `timezone_invitado` (100).

    Se aplica al `create()` entero en vez de a una lista de campos: así cubre
    también el que alguien añada mañana. `notas` es TextField y no tiene tope,
    así que no se toca.
    """
    for clave, valor in list(kwargs.items()):
        tope = _MAX_LENGTHS.get(clave)
        if tope and isinstance(valor, str) and len(valor) > tope:
            kwargs[clave] = valor[:tope]
    return kwargs


def _tracking_kwargs(tracking):
    """Extrae los campos de tracking de un dict (p.ej. Prellamada.tracking) a los
    kwargs del modelo Reserva. Devuelve '' para los que falten.

    Recorta al tope de cada columna. El tracking es un dato de marketing: si no
    cabe, se guarda lo que quepa, pero NUNCA puede tumbar la reserva. Pasaba de
    verdad (FUNNELS-67): el funnel viejo metía en el link de /agenda/ un
    parámetro `url` con la landing entera dentro —con su ttclid de TikTok, ~280
    caracteres— y la URL se pasaba de los 1.500 de `Reserva.url`. Postgres
    rechazaba el INSERT y el visitante se comía un 500 después de haber elegido
    hora. Lo que importa para atribuir (utm_*, journey_id) va al principio de la
    URL, así que sobrevive al recorte.
    """
    tr = tracking if isinstance(tracking, dict) else {}
    kwargs = {}
    for f in RESERVA_TRACKING_FIELDS:
        valor = tr.get(f) or ''
        if not isinstance(valor, str):
            valor = str(valor)
        tope = _MAX_LENGTHS.get(f)
        kwargs[f] = valor[:tope] if tope else valor
    return kwargs


# Separadores que la gente (y los forms de las landings) mete dentro del número:
# "+34 679 123-456", "(+57) 300 123 4567"… Se quitan antes de comparar, tanto del
# teléfono que llega como del que hay guardado (vía REPLACE en SQL).
_TEL_SEPARADORES = (' ', '-', '(', ')', '.', '\u00a0')

# Cuántos dígitos finales tienen que coincidir para dar dos teléfonos por iguales.
# Comparar el sufijo y no la cadena entera hace que "+34679123456", "0034679123456"
# y "679123456" sean el mismo número. Con 9 dígitos el sufijo ya es prácticamente
# único dentro de un país y no colisiona entre países (un móvil español y uno
# mexicano no comparten los últimos 9).
TEL_DIGITOS_COMPARAR = 9


def _sufijo_telefono(valor):
    """Sufijo comparable de un teléfono: sus últimos dígitos, sin prefijo ni
    separadores. Devuelve '' si no hay dígitos suficientes para comparar sin
    riesgo (extensiones, basura en el campo)."""
    digitos = ''.join(c for c in (valor or '') if c.isdigit())
    digitos = digitos.lstrip('0')  # 0034…/0424… → el 0 de marcación no cuenta
    if len(digitos) < 7:
        return ''
    return digitos[-TEL_DIGITOS_COMPARAR:]


def _annotate_telefono_normalizado(qs):
    """Anota el teléfono guardado sin separadores, para poder comparar sufijos
    en SQL (y no traerse todas las reservas futuras a memoria)."""
    expr = 'telefono_invitado'
    for sep in _TEL_SEPARADORES:
        expr = Replace(expr, Value(sep), Value(''))
    return qs.annotate(telefono_norm=expr)


def buscar_reserva_duplicada(event_type, email_invitado, telefono_invitado=''):
    """Reserva futura confirmada de este event_type hecha por el mismo invitado,
    entendiendo "el mismo" como mismo email O mismo teléfono. Devuelve None si no
    hay ninguna. La más próxima en el tiempo es la que se devuelve.
    """
    email_norm = (email_invitado or '').strip().lower()
    tel_sufijo = _sufijo_telefono(telefono_invitado)
    if not email_norm and not tel_sufijo:
        return None

    coincide = Q()
    if email_norm:
        coincide |= Q(email_invitado__iexact=email_norm)
    if tel_sufijo:
        coincide |= Q(telefono_norm__endswith=tel_sufijo)

    qs = Reserva.objects.select_related('host', 'event_type').filter(
        event_type=event_type,
        estado=Reserva.Estado.CONFIRMADA,
        fin_utc__gt=timezone.now(),
    )
    return _annotate_telefono_normalizado(qs).filter(coincide).order_by('inicio_utc').first()


def buscar_reserva_identica(event_type, inicio_utc, email_invitado, telefono_invitado=''):
    """La misma persona pidiendo exactamente el mismo hueco del mismo tipo.

    A diferencia de `buscar_reserva_duplicada`, que busca "otra reserva futura
    de este invitado" para ofrecerle cambiarla, esto busca la reserva que ya ES
    la que está pidiendo: mismo tipo, mismo `inicio_utc`, mismo invitado. Dos
    peticiones así no son dos reservas, son la misma pedida dos veces.

    "El mismo invitado" es el mismo criterio de siempre —mismo email O mismo
    teléfono—, para no tener dos definiciones de la misma persona conviviendo en
    el mismo flujo. Dos alumnos que comparten teléfono cuentan como uno: es la
    regla que se pidió, y se resuelve poniendo cada uno el suyo.
    """
    email_norm = (email_invitado or '').strip().lower()
    tel_sufijo = _sufijo_telefono(telefono_invitado)
    if not email_norm and not tel_sufijo:
        return None

    coincide = Q()
    if email_norm:
        coincide |= Q(email_invitado__iexact=email_norm)
    if tel_sufijo:
        coincide |= Q(telefono_norm__endswith=tel_sufijo)

    qs = Reserva.objects.select_related('host', 'event_type').filter(
        event_type=event_type,
        inicio_utc=inicio_utc,
        estado=Reserva.Estado.CONFIRMADA,
    )
    return _annotate_telefono_normalizado(qs).filter(coincide).order_by('fecha_creacion').first()


def mismo_invitado(reserva, email_invitado, telefono_invitado=''):
    """¿La reserva es de este invitado? Mismo criterio que buscar_reserva_duplicada
    (email O teléfono), para validar el reemplazo de un duplicado detectado por
    teléfono aunque el email que escribió ahora sea otro."""
    email_norm = (email_invitado or '').strip().lower()
    if email_norm and (reserva.email_invitado or '').strip().lower() == email_norm:
        return True
    tel_sufijo = _sufijo_telefono(telefono_invitado)
    return bool(tel_sufijo) and _sufijo_telefono(reserva.telefono_invitado) == tel_sufijo


def _excede_limite(fechas, nueva, maximo, dias):
    """¿Añadir una cita el día `nueva` deja alguna ventana de `dias` días con más
    de `maximo` citas?

    Solo importan las ventanas que contienen `nueva`, y basta con mirar las que
    empiezan justo en una cita: cualquier otra se puede correr a la derecha hasta
    la primera cita que contiene sin perder ninguna.
    """
    puntos = sorted([*fechas, nueva])
    ancho = timedelta(days=dias)
    for inicio in puntos:
        if inicio > nueva:
            break
        if inicio + ancho <= nueva:
            continue
        if sum(1 for p in puntos if inicio <= p < inicio + ancho) > maximo:
            return True
    return False


def _cancelaciones_tardias(horas):
    """Subconsulta con las reservas que el propio invitado canceló —desde su
    enlace, reagendando o rechazando en Google— con menos de `horas` de
    antelación. Las que cancela el host, el panel o un comando no cuentan: no
    es él quien deja la plaza."""
    from .models import CancelacionReserva
    return CancelacionReserva.objects.filter(
        origen__in=[
            CancelacionReserva.Origen.PUBLICA,
            CancelacionReserva.Origen.REAGENDADA,
            CancelacionReserva.Origen.RECHAZO_INVITADO,
        ],
        creada_en__gt=F('reserva__inicio_utc') - timedelta(hours=horas),
    ).values('reserva_id')


def cancelar_ahora_es_tardio(event_type, reserva):
    """¿Si el invitado cancelara `reserva` ahora, seguiría contando para su
    tope? (ver `EventType.limite_cancelacion_horas`)"""
    horas = event_type.limite_cancelacion_horas
    return bool(horas) and timezone.now() > reserva.inicio_utc - timedelta(hours=horas)


def _zona_de_invitado(timezone_invitado, zona_respaldo):
    """La zona del invitado, o `zona_respaldo` si no la tenemos o no es válida:
    el mismo criterio con el que se le enseñan las reservas."""
    try:
        return ZoneInfo(timezone_invitado or zona_respaldo)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(zona_respaldo)


def _fechas_para_limite(event_type, email_invitado, telefono_invitado, desde, excluir_pk=None,
                        con_tardias=True):
    """Fechas de las citas del invitado que cuentan para su tope: confirmadas,
    del mismo tipo de evento y desde el día `desde`. «El mismo invitado» es mismo
    email O mismo teléfono, como el duplicado. Devuelve None si no hay con qué
    identificarle.

    Cada cita lleva la fecha que vio el invitado al reservarla, en su zona. Con
    la del dueño del evento, una clase del 5 a las 18:00 en Toronto pasaba a ser
    del 6 para un dueño en Madrid, y el aviso le hablaba de un día que no era.

    Con `limite_cancelacion_horas` también cuentan las que él mismo canceló a
    última hora: si no, cancelar una hora antes le devolvía la plaza y podía
    reservar otra al momento, saltándose la política de «clase cancelada con
    menos de 24 h, clase perdida». `con_tardias=False` las deja fuera."""
    email_norm = (email_invitado or '').strip().lower()
    tel_sufijo = _sufijo_telefono(telefono_invitado)
    if not email_norm and not tel_sufijo:
        return None

    coincide = Q()
    if email_norm:
        coincide |= Q(email_invitado__iexact=email_norm)
    if tel_sufijo:
        coincide |= Q(telefono_norm__endswith=tel_sufijo)
    cuentan = Q(estado=Reserva.Estado.CONFIRMADA)
    if con_tardias and event_type.limite_cancelacion_horas:
        cuentan |= Q(
            estado=Reserva.Estado.CANCELADA,
            pk__in=_cancelaciones_tardias(event_type.limite_cancelacion_horas),
        )
    # Un día de margen porque cada cita va en su zona: el corte fino es el de abajo.
    qs = Reserva.objects.filter(
        cuentan,
        event_type=event_type,
        inicio_utc__gte=datetime.combine(desde - timedelta(days=1), datetime.min.time(), tzinfo=UTC),
    )
    if excluir_pk:
        qs = qs.exclude(pk=excluir_pk)
    filas = _annotate_telefono_normalizado(qs).filter(coincide).values_list(
        'inicio_utc', 'timezone_invitado', 'host__timezone',
    )
    fechas = [
        inicio.astimezone(_zona_de_invitado(zona, zona_host)).date()
        for inicio, zona, zona_host in filas
    ]
    return [f for f in fechas if f >= desde]


def _primer_dia_libre(fechas, hoy, maximo, dias):
    """Primer día desde hoy en el que sí cabría otra cita, o None.

    Las citas futuras pueden cerrar huecos por delante, así que se busca día a
    día; si en un año largo no aparece ninguno, no se da fecha.
    """
    tope = max(fechas + [hoy]) + timedelta(days=dias)
    dia = hoy
    while dia <= tope:
        if not _excede_limite(fechas, dia, maximo, dias):
            return dia
        dia += timedelta(days=1)
    return None


def comprobar_limite_reservas(event_type, inicio_utc, email_invitado,
                              telefono_invitado='', excluir_pk=None, timezone_invitado=''):
    """Lanza LimiteReservasError si esta cita supera el tope del tipo de evento.

    El tope es «`limite_reservas` cada `limite_reservas_dias` días» por invitado
    (mismo email O mismo teléfono, como el duplicado), en ventana móvil y por la
    fecha de la cita en la zona del invitado: con 1 cada 30 días, quien tuvo cita
    el 10/09 puede volver a tenerla el 10/10. Cuentan las confirmadas, pasadas o
    futuras; las canceladas no, salvo las que el invitado canceló a última hora
    (ver `_fechas_para_limite`).

    `excluir_pk` deja fuera una reserva que está a punto de sustituirse (el
    modal de duplicado), para no contarla dos veces. `timezone_invitado` es la
    zona desde la que reserva; sin ella se usa la del dueño del evento.
    """
    if not event_type.tiene_limite_reservas:
        return

    maximo = event_type.limite_reservas
    dias = event_type.limite_reservas_dias
    tz = _zona_de_invitado(timezone_invitado, event_type.host.timezone)
    hoy = timezone.now().astimezone(tz).date()
    nueva = inicio_utc.astimezone(tz).date()
    # Lo que empezó antes de hoy - días ya no cabe en ninguna ventana que
    # contenga hoy o un día posterior.
    desde = min(hoy, nueva) - timedelta(days=dias)
    fechas = _fechas_para_limite(event_type, email_invitado, telefono_invitado,
                                 desde, excluir_pk=excluir_pk)
    if fechas is None or not _excede_limite(fechas, nueva, maximo, dias):
        return
    raise LimiteReservasError(event_type, _primer_dia_libre(fechas, hoy, maximo, dias))


def aviso_limite_reservas(event_type, email_invitado, telefono_invitado='', timezone_invitado=''):
    """Lo que hay que contarle al invitado antes de que elija hora, o None.

    Solo sirve cuando ya se sabe quién es antes del formulario, o sea con el
    token de la academia. Sin esto el alumno que ya tenía su llamada elegía día,
    rellenaba el formulario y se encontraba con el tope al final.

    Avisa cuando hoy ya no cabe otra cita. Devuelve la cita que la tapa —la
    próxima si la hay; si no, la última— y desde cuándo podrá agendar otra
    (None si no se encontró ningún día). `cancelada` dice si esa cita es una
    que canceló a última hora y por eso sigue contando.

    «La próxima» es la que aún no ha terminado, no la que tiene fecha de hoy o
    posterior: una clase que ya se dio esta mañana no está «agendada», y es la
    misma que el modal de duplicado le ofrecería cambiar.
    """
    if not event_type.tiene_limite_reservas:
        return None
    maximo = event_type.limite_reservas
    dias = event_type.limite_reservas_dias
    tz = _zona_de_invitado(timezone_invitado, event_type.host.timezone)
    hoy = timezone.now().astimezone(tz).date()
    fechas = _fechas_para_limite(event_type, email_invitado, telefono_invitado,
                                 hoy - timedelta(days=dias))
    if not fechas or not _excede_limite(fechas, hoy, maximo, dias):
        return None
    # Solo una confirmada se puede cambiar de día: una cancelada que sigue
    # contando no es una cita que tenga, aunque su fecha esté por delante.
    proxima = buscar_reserva_duplicada(event_type, email_invitado, telefono_invitado)
    if proxima:
        cita = proxima.inicio_utc.astimezone(
            _zona_de_invitado(proxima.timezone_invitado, proxima.host.timezone)
        ).date()
        cancelada = False
    else:
        cita = max(fechas)
        confirmadas = fechas
        if event_type.limite_cancelacion_horas:
            confirmadas = _fechas_para_limite(event_type, email_invitado, telefono_invitado,
                                              hoy - timedelta(days=dias), con_tardias=False)
        cancelada = cita not in confirmadas
    return {
        'cita': cita,
        'cita_futura': bool(proxima),
        'cancelada': cancelada,
        'desde': _primer_dia_libre(fechas, hoy, maximo, dias),
    }


def _fechas_reservas_evento(event_type, desde, hasta, tz):
    """Fechas (en `tz`) de las reservas confirmadas del tipo de evento entre los
    días `desde` y `hasta`, ambos incluidos. Una fecha por reserva, repetidas."""
    qs = Reserva.objects.filter(
        event_type=event_type,
        estado=Reserva.Estado.CONFIRMADA,
        inicio_utc__gte=datetime.combine(desde, datetime.min.time(), tzinfo=tz),
        inicio_utc__lt=datetime.combine(hasta + timedelta(days=1), datetime.min.time(), tzinfo=tz),
    )
    return [i.astimezone(tz).date() for i in qs.values_list('inicio_utc', flat=True)]


def dias_llenos_evento(event_type, dias):
    """De los días `dias` (fechas en la zona del host), los que ya no admiten
    otra reserva por el tope del tipo de evento.

    El tope es «`limite_evento` cada `limite_evento_dias` días» sumando todas
    las reservas confirmadas del tipo, de cualquier invitado y cualquier
    organizador, en ventana móvil por la fecha de la cita: la misma cuenta que
    el límite por invitado (`_excede_limite`). Con 2 cada 1 día, un día con dos
    reservas queda lleno; con 5 cada 7, cuenta cualquier semana que lo contenga,
    también las que acaban en reservas futuras.
    """
    dias = set(dias)
    if not event_type.tiene_limite_evento or not dias:
        return set()
    maximo = event_type.limite_evento
    ancho = event_type.limite_evento_dias
    tz = ZoneInfo(event_type.host.timezone)
    # Una reserva a `ancho` días o más de todos los pedidos no comparte ventana
    # con ninguno.
    fechas = _fechas_reservas_evento(
        event_type, min(dias) - timedelta(days=ancho), max(dias) + timedelta(days=ancho), tz,
    )
    return {d for d in dias if _excede_limite(fechas, d, maximo, ancho)}


def _quitar_dias_llenos(event_type, slots):
    """Quita los slots de los días que ya alcanzaron el tope del evento."""
    if not event_type.tiene_limite_evento or not slots:
        return slots
    tz = ZoneInfo(event_type.host.timezone)
    llenos = dias_llenos_evento(event_type, {s.astimezone(tz).date() for s in slots})
    return [s for s in slots if s.astimezone(tz).date() not in llenos]


def _dia_del_evento(event_type, inicio_utc):
    """La fecha de `inicio_utc` en la zona del dueño del evento, que es en la
    que se leen los días bloqueados y el límite de reservas del evento."""
    return inicio_utc.astimezone(ZoneInfo(event_type.host.timezone)).date()


def _quitar_dias_bloqueados(event_type, slots):
    """Quita los slots de los días que el evento tiene bloqueados.

    Va sobre la unión de todo el pool, después de los horarios: un día bloqueado
    no se ofrece aunque algún organizador tenga horas libres.
    """
    bloqueados = event_type.dias_bloqueados
    if not bloqueados or not slots:
        return slots
    return [s for s in slots if _dia_del_evento(event_type, s) not in bloqueados]


def _comprobar_bloqueo(email_invitado, telefono_invitado=''):
    bloqueo = buscar_bloqueo(email_invitado, telefono_invitado)
    if bloqueo is not None:
        raise InvitadoBloqueadoError(bloqueo, email_invitado, telefono_invitado)


def crear_reserva(event_type, inicio_utc, nombre_invitado, email_invitado,
                  telefono_invitado='', notas='', timezone_invitado='', tracking=None,
                  alumno_lms_uid='', es_reagendamiento=False, meta_directo=None):
    """
    Crea una reserva eligiendo automáticamente un host del pool (round-robin
    least-loaded). Lock sobre la fila EventType para serializar concurrentes
    del mismo event_type. Lanza SlotNoDisponibleError si no hay candidato.

    Es idempotente para un mismo hueco: si esa persona ya tiene ese slot de ese
    tipo, se devuelve la reserva existente en vez de crear otra. La reserva que
    vuelve lleva `reutilizada` (True si ya existía), para que quien llame no
    reenvíe los correos de confirmación por una reserva que ya estaba hecha.

    `tracking` (dict, opcional): journey_id/event_id/UTMs a guardar como snapshot
    en la reserva (lo pasa el flujo del funnel desde Prellamada.tracking).

    `alumno_lms_uid` (str, opcional): identificador del alumno en la academia,
    del token que el LMS firmó para el iframe. Solo lo traen las reservas hechas
    desde dentro de la academia; es con lo que ella empareja después la sesión
    con su alumno.

    Lanza InvitadoBloqueadoError si el email, su dominio o el teléfono están
    bloqueados en el admin (ver `bloqueos.py`).
    """
    _comprobar_bloqueo(email_invitado, telefono_invitado)
    with transaction.atomic():
        et = EventType.objects.select_for_update().get(pk=event_type.pk)
        if not et.activo:
            raise SlotNoDisponibleError("El evento no está disponible.")

        # Idempotencia. Pedir dos veces el mismo hueco es pedirlo una vez: se
        # devuelve la reserva que ya existe en lugar de crear otra o de sacar el
        # modal de duplicado. Hace falta porque el POST tarda un par de segundos
        # (el evento de Google y los correos van dentro del request) y en esa
        # ventana caben dos envíos —un segundo click, un F5, el reintento de una
        # red móvil—. El que llegaba tarde encontraba la reserva que la propia
        # persona acababa de hacer y le decía "ya tienes una reserva", y si
        # aceptaba el cartel se cancelaba la buena para crear otra con OTRO host,
        # que es lo que los profesores veían como una cita doble.
        #
        # Va antes del check de duplicado y fuera del `if unico_por_invitado`: en
        # un tipo sin esa casilla no había ninguna barrera y quedaban las dos
        # reservas vivas de verdad.
        identica = buscar_reserva_identica(et, inicio_utc, email_invitado, telefono_invitado)
        if identica:
            logger.info(
                "crear_reserva: reenvío del mismo hueco (et=%s inicio=%s email=%s), "
                "se devuelve la reserva %s en vez de crear otra.",
                et.pk, inicio_utc, email_invitado, identica.pk,
            )
            identica.reutilizada = True
            return identica

        if et.unico_por_invitado:
            existente = buscar_reserva_duplicada(et, email_invitado, telefono_invitado)
            if existente:
                # El modal de duplicado ofrece cambiar la reserva vieja por esta.
                # Si ni cambiándola cabe en el límite, no tiene sentido ofrecerlo:
                # aceptaría para chocar después con la página de máximo alcanzado.
                # Y si cambiarla ya es cancelarla tarde, la vieja seguirá
                # contando después: no se descuenta.
                comprobar_limite_reservas(
                    et, inicio_utc, email_invitado, telefono_invitado,
                    excluir_pk=None if cancelar_ahora_es_tardio(et, existente) else existente.pk,
                    timezone_invitado=timezone_invitado,
                )
                raise ReservaDuplicadaError(existente)

        comprobar_limite_reservas(et, inicio_utc, email_invitado, telefono_invitado,
                                  timezone_invitado=timezone_invitado)

        # Tope del evento entero. Los días llenos ya no se ofrecen, pero el
        # calendario se pintó antes y otra persona pudo llevarse el último hueco
        # entre medias; el lock de arriba serializa esta cuenta con su reserva.
        # Al reagendar la vieja ya está cancelada, así que no ocupa cupo.
        dia = _dia_del_evento(et, inicio_utc)
        if dias_llenos_evento(et, [dia]):
            raise SlotNoDisponibleError("Ese slot ya no está disponible.")

        # Un día bloqueado ya no se ofrece, pero la página pudo pintarse antes
        # de bloquearlo, o el POST llegar a mano con una hora de ese día.
        if dia in et.dias_bloqueados:
            raise SlotNoDisponibleError("Ese slot ya no está disponible.")

        if et.ampliar_disponibilidad and et.rango_tipo == EventType.RANGO_ROLLING:
            # Confirmar no puede depender de una decisión cacheada de la página.
            et._ampliacion_disponibilidad_aplica = debe_ampliar_disponibilidad(et, usar_cache=False)
        candidatos = _candidatos_para_slot(et, inicio_utc)
        if not candidatos:
            raise SlotNoDisponibleError("Ese slot ya no está disponible.")

        host_elegido = _seleccionar_host_round_robin(et, candidatos)
        fin_utc = inicio_utc + timedelta(minutes=et.duracion_minutos)
        # Serializa la comprobación del cupo entre tipos distintos que comparten
        # organizador; el bloqueo del tipo de evento por sí solo no los coordina.
        type(host_elegido).objects.select_for_update().get(pk=host_elegido.pk)

        # El modo explícito no consulta títulos. En el modo antiguo, la reserva
        # nace abierta solo si su título en Google contiene alguna palabra de las
        # reglas. La app no añade palabras al título por su cuenta.
        nombre_invitado = nombre_invitado.strip()
        abierta = et.permite_doble_reserva or titulo_libera_horario(
            construir_titulo_evento(et, nombre_invitado, host_elegido),
            et.gcal_palabras_ignorar_lista,
        )

        # Si el host ya tiene algo a esa hora, la nueva reserva solo entra encima
        # cuando las reglas de ESTE tipo de evento liberan lo que hay — el mismo
        # criterio con el que se ofreció el slot. Si no lo liberan, es que el hueco
        # se ocupó entre medias: se rechaza aquí en vez de dejar que reviente la
        # restricción de unicidad. Y cuando sí conviven, es la reserva nueva la
        # que renuncia a la exclusividad, porque esa restricción solo admite una
        # reserva con `permite_overbooking=False` por (host, inicio_utc).
        existentes = list(
            Reserva.objects.filter(
                host=host_elegido,
                inicio_utc=inicio_utc,
                estado=Reserva.Estado.CONFIRMADA,
            ).select_related('event_type')
        )
        if existentes:
            libera = _abiertas_para_event_type(
                host_elegido, existentes, et.gcal_palabras_ignorar_lista,
                inicio_utc, fin_utc,
                permite_doble_reserva=et.permite_doble_reserva,
            )
            if (len(existentes) >= MAX_RESERVAS_POR_SLOT
                    or not all(libera(r) for r in existentes)):
                raise SlotNoDisponibleError("Ese slot ya no está disponible.")
            abierta = True

        if not et.permite_doble_reserva and hay_conflicto_calendario(
            host_elegido.email, inicio_utc, fin_utc, et.gcal_palabras_ignorar_lista,
        ):
            raise SlotNoDisponibleError("Ese slot ya no está disponible.")

        reserva = Reserva.objects.create(**_recortar_a_columnas(
            event_type=et,
            host=host_elegido,
            inicio_utc=inicio_utc,
            fin_utc=fin_utc,
            nombre_invitado=nombre_invitado,
            email_invitado=email_invitado,
            telefono_invitado=telefono_invitado.strip(),
            notas=notas.strip(),
            timezone_invitado=timezone_invitado,
            permite_overbooking=abierta,
            alumno_lms_uid=alumno_lms_uid or '',
            es_reagendamiento=es_reagendamiento,
            meta_directo=meta_directo,
            visitor_ip=tracking.get('visitor_ip') if isinstance(tracking, dict) else None,
            marketing_permitido=tracking.get('marketing_permitido') if isinstance(tracking, dict) else None,
            **_tracking_kwargs(tracking),
        ))
        et_id = et.pk
        transaction.on_commit(lambda: invalidar_slots(et_id))
        transaction.on_commit(lambda: crear_evento_google(reserva.pk))
        # Conversiones server-side (Meta CAPI/TikTok/Google Ads/AC/Respond.io/CRM)
        # vía Celery. La reserva ya quedó creada; si Celery/Redis falla, no
        # bloquea ni rompe el booking.
        reserva.tags.add('browser_done')
        transaction.on_commit(lambda: _dispatch_schedule_conversions(reserva.pk))
        # Recién creada: quien llame sabe que le toca mandar los correos. Lo
        # contrario lo marca la rama de idempotencia de arriba.
        reserva.reutilizada = False
        return reserva


def _dispatch_schedule_conversions(reserva_id):
    """Encola las tareas de conversión de la reserva (best-effort)."""
    try:
        from .tasks import dispatch_schedule_tasks
        dispatch_schedule_tasks(reserva_id)
    except Exception:
        logger.exception("No se pudieron encolar las tareas de conversión de la reserva %s", reserva_id)


def reemplazar_reserva(reserva_vieja_pk, event_type, inicio_utc, nombre_invitado,
                       email_invitado, telefono_invitado='', notas='', timezone_invitado='',
                       tracking=None):
    """
    Cancela la reserva vieja y crea una nueva, en una sola transacción atómica.
    Saltea el check de duplicado de crear_reserva porque, al cancelar primero,
    la búsqueda de "reserva futura confirmada con el mismo email" ya no
    encuentra la vieja.

    Reagendar a última hora es cancelar a última hora: la vieja, ya cancelada,
    sigue contando para el límite de reservas, y si la nueva no cabe salta
    LimiteReservasError y la transacción deshace también la cancelación. El
    invitado conserva su cita original.

    `tracking` (dict, opcional): tracking a guardar en la reserva nueva. Sin él
    se hereda el de la vieja (página pública: el reagendamiento no genera un
    recorrido nuevo). El funnel sí lo pasa, porque su reserva de reemplazo nace
    del mismo recorrido que la original y lleva su schedule_event_id vivo, que
    es contra el que deduplican el píxel y el CAPI.
    """
    # Antes de tocar la vieja: si no, quedaría cancelada —con su aviso a la
    # academia y a Google— para una nueva que nunca se va a crear.
    _comprobar_bloqueo(email_invitado, telefono_invitado)
    with transaction.atomic():
        try:
            vieja = Reserva.objects.select_for_update().get(pk=reserva_vieja_pk)
        except Reserva.DoesNotExist:
            vieja = None

        if vieja and vieja.estado == Reserva.Estado.CONFIRMADA:
            from .models import CancelacionReserva
            vieja.estado = Reserva.Estado.CANCELADA
            vieja.save(update_fields=['estado', 'fecha_actualizacion'])
            # Reagendar también es cancelar: sin esta fila, la reserva vieja
            # aparecería como cancelada sin que nadie sepa por qué, que es justo
            # lo que hace preguntar "¿quién canceló esto?".
            CancelacionReserva.objects.create(
                reserva=vieja,
                origen=CancelacionReserva.Origen.REAGENDADA,
                detalle=f'movida a {inicio_utc:%Y-%m-%d %H:%M} UTC',
                correo_enviado=bool(vieja.google_event_id),
            )
            vieja_et_id = vieja.event_type_id
            transaction.on_commit(lambda: invalidar_slots(vieja_et_id))
            # Reagendar es, para la academia, cancelar una sesión y crear otra:
            # llegan dos mutaciones con dos `reservationId` distintos. Sin esta, la
            # hora vieja se quedaría allí como confirmada y el profesor
            # aparecería con dos clases donde solo dio una.
            _avisar_academia_cancelacion(vieja)
            if vieja.google_event_id:
                vieja_pk = vieja.pk
                transaction.on_commit(lambda: cancelar_evento_google(vieja_pk))

        # crear_reserva ahora no detecta duplicado porque la vieja está cancelada.
        # El reagendamiento conserva el tracking de la reserva original.
        if tracking is not None:
            tracking_previo = tracking
        else:
            tracking_previo = {f: getattr(vieja, f, '') for f in RESERVA_TRACKING_FIELDS} if vieja else None
            if vieja:
                tracking_previo['marketing_permitido'] = vieja.marketing_permitido
        return crear_reserva(
            event_type=event_type,
            inicio_utc=inicio_utc,
            nombre_invitado=nombre_invitado,
            email_invitado=email_invitado,
            telefono_invitado=telefono_invitado,
            notas=notas,
            timezone_invitado=timezone_invitado,
            tracking=tracking_previo,
            es_reagendamiento=vieja is not None,
            meta_directo='' if vieja and vieja.meta_directo is not None else None,
            # Al reagendar sigue siendo el mismo alumno: a esta vista se llega
            # por el enlace del correo, sin token del LMS, así que el uid solo
            # puede venir de la reserva original.
            alumno_lms_uid=vieja.alumno_lms_uid if vieja else '',
        )


def cancelar_reserva(reserva, origen=None, usuario=None, detalle='', avisar_invitado=True):
    """
    Cancela una reserva idempotente. Si ya está cancelada, no hace nada.
    También cancela el evento en Google Calendar.

    `origen`, `usuario` y `detalle` quedan guardados en `CancelacionReserva`
    para poder responder después a "¿quién canceló esto y desde dónde?". Los
    closers no entran a la app, así que cuando una reserva suya desaparece esa
    es la única forma de darles una respuesta que no sea "lo hizo el sistema".

    `avisar_invitado=False` cancela sin que Google mande el correo (patch con
    sendUpdates='none'). Sirve para poner al día reservas viejas sin escribir a
    gente por citas que ya nadie esperaba.
    """
    from .models import CancelacionReserva

    if reserva.estado == Reserva.Estado.CANCELADA:
        return reserva
    with transaction.atomic():
        reserva.estado = Reserva.Estado.CANCELADA
        reserva.save(update_fields=['estado', 'fecha_actualizacion'])
        CancelacionReserva.objects.create(
            reserva=reserva,
            origen=origen or CancelacionReserva.Origen.DESCONOCIDO,
            usuario=usuario if (usuario and usuario.is_authenticated) else None,
            detalle=detalle[:255],
            correo_enviado=bool(avisar_invitado and reserva.google_event_id),
        )
        et_id = reserva.event_type_id
        transaction.on_commit(lambda: invalidar_slots(et_id))
        _avisar_academia_cancelacion(reserva)
        if reserva.google_event_id:
            transaction.on_commit(
                lambda: cancelar_evento_google(reserva.pk, avisar_invitado=avisar_invitado)
            )
    return reserva


def _avisar_academia_cancelacion(reserva):
    """Le cuenta a la academia que esta sesión ya no se va a dar.

    Best-effort y después del commit, como el resto de integraciones: que el LMS
    esté caído no puede impedir cancelar una clase.
    """
    et = reserva.event_type
    if not (et and et.registrar_en_academia):
        return
    reserva_pk = reserva.pk

    def _encolar():
        try:
            from .tasks import process_academia_cancelacion
            process_academia_cancelacion.delay(reserva_pk)
        except Exception:
            logger.exception(
                'No se pudo avisar a la academia de la cancelación de la reserva %s',
                reserva_pk,
            )

    transaction.on_commit(_encolar)


def eliminar_reserva(reserva):
    """
    Elimina la reserva de la BD y borra el evento de Google Calendar si existe.
    """
    google_event_id = reserva.google_event_id
    host_email = reserva.host.email
    # El payload se arma ANTES de borrar: después no queda fila que consultar y
    # la academia se quedaría con la sesión como confirmada. Se le manda como
    # cancelada, que para sus métricas es lo mismo que no haberse dado.
    payload_academia = _payload_academia_borrado(reserva)
    with transaction.atomic():
        reserva.delete()
        if payload_academia is not None:
            transaction.on_commit(lambda: _avisar_academia_borrado(payload_academia))
        if google_event_id:
            transaction.on_commit(
                lambda: _eliminar_google_event_directo(google_event_id, host_email)
            )


def _payload_academia_borrado(reserva):
    """Los datos que la academia necesita para dar por cancelada una reserva que
    está a punto de desaparecer de aquí. None si ese evento no va a la academia."""
    et = reserva.event_type
    if not (et and et.registrar_en_academia):
        return None
    try:
        from .conversions.services.academia import ESTADOS, construir_payload
        payload = construir_payload(reserva)
        payload['status'] = ESTADOS['cancelada']
        return payload
    except Exception:
        logger.exception(
            'No se pudo preparar el aviso a la academia del borrado de la reserva %s',
            reserva.pk,
        )
        return None


def _avisar_academia_borrado(payload):
    try:
        from .tasks import process_academia_borrado
        process_academia_borrado.delay(payload)
    except Exception:
        logger.exception(
            'No se pudo avisar a la academia del borrado de la reserva %s',
            payload.get('reservationId'),
        )


def _eliminar_google_event_directo(google_event_id, host_email):
    """Elimina un evento de Google Calendar dado su ID directamente (sin objeto Reserva)."""
    import logging
    logger = logging.getLogger(__name__)
    try:
        from calendario.google_calendar.services import obtener_servicio_calendar
        servicio = obtener_servicio_calendar(host_email)
        servicio.events().delete(calendarId='primary', eventId=google_event_id, sendUpdates='all').execute()
        logger.info("eliminar_reserva: evento Google %s eliminado (host=%s)", google_event_id, host_email)
    except Exception:
        logger.exception("eliminar_reserva: error borrando evento Google %s (host=%s)", google_event_id, host_email)
