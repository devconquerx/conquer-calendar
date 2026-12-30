"""Una sola ampliación según los horarios visibles del rango normal."""
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from calendario.availability.models import BloqueHorarioSemanal
from calendario.bookings import services
from calendario.bookings.exceptions import SlotNoDisponibleError
from calendario.event_types.models import EventType, EventTypeXHost
from tests.factories import crear_disponibilidad, crear_event_type, crear_host

HOY = date(2027, 3, 8)
AHORA = datetime.combine(HOY, time(8), tzinfo=timezone.utc)
CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


class _DatetimeFijo(datetime):
    @classmethod
    def now(cls, tz=None):
        return AHORA.astimezone(tz) if tz else AHORA


@override_settings(CACHES=CACHE)
@patch('django.utils.timezone.now', return_value=AHORA)
@patch('calendario.bookings.services._obtener_busy_intervalos_con_fallback', return_value=[])
@patch('calendario.bookings.services.hay_conflicto_calendario', return_value=False)
@patch('calendario.bookings.services.crear_evento_google')
class AmpliacionDisponibilidadTest(TestCase):
    def setUp(self):
        cache.clear()
        self.host = crear_host(email='ampliacion@test.com')
        self.host.timezone = 'UTC'
        self.host.save(update_fields=['timezone'])
        BloqueHorarioSemanal.objects.filter(horario__host=self.host).delete()
        for dia in range(7):
            crear_disponibilidad(self.host, dia=dia, inicio=time(9), fin=time(10))
        self.evento = crear_event_type(self.host, nombre='Ventana ampliable', duracion=30)
        self.evento.aviso_maximo_dias = 1
        self.evento.ampliar_disponibilidad = True
        self.evento.ampliacion_umbral_slots = 4
        self.evento.ampliacion_dias = 3
        self.evento.save()

    def _cerrar_rango_normal(self):
        self.evento.fechas_bloqueadas = [HOY.isoformat(), (HOY + timedelta(days=1)).isoformat()]
        self.evento.save(update_fields=['fechas_bloqueadas'])
        services.invalidar_slots(self.evento.pk)

    def _slot(self, dias):
        return datetime.combine(HOY + timedelta(days=dias), time(9), tzinfo=timezone.utc)

    def test_al_igualar_el_umbral_abre_solo_los_dias_configurados(self, *_):
        # Dos horas de inicio hoy y dos mañana: exactamente cuatro slots.
        self.assertEqual(self.evento.ventana_reservas(HOY), (HOY, HOY + timedelta(days=4)))
        self.assertIn(self._slot(4), services.calcular_slots(self.evento, HOY, HOY + timedelta(days=7)))
        self.assertNotIn(self._slot(5), services.calcular_slots(self.evento, HOY, HOY + timedelta(days=7)))
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.aviso_maximo_dias, 1)

    def test_por_encima_del_umbral_no_amplia(self, *_):
        self.evento.ampliacion_umbral_slots = 3
        self.assertEqual(self.evento.ventana_reservas(HOY), (HOY, HOY + timedelta(days=1)))
        self.assertNotIn(self._slot(2), services.calcular_slots(self.evento, HOY, HOY + timedelta(days=7)))

    def test_cero_slots_tambien_activa_la_ampliacion(self, *_):
        self._cerrar_rango_normal()
        self.evento.ampliacion_umbral_slots = 0
        self.assertTrue(services.debe_ampliar_disponibilidad(self.evento))
        self.assertIn(self._slot(2), services.calcular_slots(self.evento, HOY, HOY + timedelta(days=7)))

    def test_no_encadena_ampliaciones_aunque_no_haya_huecos(self, *_):
        self.evento.fechas_bloqueadas = [(HOY + timedelta(days=n)).isoformat() for n in range(8)]
        self.evento.save()
        self.assertEqual(services.calcular_slots(self.evento, HOY, HOY + timedelta(days=10)), [])
        self.assertEqual(self.evento.ventana_reservas(HOY)[1], HOY + timedelta(days=4))

    def test_desactivado_conserva_el_comportamiento_anterior(self, *_):
        self.evento.ampliar_disponibilidad = False
        with patch.object(services, 'debe_ampliar_disponibilidad') as decision:
            self.assertEqual(self.evento.ventana_reservas(HOY)[1], HOY + timedelta(days=1))
            services.calcular_slots(self.evento, HOY, HOY + timedelta(days=3))
        decision.assert_not_called()

    def test_un_rango_fijo_nunca_se_alarga(self, *_):
        self.evento.rango_tipo = EventType.RANGO_FECHAS
        self.evento.rango_fecha_inicio = HOY
        self.evento.rango_fecha_fin = HOY + timedelta(days=1)
        self.assertEqual(self.evento.ventana_reservas(HOY)[1], HOY + timedelta(days=1))
        self.assertNotIn(self._slot(2), services.calcular_slots(self.evento, HOY, HOY + timedelta(days=7)))

    def test_los_dias_bloqueados_siguen_bloqueados_en_la_ampliacion(self, *_):
        self.evento.fechas_bloqueadas = [(HOY + timedelta(days=2)).isoformat()]
        self.evento.save()
        slots = services.calcular_slots(self.evento, HOY, HOY + timedelta(days=5))
        self.assertNotIn(self._slot(2), slots)
        self.assertIn(self._slot(3), slots)

    def test_la_cache_se_invalida_con_los_slots(self, *_):
        self.evento.ampliacion_umbral_slots = 0
        self.assertFalse(services.debe_ampliar_disponibilidad(self.evento))
        self._cerrar_rango_normal()
        self.assertTrue(services.debe_ampliar_disponibilidad(self.evento))

    def test_los_slots_de_varios_organizadores_no_se_cuentan_dos_veces(self, *_):
        otro = crear_host(email='ampliacion.otro@test.com')
        EventTypeXHost.objects.create(event_type=self.evento, host=otro)
        self.evento.ampliacion_umbral_slots = 1
        with patch.object(services, '_calcular_slots_para_host', return_value=[self._slot(1)]):
            self.assertTrue(services.debe_ampliar_disponibilidad(self.evento, usar_cache=False))

    def test_el_conteo_no_se_limita_a_los_primeros_sesenta_dias(self, *_):
        self.evento.aviso_maximo_dias = 65
        self.evento.ampliacion_umbral_slots = 0
        with patch.object(services, 'calcular_slots', side_effect=[[], [self._slot(65)]]) as calcular:
            self.assertFalse(services.debe_ampliar_disponibilidad(self.evento, usar_cache=False))
        self.assertEqual(calcular.call_count, 2)
        self.assertFalse(calcular.call_args.args[0].ampliar_disponibilidad)

    def test_no_deja_decisiones_caducadas_en_la_instancia(self, *_):
        services.calcular_slots(self.evento, HOY, HOY + timedelta(days=5))
        self.assertFalse(hasattr(self.evento, '_ampliacion_disponibilidad_aplica'))

    def test_se_puede_confirmar_un_slot_del_ultimo_dia_ampliado(self, *_):
        reserva = services.crear_reserva(
            self.evento, self._slot(4), 'Cliente', 'cliente.ampliacion@test.com',
        )
        self.assertEqual(reserva.inicio_utc, self._slot(4))

    def test_no_se_puede_confirmar_fuera_de_la_ampliacion(self, *_):
        with self.assertRaises(SlotNoDisponibleError):
            services.crear_reserva(self.evento, self._slot(5), 'Cliente', 'cliente@test.com')

    def test_confirmar_revalida_aunque_la_cache_permitiera_ampliar(self, *_):
        self.evento.ampliacion_umbral_slots = 0
        self.evento.save()
        self._cerrar_rango_normal()
        self.assertTrue(services.debe_ampliar_disponibilidad(self.evento))
        # Se reabren los días sin invalidar, simulando la página ya pintada.
        self.evento.fechas_bloqueadas = []
        self.evento.save(update_fields=['fechas_bloqueadas'])
        with self.assertRaises(SlotNoDisponibleError):
            services.crear_reserva(self.evento, self._slot(3), 'Cliente', 'cliente@test.com')

    @patch('calendario.bookings.views_public.datetime', _DatetimeFijo)
    def test_la_pagina_y_el_json_publicos_usan_la_ventana_ampliada(self, *_):
        kwargs = {'user_slug': self.host.slug, 'event_type_slug': self.evento.slug}
        pagina = self.client.get(reverse('public_booking:booking_page', kwargs=kwargs), {'tz': 'UTC'})
        self.assertEqual(pagina.status_code, 200)
        dias = {d['fecha']: d for semana in pagina.context['cal_semanas'] for d in semana}
        self.assertTrue(dias[HOY + timedelta(days=4)]['clickable'])
        self.assertFalse(dias[HOY + timedelta(days=5)]['clickable'])
        respuesta = self.client.get(
            reverse('public_booking:slots_mes_json', kwargs=kwargs), {'tz': 'UTC'},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()['max_fecha'], (HOY + timedelta(days=4)).isoformat())

    def test_el_umbral_cuenta_los_cupos_del_evento(self, *_):
        self.evento.limite_evento = 1
        self.evento.limite_evento_dias = 1
        self.evento.ampliacion_umbral_slots = 0
        self.evento.save()
        services.crear_reserva(self.evento, self._slot(0), 'Cliente uno', 'uno@test.com')
        services.crear_reserva(self.evento, self._slot(1), 'Cliente dos', 'dos@test.com')
        # Aunque quedan horas libres de los organizadores, los dos días han
        # agotado el cupo del evento y no cuentan como slots reservables.
        self.assertTrue(services.debe_ampliar_disponibilidad(self.evento, usar_cache=False))

    def test_ocupar_un_slot_puede_alcanzar_el_umbral(self, *_):
        self.evento.ampliacion_umbral_slots = 3
        self.evento.save()
        self.assertFalse(services.debe_ampliar_disponibilidad(self.evento, usar_cache=False))
        services.crear_reserva(self.evento, self._slot(0), 'Cliente', 'cliente@test.com')
        self.assertTrue(services.debe_ampliar_disponibilidad(self.evento, usar_cache=False))

    def test_el_aviso_minimo_se_respeta_al_contar(self, *_):
        self.evento.ampliacion_umbral_slots = 0
        self.evento.aviso_minimo_minutos = 4320
        self.evento.save()
        self.assertTrue(services.debe_ampliar_disponibilidad(self.evento, usar_cache=False))
        slots = services.calcular_slots(self.evento, HOY, HOY + timedelta(days=5))
        self.assertNotIn(self._slot(2), slots)
        self.assertIn(self._slot(3), slots)
