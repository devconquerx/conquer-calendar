"""La IP que va a Meta y a TikTok prefiere la IPv6 del navegador.

El servidor solo ve la IPv4 del cliente; la IPv6 la resuelve el navegador
(api64.ipify) y llega en `Lead.ipv6_address`. Cuando el envío pasó del CRM al
calendario se dejó de usar y Meta empezó a marcar el 64 % de los Lead con
«IP compartida». Estos tests fijan que se manda la IPv6 si existe y la IPv4 si no.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from calendario.leads.models import Lead
from calendario.leads.services import meta_capi as lead_meta
from calendario.leads.services import tiktok_events as lead_tiktok
from calendario.bookings.conversions.services import meta_capi as sched_meta
from calendario.bookings.conversions.services import tiktok_events as sched_tiktok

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
        reserva = SimpleNamespace(pk=1, meta_directo=None, es_reagendamiento=False)
        with patch.object(sched_meta, 'build_schedule_ctx', return_value=_ctx(lead)), \
             patch.object(sched_meta, 'ConversionLog'), \
             patch.object(sched_meta.requests, 'post', return_value=_resp()) as post:
            sched_meta.push_schedule(reserva)
        self.assertEqual(self._user_data_meta(post)['client_ip_address'], IPV6)

    def test_schedule_tiktok_manda_la_ipv6(self):
        lead = _lead(ipv6_address=IPV6)
        reserva = SimpleNamespace(pk=1)
        with patch.object(sched_tiktok, 'build_schedule_ctx', return_value=_ctx(lead)), \
             patch.object(sched_tiktok, 'ConversionLog'), \
             patch.object(sched_tiktok.requests, 'post', return_value=_resp()) as post:
            sched_tiktok.push_schedule(reserva)
        self.assertEqual(self._user_data_tiktok(post)['ip'], IPV6)
