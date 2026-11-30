"""Sonda del píxel: agrega una señal anónima por página vista del funnel."""
import json

from django.test import TestCase

from calendario.funnels.models import SondaPixelDiaria
from calendario.funnels.sonda_pixel import clasificar_navegador

URL = '/f/api/sonda-pixel/'
IG = ('Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 '
      '(KHTML, like Gecko) Mobile/15E148 Instagram 350.0.0.0')
ANDROID = ('Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) '
           'Chrome/130.0.0.0 Mobile Safari/537.36')


def _senal(**kw):
    datos = dict(escuela='conquer-languages', etapa='landing', gtm=True, pixel=True,
                 pageview=True, fbp=True, consentimiento='implicito', permanencia='10-30s')
    datos.update(kw)
    return json.dumps(datos)


class SondaPixelTests(TestCase):

    def _post(self, cuerpo, ua=ANDROID):
        return self.client.post(URL, cuerpo, content_type='text/plain', HTTP_USER_AGENT=ua)

    def test_suma_las_visitas_iguales_en_una_fila(self):
        for _ in range(3):
            self.assertEqual(self._post(_senal()).status_code, 204)
        fila = SondaPixelDiaria.objects.get()
        self.assertEqual(fila.visitas, 3)
        self.assertEqual(fila.navegador, 'android-chrome')

    def test_separa_por_navegador_y_por_resultado(self):
        self._post(_senal(pixel=False, pageview=False, fbp=False), ua=IG)
        self._post(_senal())
        self.assertEqual(SondaPixelDiaria.objects.count(), 2)
        ig = SondaPixelDiaria.objects.get(navegador='instagram')
        self.assertFalse(ig.pixel)

    def test_ignora_bots_y_basura_sin_fallar(self):
        self.assertEqual(self._post(_senal(), ua='facebookexternalhit/1.1').status_code, 204)
        self.assertEqual(self._post('no es json').status_code, 204)
        self.assertEqual(self._post('[1,2]').status_code, 204)
        self.assertFalse(SondaPixelDiaria.objects.exists())

    def test_valores_desconocidos_caen_a_un_cajon_fijo(self):
        self._post(_senal(etapa='<script>', consentimiento='x' * 50, permanencia='999'))
        fila = SondaPixelDiaria.objects.get()
        self.assertEqual((fila.etapa, fila.consentimiento, fila.permanencia),
                         ('otra', 'sin_decidir', '<3s'))

    def test_solo_post(self):
        self.assertEqual(self.client.get(URL).status_code, 405)


class ClasificarNavegadorTests(TestCase):

    def test_apps_y_navegadores(self):
        casos = {
            IG: 'instagram',
            ANDROID: 'android-chrome',
            'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 '
            '(KHTML, like Gecko) Mobile/15E148 [FBAN/FBIOS;FBAV/480.0]': 'facebook',
            'Mozilla/5.0 (Linux; Android 13; SM-A515F; wv) AppleWebKit/537.36 (KHTML, like Gecko) '
            'Version/4.0 Chrome/130.0 Mobile Safari/537.36 musical_ly_2023': 'tiktok',
            'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 '
            '(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1': 'ios-safari',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/130.0 Safari/537.36': 'escritorio',
        }
        for ua, esperado in casos.items():
            self.assertEqual(clasificar_navegador(ua), esperado, ua)
