"""El modo explícito sustituye las palabras sin alterar el modo antiguo."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase

from calendario.bookings.exceptions import SlotNoDisponibleError
from calendario.bookings.models import Reserva
from calendario.bookings.services import calcular_slots, cancelar_reserva, crear_reserva
from calendario.google_calendar.models import GoogleCalendarEvento
from calendario.google_calendar.sync import _reconciliar_overbooking
from tests.factories import crear_disponibilidad, crear_event_type, crear_host, slot_futuro

PATCH_BUSY = 'calendario.bookings.services._obtener_busy_intervalos_con_fallback'
PATCH_CONFLICTO = 'calendario.bookings.services.hay_conflicto_calendario'


@patch('calendario.google_calendar.sync.sincronizar_host_completo')
@patch('calendario.bookings.services.crear_evento_google')
@patch(PATCH_CONFLICTO, return_value=False)
@patch(PATCH_BUSY, return_value=[])
class DobleReservaTest(TestCase):
    def setUp(self):
        self.host = crear_host(email='doble.reserva@test.com')
        self.et = crear_event_type(self.host, nombre='Sin marcas en el título')
        self.et.permite_doble_reserva = True
        self.et.gcal_palabras_ignorar = 'PALABRA ANTIGUA'
        self.et.save()
        for dia in range(5):
            crear_disponibilidad(self.host, dia=dia)
        self.inicio = slot_futuro()

    def _reservar(self, email, evento=None):
        return crear_reserva(
            event_type=evento or self.et, inicio_utc=self.inicio,
            nombre_invitado='Cliente', email_invitado=email,
        )

    def _copia_google(self, reserva, titulo):
        reserva.google_event_id = f'gcal-doble-{reserva.pk}'
        reserva.save(update_fields=['google_event_id'])
        GoogleCalendarEvento.objects.create(
            host=self.host, google_event_id=reserva.google_event_id, titulo=titulo,
            inicio_utc=reserva.inicio_utc, fin_utc=reserva.fin_utc,
        )

    def test_sin_checkbox_el_modo_por_defecto_es_el_antiguo(self, *_):
        otro = crear_event_type(self.host, nombre='Evento antiguo')
        self.assertFalse(otro.permite_doble_reserva)

    def test_permite_dos_sin_coincidencias_en_el_titulo(self, *_):
        primera = self._reservar('uno@test.com')
        self._copia_google(primera, 'Título que no coincide con ninguna regla')
        self.assertIn(self.inicio, calcular_slots(self.et, self.inicio.date(), self.inicio.date()))
        segunda = self._reservar('dos@test.com')
        self.assertTrue(primera.permite_overbooking)
        self.assertTrue(segunda.permite_overbooking)

    def test_la_tercera_no_se_ofrece_ni_se_puede_confirmar(self, *_):
        self._reservar('uno@test.com')
        self._reservar('dos@test.com')
        self.assertNotIn(self.inicio, calcular_slots(self.et, self.inicio.date(), self.inicio.date()))
        with self.assertRaises(SlotNoDisponibleError):
            self._reservar('tres@test.com')

    def test_cancelar_una_deja_sitio_para_otra(self, *_):
        primera = self._reservar('uno@test.com')
        self._reservar('dos@test.com')
        cancelar_reserva(primera)
        self._reservar('tres@test.com')
        self.assertEqual(Reserva.objects.filter(
            host=self.host, inicio_utc=self.inicio, estado=Reserva.Estado.CONFIRMADA,
        ).count(), 2)

    def test_puede_solapar_una_reserva_anterior_sin_marcas(self, *_):
        antiguo = crear_event_type(self.host, nombre='Tipo anterior')
        primera = self._reservar('uno@test.com', antiguo)
        self._copia_google(primera, 'Reserva anterior sin palabras ni emojis')
        self.assertFalse(primera.permite_overbooking)
        self._reservar('dos@test.com')
        primera.refresh_from_db()
        self.assertFalse(primera.permite_overbooking)
        with self.assertRaises(SlotNoDisponibleError):
            self._reservar('tres@test.com')

    def test_sync_no_cierra_la_reserva_por_cambiar_su_titulo(self, *_):
        primera = self._reservar('uno@test.com')
        self._copia_google(primera, 'Título sin marcas')
        _reconciliar_overbooking(self.host, {primera.google_event_id: 'Otro título'})
        primera.refresh_from_db()
        self.assertTrue(primera.permite_overbooking)

    def test_sync_adapta_una_reserva_anterior_al_activar_la_opcion(self, *_):
        self.et.permite_doble_reserva = False
        self.et.save(update_fields=['permite_doble_reserva'])
        primera = self._reservar('uno@test.com')
        self._copia_google(primera, 'Título sin marcas')
        self.assertFalse(primera.permite_overbooking)
        self.et.permite_doble_reserva = True
        self.et.save(update_fields=['permite_doble_reserva'])
        _reconciliar_overbooking(self.host, {primera.google_event_id: 'Título sin marcas'})
        primera.refresh_from_db()
        self.assertTrue(primera.permite_overbooking)

    def test_sync_recupera_las_reglas_antiguas_al_desactivar(self, *_):
        primera = self._reservar('uno@test.com')
        self._copia_google(primera, 'Título sin marcas')
        self.et.permite_doble_reserva = False
        self.et.save(update_fields=['permite_doble_reserva'])
        _reconciliar_overbooking(self.host, {primera.google_event_id: 'Título sin marcas'})
        primera.refresh_from_db()
        self.assertFalse(primera.permite_overbooking)

    def test_desactivar_recupera_las_reglas_antiguas(self, *_):
        primera = self._reservar('uno@test.com')
        self._copia_google(primera, 'Título sin la palabra')
        self.et.permite_doble_reserva = False
        self.et.save(update_fields=['permite_doble_reserva'])
        self.assertNotIn(self.inicio, calcular_slots(self.et, self.inicio.date(), self.inicio.date()))
        with self.assertRaises(SlotNoDisponibleError):
            self._reservar('dos@test.com')
        GoogleCalendarEvento.objects.filter(google_event_id=primera.google_event_id).update(
            titulo='PALABRA ANTIGUA - título',
        )
        self.assertIn(self.inicio, calcular_slots(self.et, self.inicio.date(), self.inicio.date()))
        self._reservar('dos@test.com')

    def test_modo_nuevo_no_consulta_reglas_ni_ocupados_de_google(self, busy, conflicto, *_):
        busy.return_value = [(self.inicio, self.inicio + timedelta(hours=1))]
        conflicto.return_value = True
        self._reservar('uno@test.com')
        busy.assert_not_called()
        conflicto.assert_not_called()

    def test_modo_antiguo_sigue_comprobando_google(self, busy, conflicto, *_):
        self.et.permite_doble_reserva = False
        self.et.save(update_fields=['permite_doble_reserva'])
        busy.return_value = [(self.inicio, self.inicio + timedelta(hours=1))]
        with self.assertRaises(SlotNoDisponibleError):
            self._reservar('uno@test.com')
        self.assertTrue(busy.called)

    def test_otro_horario_sigue_libre_cuando_se_llena_uno(self, *_):
        self._reservar('uno@test.com')
        self._reservar('dos@test.com')
        otro_inicio = self.inicio + timedelta(hours=1)
        self.assertIn(otro_inicio, calcular_slots(
            self.et, self.inicio.date(), self.inicio.date(),
        ))
