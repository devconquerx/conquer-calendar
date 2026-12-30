"""
El frontend reintenta el registro del lead si la red falla (FUNNELS-D2). Si el
primer intento sí llegó y solo se perdió la respuesta, el reintento no puede
crear un segundo Lead.
"""
import json
from unittest.mock import Mock, patch

from django.test import TestCase, override_settings

from calendario.leads.models import Lead
from calendario.leads.tasks import process_google_ads
from calendario.funnels.consentimiento import VERSION


def _post(client, **extra):
    cuerpo = {'name': 'Ana', 'email': 'ana@ejemplo.com', 'funnel': 'cb-latam',
              'journey_id': 'j-1', 'event_id': 'e-1', **extra}
    with patch('celery.app.task.Task.apply_async'):
        return client.post('/f/api/lead/', data=json.dumps(cuerpo), content_type='application/json')


class RegisterLeadReintentoTest(TestCase):

    def test_gpc_anula_aceptacion_y_bloquea_reintentos_sin_cookies(self):
        from calendario.leads import tasks
        from calendario.funnels import gpc
        self.client.cookies['cqx_consent'] = '{"v":1,"m":1,"a":"aceptar"}'
        self.client.defaults.update(HTTP_SEC_GPC='1', HTTP_CF_IPCOUNTRY='US')
        resp = _post(self.client, gclid='click', _fbp='fbp', _fbc='fbc', _ttp='ttp', utm_source='GoogleAds')
        self.assertEqual(resp.cookies['cqx_gpc'].value, '1')
        lead = Lead.objects.get(pk=resp.json()['id'])
        self.assertFalse(lead.marketing_permitido)
        self.assertFalse(lead._fbp or lead._fbc or lead._ttp or lead.gclid)
        self.assertTrue(gpc.excluido(lead.email.upper()))
        with patch('celery.app.task.Task.apply_async'), patch.object(tasks.process_crm_send, 'delay') as crm, \
                patch.object(tasks.process_meta_capi, 'delay') as meta, \
                patch.object(tasks.process_google_ads, 'delay') as google, \
                patch.object(tasks.process_tiktok_events, 'delay') as tiktok:
            tasks.dispatch_lead_tasks(lead.pk)
            crm.assert_called_once_with(lead.pk)
            meta.assert_not_called()
            google.assert_not_called()
            tiktok.assert_not_called()
        lead.tags.add(tasks.CONVERSION_SIN_COOKIES, tasks.GOOGLE_ADS_CLICK_DENIED)
        with patch('requests.post') as post:
            tasks.process_meta_capi(lead.pk)
            tasks.process_google_ads(lead.pk)
            tasks.process_tiktok_events(lead.pk)
            post.assert_not_called()

    def test_gpc_solo_js_y_persistencia_sin_afectar_otro_visitante(self):
        from calendario.funnels import gpc
        self.client.defaults.update(HTTP_CF_IPCOUNTRY='US')
        _post(self.client, cqx_gpc=True)
        self.client.cookies.clear()
        for direccion, permitido in [('ana@ejemplo.com', False), ('otra@ejemplo.com', True)]:
            r = _post(self.client, email=direccion, event_id='nuevo')
            self.assertEqual(Lead.objects.get(pk=r.json()['id']).marketing_permitido, permitido)
        self.assertFalse(gpc.excluido('otra@ejemplo.com'))

    def test_sin_aceptar_descarta_cookies_del_payload_pero_conserva_el_click(self):
        primero = _post(self.client, gclid='click-url', _fbp='fbp', _fbc='fbc', _ttp='ttp').json()
        lead = Lead.objects.get(pk=primero['id'])
        self.assertIs(lead.marketing_permitido, False)
        self.assertEqual(lead.gclid, 'click-url')
        self.assertFalse(lead._fbp or lead._fbc or lead._ttp)

    def test_el_reintento_del_mismo_envio_devuelve_el_mismo_lead(self):
        primero = _post(self.client).json()
        segundo = _post(self.client).json()

        self.assertEqual(Lead.objects.count(), 1)
        self.assertEqual(primero['id'], segundo['id'])

    def test_otro_evento_del_mismo_visitante_es_otro_lead(self):
        _post(self.client)
        _post(self.client, event_id='e-2')

        self.assertEqual(Lead.objects.count(), 2)

    def test_otro_correo_en_el_mismo_evento_es_otro_lead(self):
        _post(self.client)
        _post(self.client, email='otra@ejemplo.com')

        self.assertEqual(Lead.objects.count(), 2)


class RegisterLeadConsentimientoGoogleAdsTest(TestCase):
    @override_settings(GOOGLE_ADS_DEVELOPER_TOKEN='prueba')
    def test_envia_el_estado_real_y_solo_incluye_datos_del_formulario_con_permiso(self):
        casos = (
            ('ES', 1, True),
            ('ES', 0, False),
            ('ES', None, False),
            ('CO', None, True),
            ('CO', 0, False),
        )
        for escuela, codigo in (('blocks', 'cb'), ('languages', 'cl'), ('finance', 'fi')):
            for pais, decision, permitido in casos:
                with self.subTest(escuela=escuela, pais=pais, decision=decision):
                    self.client.cookies.clear()
                    if decision is not None:
                        self.client.cookies['cqx_consent'] = json.dumps({'v': VERSION, 'm': decision})
                    host = f'www.conquer{escuela}.com'
                    cuerpo = {
                        'name': 'Ana', 'email': 'ana@example.invalid',
                        'school': f'conquer-{escuela}', 'funnel': f'{codigo}-latam',
                        'page_url': f'https://{host}/clase-online-gratuita-latam',
                        'gclid': 'clic-de-prueba', 'lead_phone': '600000000',
                    }
                    respuesta_google = Mock(status_code=200, text='{}')
                    respuesta_google.json.return_value = {'results': [{'conversionAction': 'accion'}]}
                    with (
                        patch('celery.app.task.Task.apply_async'),
                        patch('calendario.leads.tasks.process_google_ads.delay') as encolar,
                        patch('calendario.leads.tasks.process_meta_capi.delay') as meta,
                        patch('calendario.leads.services.google_ads._get_access_token', return_value='prueba'),
                        patch('calendario.leads.services.google_ads.requests.post', return_value=respuesta_google) as enviar,
                    ):
                        respuesta = self.client.post(
                            '/f/api/lead/', data=json.dumps(cuerpo), content_type='application/json',
                            HTTP_HOST=host, HTTP_X_VISITOR_COUNTRY=pais,
                        )
                        self.assertEqual(respuesta.status_code, 200)
                        lead = Lead.objects.get(pk=respuesta.json()['id'])
                        self.assertIs(lead.marketing_permitido, permitido)
                        process_google_ads.run(lead.pk)
                        encolar.assert_called_once_with(lead.pk)
                        enviar.assert_called_once()
                        evento, = enviar.call_args.kwargs['json']['conversions']
                        self.assertEqual(evento['consent']['adUserData'], 'GRANTED' if permitido else 'DENIED')
                        self.assertEqual(evento['gclid'], 'clic-de-prueba')
                        self.assertEqual('userIdentifiers' in evento, permitido)
                        self.assertTrue(lead.tags.filter(name='google_ads_done').exists())
                        meta.assert_called_once_with(lead.pk)

    def test_sin_permiso_y_sin_identificador_de_clic_no_envia(self):
        self.client.cookies['cqx_consent'] = json.dumps({'v': VERSION, 'm': 0})
        with patch('calendario.leads.tasks.process_google_ads.delay') as encolar:
            respuesta = _post(self.client, utm_source='googleads')
        self.assertEqual(respuesta.status_code, 200)
        encolar.assert_not_called()

    @override_settings(GOOGLE_ADS_DEVELOPER_TOKEN='prueba')
    def test_no_marca_como_aceptado_un_rechazo_en_http_200(self):
        self.client.cookies['cqx_consent'] = json.dumps({'v': VERSION, 'm': 0})
        respuesta = _post(self.client, gclid='clic-de-prueba')
        lead = Lead.objects.get(pk=respuesta.json()['id'])
        respuesta_google = Mock(status_code=200, text='{}')
        respuesta_google.json.return_value = {'partialFailureError': {'code': 3}, 'results': [{}]}
        with (
            patch('calendario.leads.services.google_ads._get_access_token', return_value='prueba'),
            patch('calendario.leads.services.google_ads.requests.post', return_value=respuesta_google),
        ):
            process_google_ads.run(lead.pk)
        self.assertTrue(lead.tags.filter(name='google_ads_failed').exists())
        self.assertFalse(lead.conversion_logs.get(platform='google_ads').success)
