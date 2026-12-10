"""external_id de Meta = journey_id del visitante (sha256), el mismo en Lead,
Schedule y Purchase (este último lo manda el CRM) y en el píxel del navegador."""
import hashlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from calendario.leads import tasks
from calendario.leads.models import Lead
from calendario.leads.services import meta_capi as lead_meta
from calendario.bookings.conversions.services import meta_capi as sched_meta

JOURNEY = 'jrn_1788885337291_tvn8i8'
ESPERADO = [hashlib.sha256(JOURNEY.encode()).hexdigest()]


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


def _ctx(**kw):
    datos = dict(school_code='cl', region='latam', lead=None, lead_email='ana@ejemplo.com',
                 lead_name='Ana', lead_phone_number='', call_register=None,
                 event_id='ev-1', page_url='', journey_id=JOURNEY)
    datos.update(kw)
    return SimpleNamespace(**datos)


def _push_schedule(ctx):
    with patch.object(sched_meta, 'build_schedule_ctx', return_value=ctx), \
         patch.object(sched_meta, 'ConversionLog'), \
         patch.object(sched_meta.requests, 'post', return_value=_resp()) as post:
        sched_meta.push_schedule(SimpleNamespace(pk=999, meta_directo=None, es_reagendamiento=False,
                                                 marketing_permitido=True))
    return post.call_args.kwargs['json']['data'][0]['user_data']


@override_settings(META_ACCESS_TOKEN='token')
class ExternalIdTests(TestCase):
    def test_sin_permiso_no_se_envia_ni_en_un_reintento_manual(self):
        lead = _lead(marketing_permitido=False)
        with patch.object(lead_meta, 'push_lead') as enviar:
            tasks.process_meta_capi(lead.pk)
        enviar.assert_not_called()
        self.assertFalse(lead.tags.filter(name='meta_capi_done').exists())


    def test_lead_a_meta_lleva_el_journey_id(self):
        lead = _lead(journey_id=JOURNEY, crm_lead_register_id=3529662)
        with patch.object(lead_meta.requests, 'post', return_value=_resp()) as post:
            lead_meta.push_lead(lead)
        ud = post.call_args.kwargs['json']['data'][0]['user_data']
        self.assertEqual(ud['external_id'], ESPERADO)

    def test_sin_journey_id_no_manda_external_id(self):
        lead = _lead(crm_lead_register_id=3529662)
        with patch.object(lead_meta.requests, 'post', return_value=_resp()) as post:
            lead_meta.push_lead(lead)
        self.assertNotIn('external_id', post.call_args.kwargs['json']['data'][0]['user_data'])

    def test_schedule_lleva_el_journey_id(self):
        lead = _lead(journey_id='otro', crm_lead_register_id=3529662)
        self.assertEqual(_push_schedule(_ctx(lead=lead))['external_id'], ESPERADO)

    def test_schedule_sin_lead_tambien_lo_lleva(self):
        self.assertEqual(_push_schedule(_ctx())['external_id'], ESPERADO)

    def test_schedule_sin_journey_id_no_lo_manda(self):
        self.assertNotIn('external_id', _push_schedule(_ctx(journey_id='')))


@override_settings(CRM_INGEST_ENABLED=True)
class SinEsperaAlCrmTests(TestCase):

    def test_manda_al_momento_aunque_el_crm_no_haya_contestado(self):
        lead = _lead(journey_id=JOURNEY)
        with patch('calendario.leads.services.meta_capi.push_lead') as push:
            tasks.process_meta_capi.run(lead.pk)
        push.assert_called_once()

    def test_tarea_encolada_con_esperas_sigue_funcionando(self):
        lead = _lead(journey_id=JOURNEY)
        with patch('calendario.leads.services.meta_capi.push_lead') as push:
            tasks.process_meta_capi.run(lead.pk, esperas=3)
        push.assert_called_once()
