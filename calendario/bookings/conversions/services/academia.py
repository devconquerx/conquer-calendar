"""Registro de las sesiones 1 a 1 en la academia (LMS).

Quien tiene que responder «¿cuántas sesiones dio este profesor en agosto?» es la
academia, no este calendario. Así que cada reserva de un tipo de evento con
`registrar_en_academia` se le envía al LMS.

Qué tipos de evento llevan esa marca es una decisión de negocio, no técnica: la
casilla está en todos y se va marcando lo que interese. En particular no es «lo
que se embebe en la academia» —eso hoy son tres— sino cualquier sesión cuyo
recuento haga falta del otro lado.

Por qué se envía en vez de que la academia lo lea de aquí (que era la otra
opción sobre la mesa y evitaría duplicar el dato): este calendario mueve del
orden de 500 agendas al día y las reservas viejas se acabarán limpiando, porque
si no la tabla no para de crecer. El histórico académico no puede depender de
algo que está previsto borrar. Duplicar es el precio de que sobreviva.

El transporte es el endpoint GraphQL que la academia ya usa para sus conexiones
externas (`/graphql/`, Strawberry, autenticado con `X-API-Key`). Los nombres de
aquí siguen los suyos —inglés, `success`/`created`/`errors` en la respuesta—
porque el contrato vive en su esquema, no en el nuestro; el equivalente más
parecido que ya tienen es `syncBillingOrder`.

Una sola mutación para todo el ciclo de vida —alta, cancelación y
reagendamiento— y del lado del LMS un upsert por `reservationId`:

  * reagendar es cancelar la vieja y crear otra, así que llegan dos mutaciones
    con dos `reservationId` distintos y ninguna se pierde;
  * reintentar un envío que se quedó a medias no duplica la fila;
  * y una sesión cancelada llega como tal en vez de desaparecer, que es lo que
    hace que las métricas no cuenten clases que nunca ocurrieron.
"""
import logging
import time

import requests
from django.conf import settings

from calendario.bookings.models import CancelacionReserva, Reserva

logger = logging.getLogger(__name__)


# El estado se traduce en la frontera en vez de colarle nuestro vocabulario a su
# esquema. En mayúsculas porque en el LMS es un enum de Strawberry
# (`CalendarSessionStatus`) y GraphQL recibe los enums por su NOMBRE, no por su
# valor: con `confirmed` se rechaza la petición entera («Value 'confirmed' does
# not exist in 'CalendarSessionStatus' enum»).
ESTADOS = {
    'confirmada': 'CONFIRMED',
    'cancelada': 'CANCELLED',
}


# El `operationName` que se manda tiene que ser el nombre que lleva la operación
# dentro de la query: si no coinciden, el servidor no ejecuta nada y responde
# «Unknown operation named …». Hay un test que ata los dos.
OPERACION = 'SyncCalendarSession'

MUTATION = '''
mutation SyncCalendarSession($input: SyncCalendarSessionInput!) {
  syncCalendarSession(input: $input) {
    success
    created
    errors
  }
}
'''.strip()


def _uid_alumno(reserva):
    """El `UserProfile.id` del alumno como entero, o None.

    En el LMS `studentLmsId` es `Int`: un string —aunque sean dígitos— o el
    vacío de las reservas que no vienen embebidas tumban la petición entera con
    «Int cannot represent non-integer value». Aquí se guarda como texto porque
    así llega en el token, de modo que se convierte en la frontera. Lo que no sea
    un número no se inventa: viaja null y la academia empareja por el email.
    """
    uid = (reserva.alumno_lms_uid or '').strip()
    return int(uid) if uid.isdigit() else None


def _reagendada(reserva):
    """Si la reserva se canceló porque el invitado la movió a otra hora.

    Reagendar es cancelar la vieja y crear otra, así que para la academia la vieja
    llega como cancelada igual que una que de verdad se anuló. El motivo solo está
    aquí, en `CancelacionReserva`, y la academia lo usa para mostrar en la ficha
    del alumno «Reagendada» en vez de «Cancelada».
    """
    if reserva.estado != Reserva.Estado.CANCELADA:
        return False
    return reserva.cancelaciones.filter(origen=CancelacionReserva.Origen.REAGENDADA).exists()


def _config():
    """URL y clave, o None si la integración no está lista para enviar."""
    if not settings.ACADEMIA_ENABLED:
        return None
    url = (settings.ACADEMIA_GRAPHQL_URL or '').strip()
    api_key = (settings.ACADEMIA_API_KEY or '').strip()
    if not url or not api_key:
        return None
    return url, api_key


def construir_payload(reserva):
    """Los datos de la sesión tal como los recibe la academia.

    Se manda lo acordado y nada más: el profesor, el nombre del evento y cuándo
    fue. Es lo justo para auditar el uso del servicio, que es para lo que se pidió
    esto.

    Lo que NO va, aunque el calendario lo tenga a mano:

      * nombres del profesor y del alumno — la academia ya los tiene registrados,
        y sus datos personales no tienen por qué viajar dos veces;
      * el id del tipo de evento, el teléfono, la zona horaria del alumno, la URL
        del Meet y la hora en que se reservó — nada de eso entra en el recuento;
      * la duración, que se saca restando.

    Cada campo de más es un campo que hay que mantener sincronizado entre dos
    aplicaciones y que alguien acabará usando para algo. Añadir uno el día que
    haga falta cuesta menos que quitarlo cuando ya se usa.

    Nombres en inglés y en snake_case: Strawberry los expone en camelCase, que es
    como están el resto de las mutaciones del LMS (`order_id`, `academy_id`,
    `payment_status`…).
    """
    et = reserva.event_type

    return {
        # Identidad de la sesión. `reservationId` es la clave del upsert, no un
        # dato de negocio: sin él, cada reintento crearía una fila nueva.
        'reservationId': str(reserva.pk),
        'status': ESTADOS.get(reserva.estado, reserva.estado),  # CONFIRMED | CANCELLED
        # A qué academia del LMS pertenece la sesión. Se configura en el tipo de
        # evento porque desde aquí no hay forma de deducirlo: el `school_code`
        # del resto de integraciones sale del funnel o del Lead, y una clase 1 a
        # 1 reservada desde la academia no tiene ninguno de los dos.
        'academyId': et.academia_lms_id if reserva.event_type_id else None,
        # El profesor. Es un usuario del calendario y un Professor en el LMS; el
        # email es lo que tienen en común, vía `Professor.user`.
        'professorEmail': (reserva.host.email or '').strip().lower(),
        # El alumno. `studentLmsId` es su `UserProfile.id`, que viene firmado en
        # el token del iframe; el email queda de respaldo para las reservas que no
        # se hacen embebidas y por tanto nunca lo traen.
        'studentLmsId': _uid_alumno(reserva),
        'studentEmail': (reserva.email_invitado or '').strip().lower(),
        # El nombre del evento.
        'eventTypeName': et.titulo_publico if reserva.event_type_id else '',
        # Cuándo. UTC en ISO-8601, que es como el LMS ya guarda sus horas. El fin
        # va porque de él cuelga el correo de feedback al alumno —a los pocos
        # minutos de terminar—, no por el recuento.
        'startsAt': reserva.inicio_utc.isoformat() if reserva.inicio_utc else None,
        'endsAt': reserva.fin_utc.isoformat() if reserva.fin_utc else None,
        # Si la cancelación fue por reagendar. Va porque la ficha del alumno en la
        # academia separa la clase cancelada de la que solo cambió de hora.
        'rescheduled': _reagendada(reserva),
        # La llave de las páginas públicas de la reserva (`/r/<token>/cancelar/` y
        # `/r/<token>/reagendar/`). Va para que el alumno pueda cancelar o
        # reagendar su próxima clase desde la academia sin buscar el correo.
        'manageToken': str(reserva.confirmacion_token),
    }


def push_sesion(reserva):
    """Envía (o reenvía) la sesión a la academia.

    Manda siempre el estado actual de la reserva, así que sirve igual para el
    alta y para la cancelación: es la misma mutación y del otro lado es el mismo
    upsert.
    """
    enviar_payload(construir_payload(reserva))


def enviar_payload(payload):
    """Manda un payload ya armado.

    Existe aparte de `push_sesion` para el borrado de una reserva: ahí la fila
    desaparece de la base y el payload hay que construirlo antes, así que no hay
    objeto que pasar cuando llega el momento de enviarlo.
    """
    config = _config()
    if config is None:
        logger.info(
            '[Academia] Envío desactivado o sin configurar, se omite la reserva %s',
            payload.get('reservationId'),
        )
        return
    url, api_key = config

    referencia = payload.get('reservationId')

    start = time.time()
    response = requests.post(
        url,
        json={
            'query': MUTATION,
            'variables': {'input': payload},
            'operationName': OPERACION,
        },
        headers={
            'X-API-Key': api_key,
            'Content-Type': 'application/json',
        },
        timeout=settings.ACADEMIA_TIMEOUT_SECONDS,
    )
    elapsed_ms = int((time.time() - start) * 1000)

    if response.status_code != 200:
        logger.error(
            '[Academia] Reserva %s falló (%dms) — status=%d respuesta=%s',
            referencia, elapsed_ms, response.status_code, response.text[:500],
        )
        response.raise_for_status()

    # GraphQL responde 200 aunque la mutación haya fallado: el error va en el
    # cuerpo. Sin este control, un endpoint roto se vería como un envío correcto
    # y la sesión se perdería en silencio, que es justo lo que no puede pasar
    # con el dato del que salen las métricas.
    try:
        cuerpo = response.json()
    except ValueError:
        logger.error(
            '[Academia] Reserva %s: respuesta que no es JSON (%dms) — %s',
            referencia, elapsed_ms, response.text[:500],
        )
        raise

    errores = cuerpo.get('errors')
    if errores:
        logger.error(
            '[Academia] Reserva %s rechazada (%dms) — %s',
            referencia, elapsed_ms, str(errores)[:500],
        )
        raise RuntimeError(f'La academia rechazó la reserva {referencia}: {str(errores)[:200]}')

    datos = (cuerpo.get('data') or {}).get('syncCalendarSession') or {}
    if datos.get('success') is False:
        logger.error(
            '[Academia] Reserva %s no registrada (%dms) — %s',
            referencia, elapsed_ms, str(datos.get('errors'))[:500],
        )
        raise RuntimeError(
            f'La academia no registró la reserva {referencia}: {str(datos.get("errors"))[:200]}'
        )

    # La academia guarda la sesión aunque el profesor o el alumno no pertenezcan
    # a la academia indicada, y lo avisa en `errors` con success=True. No se
    # reintenta —ya está guardada—, pero tiene que verse: casi siempre es un
    # tipo de evento con la academia mal elegida, y eso descuadra el recuento
    # por academia.
    if datos.get('errors'):
        logger.warning(
            '[Academia] Reserva %s registrada con avisos (%dms) — %s',
            referencia, elapsed_ms, str(datos.get('errors'))[:500],
        )
        return

    logger.info(
        '[Academia] Reserva %s registrada como %s (%dms) — %s',
        referencia, payload.get('status'), elapsed_ms, str(datos)[:200],
    )
