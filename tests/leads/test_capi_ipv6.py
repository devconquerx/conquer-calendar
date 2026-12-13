"""La IP que va a Meta y a TikTok prefiere la IPv6 del navegador.

La reserva captura la IP del evento aunque el registro sea anterior o no exista.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from calendario.leads.models import Lead
from calendario.leads.services import meta_capi as lead_meta
from calendario.leads.services import tiktok_events as lead_tiktok
from calendario.bookings.conversions.services import meta_capi as sched_meta
from calendario.bookings.conversions.services import tiktok_events as sched_tiktok
from calendario.bookings.conversions.services import google_ads as sched_google

IPV4 = '181.46.39.216'
IPV6 = '2800:810:4e6:1234::1'


def _resp():
    return MagicMock(status_code=200, text='{}')


def _lead(**kw):
    datos = dict(email='ana@ejemplo.com', full_name='Ana', school='conquer-languages',
                 funnel='cl-latam', ip_address=IPV4)
    datos.update(kw)
    with patch('celery.app.task.Task.apply_async'):
        return Lead.objects.create(**datos)


def _ctx(lead):
    return SimpleNamespace(
        school_code='cl', region='latam', lead=lead, lead_email='ana@ejemplo.com',
        lead_name='Ana', lead_phone_number='', lead_country='', journey_id='',
        call_register=None, event_id='ev-1', page_url='',
    )


@override_settings(META_ACCESS_TOKEN='token')
class IpEnLosEnviosTests(TestCase):

    def _user_data_meta(self, mock_post):
        return mock_post.call_args.kwargs['json']['data'][0]['user_data']

    def _user_data_tiktok(self, mock_post):
        return mock_post.call_args.kwargs['json']['data'][0]['user']

    def test_lead_meta_manda_la_ipv6(self):
        lead = _lead(ipv6_address=IPV6)
        with patch.object(lead_meta.requests, 'post', return_value=_resp()) as post:
            lead_meta.push_lead(lead)
        self.assertEqual(self._user_data_meta(post)['client_ip_address'], IPV6)

    def test_lead_meta_sin_ipv6_manda_la_ipv4(self):
        lead = _lead()
        with patch.object(lead_meta.requests, 'post', return_value=_resp()) as post:
            lead_meta.push_lead(lead)
        self.assertEqual(self._user_data_meta(post)['client_ip_address'], IPV4)

    def test_lead_tiktok_manda_la_ipv6(self):
        lead = _lead(ipv6_address=IPV6)
        with patch.object(lead_tiktok.requests, 'post', return_value=_resp()) as post:
            lead_tiktok.push_lead(lead)
        self.assertEqual(self._user_data_tiktok(post)['ip'], IPV6)

    def test_schedule_meta_manda_la_ipv6(self):
        lead = _lead(ipv6_address=IPV6)
        reserva = SimpleNamespace(pk=1, meta_directo=None, es_reagendamiento=False, marketing_permitido=True)
        with patch.object(sched_meta, 'build_schedule_ctx', return_value=_ctx(lead)), \
             patch.object(sched_meta, 'ConversionLog'), \
             patch.object(sched_meta.requests, 'post', return_value=_resp()) as post:
            sched_meta.push_schedule(reserva)
        self.assertEqual(self._user_data_meta(post)['client_ip_address'], IPV6)

    def test_schedule_usa_la_conexion_actual_incluso_sin_lead(self):
        for lead in (None, _lead()):
            reserva = SimpleNamespace(pk=1, meta_directo=None, es_reagendamiento=False,
                                      marketing_permitido=False, visitor_ip=IPV6)
            with patch.object(sched_meta, 'build_schedule_ctx', return_value=_ctx(lead)), \
                 patch.object(sched_meta, 'ConversionLog'), \
                 patch.object(sched_meta.requests, 'post', return_value=_resp()) as post:
                sched_meta.push_schedule(reserva)
            self.assertEqual(self._user_data_meta(post)['client_ip_address'], IPV6)

    def test_schedule_tiktok_manda_la_ipv6(self):
        lead = _lead(ipv6_address=IPV6)
        reserva = SimpleNamespace(pk=1, es_reagendamiento=False, marketing_permitido=True)
        with patch.object(sched_tiktok, 'build_schedule_ctx', return_value=_ctx(lead)), \
             patch.object(sched_tiktok, 'ConversionLog'), \
             patch.object(sched_tiktok.requests, 'post', return_value=_resp()) as post:
            sched_tiktok.push_schedule(reserva)
        self.assertEqual(self._user_data_tiktok(post)['ip'], IPV6)

    def test_lead_sin_cookies_conserva_ip_email_y_click_id(self):
        lead = _lead(ipv6_address=IPV6, marketing_permitido=False, _fbp='fbp', _fbc='fbc',
                     _ttp='ttp', ttclid='click-url')
        with patch.object(lead_meta.requests, 'post', return_value=_resp()) as post:
            lead_meta.push_lead(lead)
            meta = self._user_data_meta(post)
        with patch.object(lead_tiktok.requests, 'post', return_value=_resp()) as post:
            lead_tiktok.push_lead(lead)
            tiktok = self._user_data_tiktok(post)
        self.assertEqual(meta['client_ip_address'], IPV6)
        self.assertTrue(meta['em'])
        self.assertNotIn('fbp', meta)
        self.assertNotIn('fbc', meta)
        self.assertEqual(tiktok['ttclid'], 'click-url')
        self.assertTrue(tiktok['email'])
        self.assertNotIn('ttp', tiktok)

    def test_schedule_sin_cookies_no_reutiliza_las_del_lead(self):
        lead = _lead(ipv6_address=IPV6, marketing_permitido=True, _fbp='fbp', _fbc='fbc', _ttp='ttp')
        reserva = SimpleNamespace(pk=1, meta_directo=None, es_reagendamiento=False, marketing_permitido=False)
        with patch.object(sched_meta, 'build_schedule_ctx', return_value=_ctx(lead)), \
             patch.object(sched_meta, 'ConversionLog'), \
             patch.object(sched_meta.requests, 'post', return_value=_resp()) as post:
            sched_meta.push_schedule(reserva)
            self.assertNotIn('fbp', self._user_data_meta(post))
            self.assertNotIn('fbc', self._user_data_meta(post))
        with patch.object(sched_tiktok, 'build_schedule_ctx', return_value=_ctx(lead)), \
             patch.object(sched_tiktok, 'ConversionLog'), \
             patch.object(sched_tiktok.requests, 'post', return_value=_resp()) as post:
            sched_tiktok.push_schedule(reserva)
            self.assertNotIn('ttp', self._user_data_tiktok(post))

    def test_lanzamiento_sin_cookies_usa_su_evento_y_el_id_del_formulario(self):
        lead = _lead(funnel='cl-lanzamiento9', event_id='id-formulario', marketing_permitido=False)
        for servicio, nombre in ((lead_meta, 'event_name'), (lead_tiktok, 'event')):
            with self.subTest(servicio=servicio.__name__), \
                 patch.object(servicio.requests, 'post', return_value=_resp()) as post:
                servicio.push_lead(lead)
                evento, = post.call_args.kwargs['json']['data']
                self.assertEqual(evento[nombre], 'LeadLanzamiento')
                self.assertEqual(evento['event_id'], 'id-formulario')

    @override_settings(GOOGLE_ADS_DEVELOPER_TOKEN='prueba')
    def test_schedule_google_sin_cookies_solo_utiliza_click_de_url(self):
        lead = _lead(page_url='https://example.invalid/?gclid=real', gclid='cookie')
        reserva = SimpleNamespace(pk=1, es_reagendamiento=False, marketing_permitido=False, url='')
        contexto = _ctx(lead)
        contexto.created = lead.created
        rechazo = MagicMock(status_code=200, text='{}')
        rechazo.json.return_value = {'partialFailureError': {'code': 3}, 'results': [{}]}
        with patch.object(sched_google, 'build_schedule_ctx', return_value=contexto), \
             patch.object(sched_google, '_get_access_token', return_value='prueba'), \
             patch.object(sched_google, 'ConversionLog'), \
             patch.object(sched_google.requests, 'post', return_value=rechazo) as post:
            self.assertFalse(sched_google.push_schedule(reserva))
            evento, = post.call_args.kwargs['json']['conversions']
            self.assertEqual(evento['gclid'], 'real')
            self.assertEqual(evento['orderId'], 'ev-1')
            self.assertEqual(evento['consent']['adUserData'], 'DENIED')
            self.assertNotIn('userIdentifiers', evento)
            lead.page_url = 'https://example.invalid/'
            post.reset_mock()
            self.assertFalse(sched_google.push_schedule(reserva))
            post.assert_not_called()
