import json

from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from calendario.funnels.consentimiento import estado_banner, permite_marketing


class AuditoriaConversionTest(SimpleTestCase):
    def test_decision_y_permiso_son_independientes(self):
        casos = [
            ('ES', None, 'sin_decidir', 'explicito', False),
            ('BR', None, 'sin_decidir', 'explicito', False),
            ('ES', {'m': 1, 'a': 'aceptar'}, 'aceptado', 'explicito', True),
            ('ES', {'m': 0, 'a': 'rechazar'}, 'rechazado', 'explicito', False),
            ('MX', {'m': 1, 'a': 'navegar'}, 'sin_decidir', 'implicito', True),
            ('MX', {'m': 1}, 'historico', 'implicito', True),
            ('MX', {'m': 0}, 'rechazado', 'implicito', False),
        ]
        for pais, guardado, decision, modo, permiso in casos:
            with self.subTest(pais=pais, guardado=guardado):
                request = RequestFactory().get('/', HTTP_X_VISITOR_COUNTRY=pais)
                if guardado is not None:
                    request.COOKIES['cqx_consent'] = json.dumps({'v': 1, **guardado})
                self.assertEqual(estado_banner(request), (decision, modo))
                self.assertIs(permite_marketing(request), permiso)

    def test_registra_solo_metadatos_y_rechaza_otro_origen(self):
        url = reverse('funnels:auditoria_conversion')
        datos = {
            'event_id': '1796919298913_yskguy', 'escuela': 'conquer-blocks', 'evento': 'Lead',
            'ruta': 'meta_http', 'decision': 'rechazado', 'modo': 'explicito', 'permiso': False,
            'campos': ['email_hash', 'url', 'privado@example.invalid'], 'email': 'privado@example.invalid',
        }
        with self.assertLogs('calendario.funnels.auditoria_conversion', level='INFO') as salida:
            response = self.client.post(
                url, json.dumps(datos), content_type='text/plain',
                HTTP_SEC_FETCH_SITE='same-origin', HTTP_ORIGIN='null',
            )
        self.assertEqual(response.status_code, 204)
        registro = json.loads(salida.output[0].split('conversion_audit ', 1)[1])
        self.assertEqual(registro, {
            'event_id': datos['event_id'], 'escuela': 'cb', 'evento': 'Lead',
            'ruta': 'meta_http', 'decision': 'rechazado', 'modo': 'explicito', 'permiso': False,
            'campos': ['email_hash', 'url'],
        })
        with self.assertNoLogs('calendario.funnels.auditoria_conversion', level='INFO'):
            response = self.client.post(
                url, json.dumps(datos), content_type='text/plain',
                HTTP_SEC_FETCH_SITE='cross-site', HTTP_ORIGIN='https://externo.example.invalid',
            )
        self.assertEqual(response.status_code, 204)
