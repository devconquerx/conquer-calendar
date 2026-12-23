"""Reserva JSON para integraciones servidor a servidor, sin sesión de navegador."""
import json
import logging
from datetime import timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.http import JsonResponse
from django.utils.crypto import constant_time_compare
from django.utils.dateparse import parse_datetime
from django.utils.decorators import method_decorator
from django.utils.timezone import is_naive
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from calendario.event_types.models import EventType
from .exceptions import (
    InvitadoBloqueadoError, LimiteReservasError, ReservaDuplicadaError,
    SlotNoDisponibleError,
)
from .forms import BookingForm
from .services import crear_reserva
from .views_public import _avisar_si_es_nueva

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class BookingAPIView(View):
    http_method_names = ['post', 'options']

    def dispatch(self, request, *args, **kwargs):
        clave = settings.BOOKING_API_KEY
        cabecera = request.headers.get('Authorization', '')
        if not clave:
            return self.error('servicio_no_disponible', 'Integración no configurada.', 503)
        if not constant_time_compare(cabecera, f'Bearer {clave}'):
            return self.error('no_autorizado', 'Credencial no válida.', 401)
        try:
            respuesta = super().dispatch(request, *args, **kwargs)
        except Exception:
            # Una caída tras guardar no prueba que la reserva no exista.
            logger.exception('Error en la API de reservas')
            respuesta = self.error(
                'resultado_desconocido',
                'No se pudo confirmar el resultado. No afirmes que la reserva ha fallado.',
                503,
            )
        respuesta['Cache-Control'] = 'no-store'
        return respuesta

    @staticmethod
    def error(codigo, mensaje, status, **extra):
        respuesta = JsonResponse({
            'estado': 'error', 'codigo': codigo, 'mensaje': mensaje, **extra,
        }, status=status)
        respuesta['Cache-Control'] = 'no-store'
        return respuesta

    def http_method_not_allowed(self, request, *args, **kwargs):
        respuesta = self.error('metodo_no_permitido', 'Utiliza POST.', 405)
        respuesta['Allow'] = 'POST, OPTIONS'
        return respuesta

    def options(self, request, *args, **kwargs):
        return JsonResponse({'metodos': ['POST']})

    def post(self, request, slug_equipo):
        evento = EventType.objects.select_related('host').filter(
            slug_equipo=slug_equipo, activo=True, host__is_active=True,
            acceso=EventType.ACCESO_PUBLICO,
        ).first()
        if evento is None:
            return self.error('evento_no_disponible', 'Evento público no disponible.', 404)
        if request.content_type != 'application/json':
            return self.error('formato_no_valido', 'Utiliza application/json.', 415)
        if len(request.body) > 16384:
            return self.error('cuerpo_demasiado_grande', 'La petición supera el tamaño permitido.', 413)
        try:
            datos = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            return self.error('json_no_valido', 'El cuerpo no es un JSON válido.', 400)
        if not isinstance(datos, dict) or any(not isinstance(v, str) for v in datos.values()):
            return self.error('datos_no_validos', 'Envía un objeto JSON con valores de texto.', 400)
        permitidos = {'inicio_utc', 'nombre', 'email', 'telefono', 'tz', 'notas', 'url', 'setter'}
        if set(datos) - permitidos:
            return self.error('campos_desconocidos', 'Hay campos no admitidos en la petición.', 400)
        zona = datos.get('tz') or request.GET.get('tz') or evento.host.timezone
        try:
            ZoneInfo(zona)
        except (ZoneInfoNotFoundError, ValueError):
            return self.error('zona_no_valida', 'La zona horaria IANA no es válida.', 400)
        form = BookingForm({
            'inicio_utc': datos.get('inicio_utc', ''),
            'nombre_invitado': datos.get('nombre', ''),
            'email_invitado': datos.get('email', ''),
            'telefono_invitado': datos.get('telefono', ''),
            'notas': datos.get('notas', ''),
            'url': datos.get('url', ''),
            'setter': datos.get('setter', ''),
        })
        if not form.is_valid():
            nombres = {
                'nombre_invitado': 'nombre', 'email_invitado': 'email',
                'telefono_invitado': 'telefono',
            }
            errores = {nombres.get(k, k): list(v) for k, v in form.errors.items()}
            return self.error('datos_no_validos', 'Revisa los campos indicados.', 400, errores=errores)
        # No aceptar horas sin desplazamiento: DateTimeField les asignaría la TZ del servidor.
        inicio = parse_datetime(datos['inicio_utc'])
        if inicio is None or is_naive(inicio):
            return self.error('datos_no_validos', 'inicio_utc debe incluir Z o un desplazamiento horario.', 400)
        limpio = form.cleaned_data
        try:
            reserva = crear_reserva(
                event_type=evento, inicio_utc=limpio['inicio_utc'],
                nombre_invitado=limpio['nombre_invitado'],
                email_invitado=limpio['email_invitado'],
                telefono_invitado=limpio['telefono_invitado'],
                notas=limpio['notas'], timezone_invitado=zona,
                tracking={'url': limpio['url'], 'setter': limpio['setter']},
            )
        except SlotNoDisponibleError:
            return JsonResponse({'estado': 'ocupado'}, status=409)
        except ReservaDuplicadaError:
            return self.error('reserva_existente', 'El invitado ya tiene otra reserva.', 409)
        except LimiteReservasError:
            return self.error('limite_alcanzado', 'Se ha alcanzado el límite de reservas.', 409)
        except InvitadoBloqueadoError:
            return self.error('reserva_no_permitida', 'No se permite realizar esta reserva.', 403)
        try:
            _avisar_si_es_nueva(reserva)
        except Exception:
            # La reserva ya existe: un fallo de correo no debe provocar otra cita.
            logger.exception('No se pudieron procesar los correos de la reserva %s', reserva.pk)
        return JsonResponse({
            'estado': 'confirmada',
            'inicio_utc': reserva.inicio_utc.astimezone(timezone.utc).isoformat(),
            'reserva_id': reserva.pk,
        })
