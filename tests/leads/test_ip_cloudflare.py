"""La IP del lead sale de CF-Connecting-IP cuando el registro llega por un
dominio de marca (Cloudflare); si no, de X-Forwarded-For / REMOTE_ADDR."""
from django.test import RequestFactory, SimpleTestCase

from calendario.leads.views import _get_client_ip


class IpDelVisitanteTests(SimpleTestCase):

    def test_prefiere_la_ip_que_da_cloudflare(self):
        r = RequestFactory().post('/f/api/lead/', HTTP_CF_CONNECTING_IP='2800:810:4e6:1234::1',
                                  HTTP_X_FORWARDED_FOR='2800:810:4e6:1234::1, 172.69.90.80')
        self.assertEqual(_get_client_ip(r), '2800:810:4e6:1234::1')

    def test_sin_cloudflare_usa_x_forwarded_for(self):
        r = RequestFactory().post('/f/api/lead/', HTTP_X_FORWARDED_FOR='181.46.39.216, 10.0.0.1')
        self.assertEqual(_get_client_ip(r), '181.46.39.216')

    def test_sin_cabeceras_usa_remote_addr(self):
        r = RequestFactory().post('/f/api/lead/', REMOTE_ADDR='181.46.39.216')
        self.assertEqual(_get_client_ip(r), '181.46.39.216')
