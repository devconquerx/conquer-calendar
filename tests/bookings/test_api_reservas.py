import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import Client, SimpleTestCase, override_settings

from calendario.bookings.exceptions import SlotNoDisponibleError


@override_settings(
    BOOKING_API_KEY='clave-exclusiva-de-tests',
)
class BookingAPITests(SimpleTestCase):
    url = '/e/evento-prueba/api/reservar/?tz=America%2FCaracas'

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.datos = {
            'inicio_utc': '2030-01-15T16:00:00Z',
            'nombre': 'Prueba Test',
            'email': 'prueba@example.com',
            'telefono': '+584249007340',
        }
        self.evento = SimpleNamespace(host=SimpleNamespace(timezone='Europe/Madrid'))
        self.reserva = SimpleNamespace(
            pk=42, inicio_utc=datetime(2030, 1, 15, 16, tzinfo=timezone.utc),
        )
        self.consulta = patch('calendario.bookings.views_api.EventType.objects')
        self.objetos = self.consulta.start()
        self.addCleanup(self.consulta.stop)
        self.objetos.select_related.return_value.filter.return_value.first.return_value = self.evento
        self.creacion = patch('calendario.bookings.views_api.crear_reserva', return_value=self.reserva)
        self.crear = self.creacion.start()
        self.addCleanup(self.creacion.stop)
        self.correos = patch('calendario.bookings.views_api._avisar_si_es_nueva')
        self.avisar = self.correos.start()
        self.addCleanup(self.correos.stop)

    def enviar(self, datos=None, clave='clave-exclusiva-de-tests'):
        return self.client.post(
            self.url, data=json.dumps(self.datos if datos is None else datos),
            content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {clave}',
        )

    def test_reserva_sin_cookie_ni_csrf_y_con_zona_de_url(self):
        respuesta = self.enviar()
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()['estado'], 'confirmada')
        self.assertEqual(respuesta.json()['reserva_id'], 42)
        self.assertEqual(self.crear.call_args.kwargs['timezone_invitado'], 'America/Caracas')
        self.avisar.assert_called_once_with(self.reserva)

    def test_rechaza_clave_incorrecta_antes_de_consultar_evento(self):
        self.assertEqual(self.enviar(clave='incorrecta').status_code, 401)
        self.objetos.select_related.assert_not_called()
        self.crear.assert_not_called()

    @override_settings(BOOKING_API_KEY='')
    def test_desactivada_sin_clave(self):
        self.assertEqual(self.enviar().status_code, 503)
        self.crear.assert_not_called()

    def test_exige_evento_publico_activo(self):
        self.objetos.select_related.return_value.filter.return_value.first.return_value = None
        self.assertEqual(self.enviar().status_code, 404)
        filtro = self.objetos.select_related.return_value.filter.call_args.kwargs
        self.assertEqual(filtro['acceso'], 'publico')
        self.assertTrue(filtro['activo'])
        self.crear.assert_not_called()

    def test_rechaza_datos_invalidos(self):
        for cambio in [
            {'email': 'invalido'}, {'telefono': ''}, {'nombre': 'x'},
            {'inicio_utc': '2030-01-15T16:00:00'}, {'tz': 'zona/inexistente'},
            {'campo_inventado': 'valor'},
        ]:
            with self.subTest(cambio=cambio):
                self.assertEqual(self.enviar({**self.datos, **cambio}).status_code, 400)
        self.crear.assert_not_called()

    def test_rechaza_json_que_no_es_objeto(self):
        self.assertEqual(self.enviar([]).status_code, 400)
        self.crear.assert_not_called()

    def test_hueco_ocupado(self):
        self.crear.side_effect = SlotNoDisponibleError()
        respuesta = self.enviar()
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(respuesta.json(), {'estado': 'ocupado'})
        self.avisar.assert_not_called()

    def test_fallo_correo_no_oculta_reserva_creada(self):
        self.avisar.side_effect = RuntimeError('Fallo simulado')
        self.assertEqual(self.enviar().json()['estado'], 'confirmada')
        self.crear.assert_called_once()

    def test_fallo_inesperado_es_json_y_no_afirma_que_no_exista(self):
        self.crear.side_effect = RuntimeError('Fallo simulado')
        respuesta = self.enviar()
        self.assertEqual(respuesta.status_code, 503)
        self.assertEqual(respuesta.json()['codigo'], 'resultado_desconocido')

    def test_get_no_crea_reserva(self):
        respuesta = self.client.get(self.url, HTTP_AUTHORIZATION='Bearer clave-exclusiva-de-tests')
        self.assertEqual(respuesta.status_code, 405)
        self.assertEqual(respuesta.json()['codigo'], 'metodo_no_permitido')
        self.crear.assert_not_called()
