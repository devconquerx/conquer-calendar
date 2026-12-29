"""Visibilidad de los títulos y compatibilidad con los eventos existentes."""
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from calendario.bookings.correos import _build_vars
from calendario.bookings.models import Reserva
from calendario.bookings.sms import _valores_reserva
from calendario.event_types.forms import EventTypeForm
from calendario.event_types.models import EventType
from calendario.google_calendar.services import construir_titulo_evento, _descripcion_evento
from calendario.users.models import User
from tests.factories import crear_event_type, crear_host


class TitulosEventoTest(SimpleTestCase):
    def setUp(self):
        self.evento = EventType(
            host_id=1, nombre='Título interno', nombre_publico='Título para clientes',
            duracion_minutos=30,
        )
        self.creador = SimpleNamespace(pk=1, is_authenticated=True, es_admin=False)
        self.admin = SimpleNamespace(pk=2, is_authenticated=True, es_admin=True)
        self.otro = SimpleNamespace(pk=3, is_authenticated=True, es_admin=False)

    def test_cliente_sin_cuenta_ve_solo_el_publico(self):
        self.assertEqual(self.evento.titulo_para(AnonymousUser()), 'Título para clientes')

    def test_usuario_ajeno_ve_solo_el_publico(self):
        self.assertEqual(self.evento.titulo_para(self.otro), 'Título para clientes')

    def test_creador_y_admin_ven_ambos(self):
        for user in (self.creador, self.admin):
            with self.subTest(user=user.pk):
                titulo = self.evento.titulo_para(user)
                self.assertIn('Título interno', titulo)
                self.assertIn('Título para clientes', titulo)

    def test_sin_publico_se_conserva_el_titulo_actual(self):
        for publico in ('', '   '):
            self.evento.nombre_publico = publico
            for user in (AnonymousUser(), self.otro, self.creador, self.admin):
                with self.subTest(publico=publico, user=user):
                    self.assertEqual(self.evento.titulo_para(user), 'Título interno')

    def test_el_filtro_escapa_html_y_no_filtra_el_privado(self):
        self.evento.nombre_publico = '<script>alert(1)</script>'
        template = Template(
            '{% load titulos_evento %}{{ evento|titulo_evento:user }}'
        )
        html = template.render(Context({'evento': self.evento, 'user': self.otro}))
        self.assertNotIn('Título interno', html)
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)

    def test_calendario_compartido_usa_el_publico(self):
        titulo = construir_titulo_evento(self.evento, 'Cliente')
        self.assertEqual(titulo, 'Cliente - Título para clientes')

    def test_calendario_sin_publico_conserva_el_titulo_actual(self):
        self.evento.nombre_publico = ''
        self.assertEqual(
            construir_titulo_evento(self.evento, 'Cliente'), 'Cliente - Título interno',
        )

    def test_descripcion_compartida_no_incluye_el_privado(self):
        reserva = SimpleNamespace(
            event_type=self.evento, telefono_invitado='', email_invitado='cliente@test.com',
            notas='',
        )
        descripcion = _descripcion_evento(reserva)
        self.assertIn('Título para clientes', descripcion)
        self.assertNotIn('Título interno', descripcion)

    def test_correo_y_sms_del_invitado_usan_el_publico(self):
        reserva = Reserva(
            event_type=self.evento,
            host=User(username='host', email='host@test.com', timezone='UTC'),
            inicio_utc=timezone.now(), nombre_invitado='Cliente',
            email_invitado='cliente@test.com', timezone_invitado='UTC',
        )
        self.assertEqual(
            _build_vars(reserva, 'https://calendar.example.com')['nombre_evento'],
            'Título para clientes',
        )
        self.assertEqual(
            _valores_reserva(reserva, '{{nombre_evento}}')['nombre_evento'],
            'Título para clientes',
        )


@patch('calendario.google_calendar.sync.sincronizar_host_completo')
class FormularioYListadoTitulosTest(TestCase):
    def setUp(self):
        self.creador = crear_host(email='creador.titulos@test.com')
        self.otro = crear_host(email='otro.titulos@test.com')
        self.admin = User.objects.create_user(
            username='admin_titulos', email='admin.titulos@test.com', is_superuser=True,
        )
        self.evento = crear_event_type(self.creador, nombre='Privado exclusivo')
        self.evento.nombre_publico = 'Público visible'
        self.evento.save()
        from calendario.event_types.models import EventTypeXHost
        EventTypeXHost.objects.create(event_type=self.evento, host=self.otro)

    def _datos(self, **extra):
        return {
            'nombre': self.evento.nombre, 'duracion_minutos': 30,
            'incremento_inicio_minutos': 30, 'aviso_minimo_minutos': 0,
            'crm_destino': self.evento.crm_destino,
            'confirmacion_tipo': self.evento.confirmacion_tipo,
            **extra,
        }

    def test_creador_y_admin_tienen_los_dos_campos(self, _sync):
        for user in (self.creador, self.admin):
            form = EventTypeForm(instance=self.evento, user=user)
            self.assertEqual(form.fields['nombre'].label, 'Título privado')
            self.assertEqual(form.fields['nombre_publico'].label, 'Título público')
            self.assertFalse(form.fields['nombre_publico'].required)

    def test_organizador_no_recibe_el_campo_privado(self, _sync):
        form = EventTypeForm(instance=self.evento, user=self.otro)
        self.assertNotIn('nombre', form.fields)

    def test_post_manipulado_no_cambia_el_privado(self, _sync):
        form = EventTypeForm(
            data=self._datos(nombre='Intento de cambio', nombre_publico='Nuevo público'),
            instance=self.evento, user=self.otro,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.nombre, 'Privado exclusivo')
        self.assertEqual(self.evento.nombre_publico, 'Nuevo público')

    def test_post_antiguo_sin_campo_publico_lo_conserva(self, _sync):
        form = EventTypeForm(
            data=self._datos(), instance=self.evento, user=self.creador,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.nombre_publico, 'Público visible')

    def test_publico_se_puede_vaciar_expresamente(self, _sync):
        form = EventTypeForm(
            data=self._datos(nombre_publico=''), instance=self.evento, user=self.creador,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.titulo_publico, 'Privado exclusivo')

    def test_listado_del_organizador_no_muestra_el_privado(self, _sync):
        self.client.force_login(self.otro)
        respuesta = self.client.get(reverse('panel_event_types:event_type_list'))
        self.assertContains(respuesta, 'Público visible')
        self.assertNotContains(respuesta, 'Privado exclusivo')

    def test_busqueda_no_revela_el_privado_a_otro_organizador(self, _sync):
        url = reverse('panel_event_types:event_type_list')
        self.client.force_login(self.otro)
        self.assertEqual(
            list(self.client.get(url, {'q': 'Privado exclusivo'}).context['event_types']), [],
        )
        self.assertEqual(
            [et.pk for et in self.client.get(url, {'q': 'Público visible'}).context['event_types']],
            [self.evento.pk],
        )

    def test_creador_y_admin_pueden_buscar_por_cualquiera_de_los_titulos(self, _sync):
        url = reverse('panel_event_types:event_type_list')
        for user in (self.creador, self.admin):
            self.client.force_login(user)
            for q in ('Privado exclusivo', 'Público visible'):
                with self.subTest(user=user.pk, q=q):
                    respuesta = self.client.get(url, {'q': q})
                    self.assertEqual([et.pk for et in respuesta.context['event_types']], [self.evento.pk])

    def test_formulario_en_lectura_no_incluye_el_privado(self, _sync):
        self.client.force_login(self.otro)
        respuesta = self.client.get(reverse(
            'panel_event_types:event_type_update', kwargs={'pk': self.evento.pk},
        ))
        self.assertContains(respuesta, 'Público visible')
        self.assertNotContains(respuesta, 'Privado exclusivo')
