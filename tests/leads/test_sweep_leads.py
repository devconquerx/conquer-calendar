"""El sweep reenvía a ActiveCampaign (puente de Relay) y al CRM sin esperar a nada.

La validación del email es cosa de Relay: aquí no hay veredicto que esperar ni
lead que frenar.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from calendario.funnels.consentimiento import CONVERSION_SIN_COOKIES

from calendario.leads.models import Lead
from calendario.leads.tasks import GOOGLE_ADS_CLICK_DENIED, sweep_incomplete_leads

RUTA = 'calendario.leads.tasks.'


@override_settings(CRM_INGEST_ENABLED=True)
class SweepSinValidacionTest(TestCase):

    def _lead(self, **campos):
        with patch('celery.app.task.Task.apply_async'):
            lead = Lead.objects.create(email='ana@ejemplo.com', **{'funnel': 'cb-eu', **campos})
        Lead.objects.filter(pk=lead.pk).update(created=timezone.now() - timedelta(minutes=30))
        return lead

    def _barrer(self):
        nombres = ('process_activecampaign', 'process_crm_send', 'process_supabase',
                   'process_respondio', 'process_funnelchat', 'process_meta_capi',
                   'process_tiktok_events', 'process_google_ads')
        parches = {n: patch(RUTA + n) for n in nombres}
        activos = {n: p.start() for n, p in parches.items()}
        try:
            sweep_incomplete_leads()
            return activos
        finally:
            for p in parches.values():
                p.stop()

    def test_reencola_ac_y_crm_directamente(self):
        lead = self._lead()
        activos = self._barrer()
        activos['process_activecampaign'].delay.assert_called_once_with(lead.pk)
        activos['process_crm_send'].delay.assert_called_once_with(lead.pk)

    def test_no_repite_lo_ya_hecho(self):
        lead = self._lead()
        lead.tags.add('activecampaign_done', 'crm_done')
        activos = self._barrer()
        activos['process_activecampaign'].delay.assert_not_called()
        activos['process_crm_send'].delay.assert_not_called()

    def test_solo_recupera_google_denegado_si_se_admitio_en_el_despacho(self):
        anterior = self._lead(school='conquer-blocks', gclid='clic-anterior', marketing_permitido=False)
        anterior.tags.remove(GOOGLE_ADS_CLICK_DENIED)
        nuevo = self._lead(school='conquer-blocks', gclid='clic-nuevo', marketing_permitido=False)

        activos = self._barrer()

        activos['process_google_ads'].delay.assert_called_once_with(nuevo.pk)

    def test_google_de_legal_sin_cookies_sale_por_api_si_tiene_click(self):
        comun = {'school': 'conquer-legal', 'funnel': 'cg-eu', 'gclid': 'clic-nuevo'}
        self._lead(**comun, marketing_permitido=True)
        nuevo = self._lead(**comun, marketing_permitido=False)
        activos = self._barrer()
        activos['process_google_ads'].delay.assert_called_once_with(nuevo.pk)

    def test_encola_meta_para_las_landings_de_legal_nuevas_con_o_sin_cookies(self):
        def lead_legal(path, *, permite=True):
            return self._lead(
                school='conquer-legal', funnel='cg-eu-2',
                page_url=f'https://www.conquerlegal.com{path}',
                marketing_permitido=permite,
            )

        principal = lead_legal('/hub/registro-eu')
        variante = lead_legal('/hub/registro-2-eu/?utm_source=direct')
        sin_cookies = lead_legal('/hub/registro-2-eu', permite=False)
        historico = lead_legal('/hub/registro-2-eu', permite=False)
        historico.tags.remove(CONVERSION_SIN_COOKIES)
        lead_legal('/hub/video-2-eu?next=/hub/registro-2-eu')
        activos = self._barrer()
        self.assertCountEqual(
            [llamada.args[0] for llamada in activos['process_meta_capi'].delay.call_args_list],
            [principal.pk, variante.pk, sin_cookies.pk],
        )
