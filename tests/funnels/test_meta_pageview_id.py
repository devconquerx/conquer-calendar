from django.test import TestCase


class LegalPageViewEventIdBootstrapTest(TestCase):
    def test_pageview_id_se_inicializa_antes_del_loader_diferido(self):
        response = self.client.get('/hub/video-eu', HTTP_HOST='www.conquerlegal.com')

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        inicializador = 'w.cqxLegalPageViewEventId ='
        self.assertIn(inicializador, html)
        self.assertIn("'pv.' + Date.now()", html)
        self.assertLess(html.index(inicializador), html.index("event: 'gtm.js'"))

    def test_el_bootstrap_es_especifico_de_conquer_legal(self):
        response = self.client.get(
            '/conquer-blocks/video-clase-eu/',
            HTTP_HOST='www.conquerblocks.com',
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            'cqxLegalPageViewEventId',
            response.content.decode(),
        )
