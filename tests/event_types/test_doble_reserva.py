"""La transición conserva las reglas antiguas y los formularios anteriores."""
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from calendario.event_types.admin import EventTypeAdminForm
from calendario.event_types.forms import EventTypeForm
from tests.factories import crear_event_type, crear_host


@patch('calendario.google_calendar.sync.sincronizar_host_completo')
class FormularioDobleReservaTest(TestCase):
    def setUp(self):
        self.host = crear_host(email='formulario.doble@test.com')
        self.evento = crear_event_type(self.host)
        self.evento.gcal_palabras_ignorar = '🔓\nlibre'
        self.evento.save()

    def _form(self, **extra):
        datos = {
            'nombre': self.evento.nombre, 'duracion_minutos': 30,
            'incremento_inicio_minutos': 30, 'aviso_minimo_minutos': 0,
            'crm_destino': self.evento.crm_destino,
            'confirmacion_tipo': self.evento.confirmacion_tipo,
            **extra,
        }
        return EventTypeForm(datos, instance=self.evento, user=self.host)

    def _guardar(self, form):
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()

    def test_activar_conserva_las_reglas_que_el_navegador_no_envia(self, _sync):
        form = self._form(permite_doble_reserva='on')
        self.assertTrue(form.fields['gcal_palabras_ignorar'].disabled)
        self._guardar(form)
        self.assertTrue(self.evento.permite_doble_reserva)
        self.assertEqual(self.evento.gcal_palabras_ignorar, '🔓\nlibre')
        self.assertEqual(self.evento.gcal_palabras_ignorar_lista, [])

    def test_post_manipulado_no_cambia_reglas_mientras_esta_activado(self, _sync):
        self._guardar(self._form(
            permite_doble_reserva='on', gcal_palabras_ignorar='Intento de cambio',
        ))
        self.assertEqual(self.evento.gcal_palabras_ignorar, '🔓\nlibre')

    def test_desactivar_recupera_el_texto_guardado(self, _sync):
        self.evento.permite_doble_reserva = True
        self.evento.save()
        form = self._form(
            permite_doble_reserva_presente='1', gcal_palabras_ignorar='🔓\nlibre',
        )
        self.assertFalse(form.fields['gcal_palabras_ignorar'].disabled)
        self._guardar(form)
        self.assertFalse(self.evento.permite_doble_reserva)
        self.assertEqual(self.evento.gcal_palabras_ignorar, '🔓\nlibre')
        self.assertEqual(self.evento.gcal_palabras_ignorar_lista, ['🔓', 'libre'])

    def test_post_antiguo_no_desactiva_la_opcion_ni_borra_reglas(self, _sync):
        self.evento.permite_doble_reserva = True
        self.evento.save()
        self._guardar(self._form())
        self.assertTrue(self.evento.permite_doble_reserva)
        self.assertEqual(self.evento.gcal_palabras_ignorar, '🔓\nlibre')

    def test_modo_antiguo_permite_editar_y_vaciar_las_reglas(self, _sync):
        self._guardar(self._form(gcal_palabras_ignorar='Otra palabra'))
        self.assertEqual(self.evento.gcal_palabras_ignorar, 'Otra palabra')
        self._guardar(self._form(gcal_palabras_ignorar=''))
        self.assertEqual(self.evento.gcal_palabras_ignorar, '')

    def test_la_pagina_muestra_el_checkbox_y_las_reglas_deshabilitadas(self, _sync):
        self.evento.permite_doble_reserva = True
        self.evento.save()
        self.client.force_login(self.host)
        respuesta = self.client.get(reverse(
            'panel_event_types:event_type_update', kwargs={'pk': self.evento.pk},
        ))
        self.assertContains(respuesta, '¿Permite doble reserva?')
        form = respuesta.context['form']
        self.assertTrue(form['permite_doble_reserva'].value())
        self.assertTrue(form.fields['gcal_palabras_ignorar'].disabled)
        self.assertEqual(form['gcal_palabras_ignorar'].value(), '🔓\nlibre')

    def test_el_admin_tambien_protege_las_reglas(self, _sync):
        form = EventTypeAdminForm(
            data={'permite_doble_reserva': 'on', 'gcal_palabras_ignorar': 'Cambio'},
            instance=self.evento,
        )
        self.assertTrue(form.fields['gcal_palabras_ignorar'].disabled)
        self.assertEqual(form['gcal_palabras_ignorar'].value(), '🔓\nlibre')
