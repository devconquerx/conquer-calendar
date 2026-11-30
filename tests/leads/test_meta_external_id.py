"""external_id de Meta = ID del LeadRegister del CRM, el mismo en Lead,
Schedule y Purchase (este último lo manda el CRM con el mismo cifrado)."""
import hashlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from calendario.leads import tasks
from calendario.leads.models import Lead
from calendario.leads.services import crm
from calendario.leads.services import meta_capi as lead_meta
from calendario.bookings.conversions.services import meta_capi as sched_meta

LR_ID = 3529662
ESPERADO = [hashlib.sha256(str(LR_ID).encode()).hexdigest()]


def _lead(**kw):
    datos = dict(email='ana@ejemplo.com', full_name='Ana', school='conquer-languages',
                 funnel='cl-latam', ip_address='181.46.39.216')
    datos.update(kw)
    with patch('celery.app.task.Task.apply_async'):
        return Lead.objects.create(**datos)


def _resp(status=200, json=None):
    r = MagicMock(status_code=status, text='{}')
    r.json.return_value = json or {}
    return r


@override_settings(META_ACCESS_TOKEN='token', CRM_API_KEY='k', CRM_BASE_URL='https://crm.test')
class ExternalIdTests(TestCase):

    def test_guarda_el_id_que_devuelve_el_crm(self):
        lead = _lead()
        with patch.object(crm.requests, 'post', return_value=_resp(201, {'id': LR_ID, 'created': True})):
            crm.push_lead(lead)
        lead.refresh_from_db()
        self.assertEqual(lead.crm_lead_register_id, LR_ID)

    def test_lead_a_meta_lleva_el_external_id(self):
        lead = _lead(crm_lead_register_id=LR_ID)
        with patch.object(lead_meta.requests, 'post', return_value=_resp()) as post:
            lead_meta.push_lead(lead)
        ud = post.call_args.kwargs['json']['data'][0]['user_data']
        self.assertEqual(ud['external_id'], ESPERADO)

    def test_sin_id_no_manda_external_id(self):
        lead = _lead()
        with patch.object(lead_meta.requests, 'post', return_value=_resp()) as post:
            lead_meta.push_lead(lead)
        self.assertNotIn('external_id', post.call_args.kwargs['json']['data'][0]['user_data'])

    def test_schedule_lleva_el_id_del_lead_register_no_el_de_la_reserva(self):
        lead = _lead(crm_lead_register_id=LR_ID)
        ctx = SimpleNamespace(school_code='cl', region='latam', lead=lead, lead_email='ana@ejemplo.com',
                              lead_name='Ana', lead_phone_number='', call_register=None,
                              event_id='ev-1', page_url='')
        with patch.object(sched_meta, 'build_schedule_ctx', return_value=ctx), \
             patch.object(sched_meta, 'ConversionLog'), \
             patch.object(sched_meta.requests, 'post', return_value=_resp()) as post:
            sched_meta.push_schedule(SimpleNamespace(pk=999))
        self.assertEqual(post.call_args.kwargs['json']['data'][0]['user_data']['external_id'], ESPERADO)


@override_settings(CRM_INGEST_ENABLED=True)
class EsperaAlCrmTests(TestCase):

    def test_sin_id_todavia_espera_y_no_manda(self):
        lead = _lead()
        with patch.object(tasks.process_meta_capi, 'apply_async') as reencola, \
             patch('calendario.leads.services.meta_capi.push_lead') as push:
            tasks.process_meta_capi.run(lead.pk)
        push.assert_not_called()
        self.assertEqual(reencola.call_args.args[1], {'esperas': 1})

    def test_con_id_manda_al_momento(self):
        lead = _lead(crm_lead_register_id=LR_ID)
        with patch('calendario.leads.services.meta_capi.push_lead') as push:
            tasks.process_meta_capi.run(lead.pk)
        push.assert_called_once()

    def test_pasado_el_tope_manda_sin_id(self):
        lead = _lead()
        with patch('calendario.leads.services.meta_capi.push_lead') as push:
            tasks.process_meta_capi.run(lead.pk, esperas=tasks.ESPERAS_CRM_MAX)
        push.assert_called_once()

    def test_si_el_crm_ya_fallo_no_espera(self):
        lead = _lead()
        lead.tags.add('crm_failed')
        with patch('calendario.leads.services.meta_capi.push_lead') as push:
            tasks.process_meta_capi.run(lead.pk)
        push.assert_called_once()

    @override_settings(CRM_INGEST_ENABLED=False)
    def test_sin_envio_al_crm_no_espera(self):
        lead = _lead()
        with patch('calendario.leads.services.meta_capi.push_lead') as push:
            tasks.process_meta_capi.run(lead.pk)
        push.assert_called_once()
