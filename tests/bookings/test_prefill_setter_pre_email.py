"""
El pre_email del setter en los links que genera el CRM directo a `/e/<equipo>/`.

El CRM llama `setter_pre_email` a ese parámetro (así lo lee su propio ingest,
que resuelve el usuario con `resolve_setter_by_pre_email`); el funnel lo llama
`setter`. La página solo miraba `setter`, así que en un link como

    /e/<equipo>/?utm_medium=lead_register_without_preschedule&setter_pre_email=damian.lefosse

el dato se perdía en la primera pantalla: la Reserva se creaba sin setter y el
payload de IngestSchedule omitía `setter_pre_email` (push_schedule descarta los
None), de modo que el CRM no tenía a quién atribuir la llamada.
"""
from unittest.mock import patch
from uuid import UUID

from django.test import Client, TestCase
from django.urls import reverse

from calendario.bookings.conversions.services.utils import build_schedule_ctx
from calendario.bookings.conversions.services.meta_capi import push_schedule
from calendario.leads.models import Lead, ConversionLog
from calendario.bookings.models import Reserva
from tests.factories import crear_disponibilidad, crear_event_type, crear_host, slot_futuro


class PrefillSetterPreEmailTest(TestCase):

    def setUp(self):
        self.host = crear_host()
        for dia in range(5):
            crear_disponibilidad(self.host, dia=dia)
        self.event_type = crear_event_type(self.host, nombre='Sesión de consultoría')
        self.event_type.slug_equipo = 'sesion-de-consultoria-eu'
        self.event_type.save(update_fields=['slug_equipo'])

    def url(self, query=''):
        base = reverse('public_team:booking_page', kwargs={'slug_equipo': 'sesion-de-consultoria-eu'})
        return base + query

    def test_el_nombre_del_crm_llega_al_hidden(self):
        resp = self.client.get(self.url('?setter_pre_email=damian.lefosse'))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['setter'], 'damian.lefosse')

    def test_el_nombre_del_funnel_sigue_funcionando(self):
        resp = self.client.get(self.url('?setter=damian.lefosse'))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['setter'], 'damian.lefosse')

    def test_si_vienen_los_dos_manda_setter(self):
        resp = self.client.get(self.url('?setter=del.funnel&setter_pre_email=del.crm'))

        self.assertEqual(resp.context['setter'], 'del.funnel')

    def test_sin_parametro_queda_vacio(self):
        resp = self.client.get(self.url())

        self.assertEqual(resp.context['setter'], '')

    @patch('calendario.bookings.services.hay_conflicto_calendario', return_value=False)
    def test_schedule_directo_tiene_id_propio_y_lo_conserva_al_reintentar(self, _conflicto):
        url = reverse('public_team:booking_submit', kwargs={'slug_equipo': self.event_type.slug_equipo})
        datos = {
            'inicio_utc': slot_futuro().isoformat(),
            'nombre_invitado': 'Reserva directa',
            'email_invitado': 'directa@example.com',
            'telefono_invitado': '+34600123456',
            'setter': 'setter.prueba',
        }
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        primera = Reserva.objects.get()
        self.assertEqual(UUID(primera.event_id).version, 4)
        self.assertEqual(primera.setter, datos['setter'])
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.assertEqual(build_schedule_ctx(Reserva.objects.get()).event_id, primera.event_id)

    @patch('calendario.bookings.conversions.services.meta_capi.requests.post')
    @patch('calendario.bookings.conversions.services.meta_capi.meta_access_token', return_value='test')
    @patch('calendario.bookings.services.hay_conflicto_calendario', return_value=False)
    def test_pixel_del_evento_no_del_ultimo_lead_con_el_mismo_email(self, _conflicto, token, post):
        self.event_type.slug_equipo = 'conquer-blocks-latam'
        self.event_type.crm_destino = 'schedule'
        self.event_type.save(update_fields=['slug_equipo', 'crm_destino'])
        email = 'directa@example.com'
        Lead.objects.create(email=email, school='conquer-languages', _fbp='otra-marca')
        url = reverse('public_team:booking_submit', kwargs={'slug_equipo': self.event_type.slug_equipo})
        response = self.client.post(url, {
            'inicio_utc': slot_futuro().isoformat(), 'nombre_invitado': 'Reserva directa',
            'email_invitado': email, 'telefono_invitado': '+34600123456',
        }, HTTP_X_VISITOR_COUNTRY='MX')
        self.assertEqual(response.status_code, 302)
        reserva = Reserva.objects.get()
        push_schedule(reserva)
        post.assert_not_called()
        self.assertNotContains(Client().get(response.url), 'facebook.com/tr/')
        confirmation = self.client.get(response.url, HTTP_X_VISITOR_COUNTRY='MX')
        self.assertContains(confirmation, 'facebook.com/tr/')
        self.assertContains(confirmation, reserva.event_id)
        self.assertNotContains(self.client.get(response.url, HTTP_X_VISITOR_COUNTRY='MX'), 'facebook.com/tr/')
        reserva.refresh_from_db()
        post.return_value.status_code = 200
        post.return_value.text = '{"events_received":1}'
        push_schedule(reserva)
        token.assert_called_once_with('cb')
        self.assertIn('/921361326426436/events', post.call_args.args[0])
        evento = post.call_args.kwargs['json']['data'][0]
        self.assertEqual(evento['event_id'], reserva.event_id)
        self.assertNotIn('fbp', evento['user_data'])
        self.assertIsNone(ConversionLog.objects.get(reserva=reserva, platform='meta').lead_id)

    @patch('calendario.bookings.conversions.services.meta_capi.requests.post')
    @patch('calendario.bookings.conversions.services.meta_capi.meta_access_token', return_value='test')
    @patch('calendario.bookings.services.hay_conflicto_calendario', return_value=False)
    def test_schedule_directo_sin_permiso_emite_una_vez_sin_cookies(self, _conflicto, token, post):
        self.event_type.slug_equipo = 'conquer-blocks-latam'
        self.event_type.crm_destino = 'schedule'
        self.event_type.save(update_fields=['slug_equipo', 'crm_destino'])
        url = reverse('public_team:booking_submit', kwargs={'slug_equipo': self.event_type.slug_equipo})
        response = self.client.post(url, {
            'inicio_utc': slot_futuro().isoformat(), 'nombre_invitado': 'Reserva directa',
            'email_invitado': 'directa@example.com', 'telefono_invitado': '+34600123456',
        }, HTTP_X_VISITOR_COUNTRY='ES')
        reserva = Reserva.objects.get()
        self.assertIsNone(reserva.meta_directo)
        self.assertNotIn(f'cqx_reserva_{reserva.pk}', response.cookies)
        confirmacion = self.client.get(response.url, HTTP_X_VISITOR_COUNTRY='ES')
        self.assertNotContains(confirmacion, '<img width="1" height="1"')
        self.assertContains(confirmacion, 'cqx-schedule-pixel-sin-cookies')
        self.assertNotContains(self.client.get(response.url), 'cqx-schedule-pixel-sin-cookies')

        post.return_value.status_code = 200
        post.return_value.text = '{"events_received":1}'
        push_schedule(reserva)
        token.assert_called_once_with('cb')
        evento = post.call_args.kwargs['json']['data'][0]
        self.assertEqual(evento['event_id'], reserva.event_id)
        self.assertNotIn('fbp', evento['user_data'])
        self.assertNotIn('fbc', evento['user_data'])
