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
    def test_alta_explicita_independiente_de_cookies_y_reintentos(self):
        pk = _post(self.client, alta_email='reactivar-v1').json()['id']
        lead = Lead.objects.get(pk=pk)
        self.assertFalse(lead.marketing_permitido)
        self.assertEqual(lead.alta_email, 'reactivar-v1')
        otro = _post(self.client, event_id='e-2', alta_email='true').json()['id']
        _post(self.client, event_id='e-2', alta_email='reactivar-v1')
        self.assertIsNone(Lead.objects.get(pk=otro).alta_email)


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
