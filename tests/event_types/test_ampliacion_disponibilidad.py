"""Configuración y compatibilidad del formulario de ampliación automática."""
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from calendario.event_types.admin import EventTypeAdminForm
from calendario.event_types.forms import EventTypeForm
from tests.factories import crear_event_type, crear_host


@patch('calendario.google_calendar.sync.sincronizar_host_completo')
class FormularioAmpliacionTest(TestCase):
    def setUp(self):
        self.host = crear_host(email='form.ampliacion@test.com')
        self.evento = crear_event_type(self.host)

    def _form(self, **extra):
        return EventTypeForm({
            'nombre': self.evento.nombre, 'duracion_minutos': 30,
            'incremento_inicio_minutos': 30, 'aviso_minimo_minutos': 0,
            'aviso_maximo_dias': 3, 'crm_destino': 'none', 'confirmacion_tipo': 'default',
            **extra,
        }, instance=self.evento, user=self.host)

    def test_por_defecto_no_cambia_los_eventos_existentes(self, _sync):
        self.assertFalse(self.evento.ampliar_disponibilidad)
        form = self._form()
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertFalse(self.evento.ampliar_disponibilidad)

    def test_guarda_el_umbral_cero_y_los_dias_adicionales(self, _sync):
        form = self._form(
            ampliar_disponibilidad='on', ampliacion_umbral_slots='0', ampliacion_dias='3',
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertTrue(self.evento.ampliar_disponibilidad)
        self.assertEqual(self.evento.ampliacion_umbral_slots, 0)
        self.assertEqual(self.evento.ampliacion_dias, 3)

    def test_desactivar_conserva_los_parametros_deshabilitados(self, _sync):
        self.evento.ampliar_disponibilidad = True
        self.evento.ampliacion_umbral_slots = 10
        self.evento.ampliacion_dias = 7
        self.evento.save()
        form = self._form(ampliar_disponibilidad_presente='1')
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertFalse(self.evento.ampliar_disponibilidad)
        self.assertEqual(self.evento.ampliacion_umbral_slots, 10)
        self.assertEqual(self.evento.ampliacion_dias, 7)

    def test_formularios_anteriores_no_desactivan_la_opcion(self, _sync):
        self.evento.ampliar_disponibilidad = True
        self.evento.save()
        form = self._form()
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertTrue(self.evento.ampliar_disponibilidad)

    def test_rechaza_umbrales_negativos_y_dias_no_positivos(self, _sync):
        for campos, error in (
            ({'ampliacion_umbral_slots': '-1'}, 'ampliacion_umbral_slots'),
            ({'ampliacion_dias': '0'}, 'ampliacion_dias'),
            ({'ampliacion_dias': '366'}, 'ampliacion_dias'),
            ({'ampliacion_umbral_slots': '1.5'}, 'ampliacion_umbral_slots'),
        ):
            with self.subTest(campos=campos):
                form = self._form(ampliar_disponibilidad='on', **campos)
                self.assertFalse(form.is_valid())
                self.assertIn(error, form.errors)

    def test_la_ventana_total_no_puede_superar_un_ano(self, _sync):
        self.evento.ampliar_disponibilidad = True
        self.evento.aviso_maximo_dias = 364
        self.evento.ampliacion_dias = 3
        with self.assertRaises(ValidationError) as error:
            self.evento.full_clean(exclude=['slug'])
        self.assertIn('ampliacion_dias', error.exception.message_dict)

    def test_la_configuracion_aparece_en_el_panel(self, _sync):
        self.client.force_login(self.host)
        respuesta = self.client.get(reverse(
            'panel_event_types:event_type_update', kwargs={'pk': self.evento.pk},
        ))
        self.assertContains(respuesta, 'Abrir más días si queda poca disponibilidad')
        self.assertContains(respuesta, 'id_ampliacion_umbral_slots')
        self.assertContains(respuesta, 'id_ampliacion_dias')

    def test_el_admin_conserva_los_parametros_deshabilitados(self, _sync):
        self.evento.ampliacion_umbral_slots = 10
        self.evento.ampliacion_dias = 7
        self.evento.save()
        datos = EventTypeAdminForm(instance=self.evento).initial.copy()
        datos['fechas_bloqueadas'] = '[]'
        datos.pop('ampliacion_umbral_slots')
        datos.pop('ampliacion_dias')
        form = EventTypeAdminForm(datos, instance=self.evento)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.ampliacion_umbral_slots, 10)
        self.assertEqual(self.evento.ampliacion_dias, 7)
